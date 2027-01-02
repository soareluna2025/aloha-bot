"""Health checks made from inside the bot: connections, money and the separate watchdog.

Read-only: it looks at what the other workers already know and queues Telegram messages.
It never calls Polymarket, never touches orders and never changes the engine state.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable

from . import bots, incidents, telegram_texts, withdrawal
from .alerts import BOT_COMMANDS, WATCHDOG_COMMANDS
from .notifications import notify_id

LOGGER = logging.getLogger(__name__)

CHECK_SECONDS = 10
STATE_KEY = "health_monitor"
WATCHDOG_STALE_SECONDS = 300
BALANCE_TOLERANCE = Decimal("0.05")
BALANCE_CONFIRM_SECONDS = 180
BOTS_MONEY_CONFIRM_SECONDS = 30  # on top of the two equal readings that bots.Account asks for

# key: (name, explanation when down; None = the outage cannot be announced while it lasts)
CONNECTIONS = {
    "aloha_scan": ("ALOHA SCAN", "Nu mai scrie botului. Meciurile, scorurile și cartonașele nu mai vin."),
    "polymarket_api": ("POLYMARKET", "Conexiunea nu funcționează"),
    "websocket": ("WEBSOCKET", "Prețurile live nu mai vin"),
    "telegram_api": ("TELEGRAM", None),
}


def _decimal(value: Any) -> Decimal | None:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return number if number.is_finite() else None


def watchdog_status(path: Path, now: float | None = None) -> dict[str, Any]:
    """What the dashboard shows about the watchdog; ``missing`` until it is installed."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        checked = float(data["checked_at"])
    except (OSError, ValueError, KeyError, TypeError):
        return {"status": "missing", "ssl": None}
    age = (time.time() if now is None else now) - checked
    return {"status": "active" if age <= WATCHDOG_STALE_SECONDS else "stopped",
            "ssl": data.get("ssl"), "age_seconds": round(max(0.0, age))}


class HealthMonitor:
    def __init__(
        self, database: Any, *,
        account_status: Callable[[], dict[str, Any]],
        polymarket_status: Callable[[], dict[str, Any]],
        prices_status: Callable[[], dict[str, Any]],
        stream_connected: Callable[[], bool | None],
        engine_state: Callable[[], str],
        clock: Callable[[], float] = time.time,
        money: bots.Account | None = None,
    ) -> None:
        self.database = database
        self._account_status = account_status
        self._polymarket_status = polymarket_status
        self._prices_status = prices_status
        self._stream_connected = stream_connected
        self._engine_state = engine_state
        self._clock = clock
        self.money = money or bots.Account()
        self.watchdog_path = Path(database.path).parent / "watchdog.json"

    def _send(self, option: str, detail: str, text: str, now: float) -> None:
        stamp = datetime.fromtimestamp(now, timezone.utc).isoformat().replace("+00:00", "Z")
        self.database.enqueue_telegram_notification(notify_id(option, f"{detail}:{int(now)}"), text, stamp)

    def check(self) -> None:
        """One pass. Each part is independent: one failing check does not hide the others."""
        now = self._clock()
        state = self.database.get_monitor_state(STATE_KEY)
        before = json.dumps(state, sort_keys=True)
        for part in (self._check_connections, self._check_watchdog, self._check_bots_money, self._check_balance):
            try:
                part(state, now)
            except Exception:
                LOGGER.exception("Health check failed: %s", part.__name__)
        if json.dumps(state, sort_keys=True) != before:
            self.database.save_monitor_state(STATE_KEY, state)

    def _check_connections(self, state: dict[str, Any], now: float) -> None:
        open_incidents = state.setdefault("incidents", {})
        for key, healthy in self._readings().items():
            event = incidents.observe(open_incidents, key, healthy, now)
            if event is None:
                continue
            kind, seconds = event
            name, explanation = CONNECTIONS[key]
            lasted = incidents.duration(seconds)
            if kind == "up":
                self._send(key, "up", telegram_texts.connection_up(name, lasted), now)
            elif explanation is not None:
                self._send(key, "down", telegram_texts.connection_down(name, explanation, lasted, BOT_COMMANDS), now)

    def _readings(self) -> dict[str, bool | None]:
        dashboard = self.database.dashboard()
        services = dashboard["connectivity"]
        # AlohaScan sends a sign of life every minute, with or without matches; "waiting" = it has never written yet.
        aloha_status = services["aloha_api"]["status"]
        aloha = None if aloha_status == "waiting" else aloha_status == "connected"
        account = self._account_status()
        polymarket: bool | None = None
        if (account.get("connection") or {}).get("authenticated") is True:
            prices = str(self._prices_status().get("status"))
            polymarket = (self._polymarket_status().get("status") == "connected"
                          and prices not in {"error", "stale"})
        telegram = str(services["telegram"]["status"])
        return {
            "aloha_scan": aloha,
            "polymarket_api": polymarket,
            # While Polymarket itself is unreachable one message is enough.
            "websocket": self._stream_connected() if polymarket else None,
            "telegram_api": None if telegram in {"unknown", "not_configured"} else telegram == "connected",
        }

    def _check_watchdog(self, state: dict[str, Any], now: float) -> None:
        status = watchdog_status(self.watchdog_path, now)["status"]
        healthy = None if status == "missing" else status == "active"
        event = incidents.observe(state.setdefault("incidents", {}), "watchdog", healthy, now)
        if event is None:
            return
        if event[0] == "down":
            self._send("server_critical", "watchdog-down",
                       telegram_texts.connection_down("SUPRAVEGHETOR", "Serverul nu mai este verificat",
                                                      incidents.duration(event[1]), WATCHDOG_COMMANDS), now)
        else:
            self._send("server_critical", "watchdog-up",
                       telegram_texts.connection_up("SUPRAVEGHETOR", incidents.duration(event[1])), now)

    def _total_balance(self) -> Decimal | None:
        account = self._account_status()
        if (account.get("connection") or {}).get("status") != "connected":
            return None
        return _decimal(((account.get("account_data") or {}).get("balance") or {}).get("total"))

    def _money_in_motion(self) -> bool:
        # An order that Polymarket has and that only waits moves nothing: with several bots there is
        # almost always one, and it must not stop the comparison.
        return any(
            not item.get("exchange_order_id") or item["status"] not in ("submitted", "partially_filled")
            for item in self.database.live_orders_requiring_reconciliation()
        ) or any(
            str(item.get("redeem_status") or "not_started") != "not_started"
            for item in self.database.live_open_positions()
        ) or any(item["status"] == "sending" for item in withdrawal.transfers(self.database, only_open=True))

    def _check_bots_money(self, state: dict[str, Any], now: float) -> None:
        """The account must cover what the bots have. Checked with the bot stopped too."""
        with self.database.connection() as conn:
            split = self.money.split(conn, bots.reading(self._account_status()), datetime.fromtimestamp(now, timezone.utc))
        # For the MCP server, which only reads the database: without what was given, which it reads itself.
        state["money"] = None if split.spare is None else {
            "base": str(split.spare + split.given), "held": str(split.held), "why": split.why, "short": split.short}
        healthy = None if split.spare is None or not split.settled else not split.short
        event = incidents.observe(state.setdefault("incidents", {}), "bots_money", healthy, now,
                                  down_after=BOTS_MONEY_CONFIRM_SECONDS, up_after=0)
        if event is not None and event[0] == "down":
            self._send("insufficient_funds", "bots-short", telegram_texts.bots_money_short(-split.spare), now)
        elif event is not None:
            self._send("insufficient_funds", "bots-restored", telegram_texts.bots_money_restored(), now)

    def _check_balance(self, state: dict[str, Any], now: float) -> None:
        """Compare the wallet with what the bot's own fills, redemptions and withdrawals explain."""
        balance = self._total_balance()
        if balance is None or self._money_in_motion():
            state.pop("balance_gap", None)
            return
        booked = self.database.booked_cash_total()
        base = state.get("balance")
        if not base:
            state["balance"] = {"wallet": str(balance), "booked": str(booked)}
            return
        gap = (balance - Decimal(base["wallet"])) - (booked - Decimal(base["booked"]))
        if abs(gap) <= BALANCE_TOLERANCE:
            state.pop("balance_gap", None)
            if (str(balance), str(booked)) != (base["wallet"], base["booked"]):
                state["balance"] = {"wallet": str(balance), "booked": str(booked)}
            return
        # The wallet read and the bookkeeping do not change in the same second: wait and re-read.
        pending = state.get("balance_gap")
        if not pending or abs(Decimal(pending["gap"]) - gap) > BALANCE_TOLERANCE:
            state["balance_gap"] = {"gap": str(gap), "since": now}
            return
        if now - pending["since"] < BALANCE_CONFIRM_SECONDS:
            return
        state.pop("balance_gap")
        state["balance"] = {"wallet": str(balance), "booked": str(booked)}
        self._send("balance_mismatch", "gap", telegram_texts.balance_changed(gap, balance), now)


async def run_health_monitor(monitor: HealthMonitor) -> None:
    while True:
        await asyncio.sleep(CHECK_SECONDS)
        try:
            await asyncio.to_thread(monitor.check)
        except asyncio.CancelledError:
            raise
        except Exception:
            LOGGER.exception("Health monitor cycle failed")

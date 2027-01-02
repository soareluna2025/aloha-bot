from __future__ import annotations

import asyncio
import hashlib
import hmac
import html
import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import timedelta
import secrets
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from jsonschema import Draft202012Validator, FormatChecker
from pydantic import ValidationError

from .aloha import AlohaMatchBatch
from .db import Database
from .fx import EuroRate
from .paper import PaperEngine
from .telegram import TelegramService
from .telegram_texts import owner_zone
from .match_eligibility import within_selection_window
from .polymarket_account import (
    _real_order_execution_configured,
    account_status as polymarket_account_status,
    connectivity_status as polymarket_connectivity_status,
    for_screen as polymarket_account_for_screen,
    router as polymarket_account_router,
)
from .polymarket_private_auth import read_wallet_total, run_private_account_sync, sync_private_account
from .account_positions import run_account_positions_monitor
from .market_prices import (
    attach_quotes, connectivity_status as market_prices_connectivity_status, quote_for_dashboard,
    market_prices_enabled, run_market_price_monitor, stream_connected,
)
from .bot_note import bot_note
from .entry_choice import next_choice
from .missed_matches import MissedMatches
from . import price_steps
from . import bots, bots_screen, control_messages, login_guard, notifications, team_links, withdrawal
from .health_monitor import HealthMonitor, run_health_monitor, watchdog_status
from .bot_control import bot_dashboard_status, polymarket_account_readiness
from .live_worker import LiveTradingEngine, LiveTradingPreflightError
from .score_feed import ScoreFeed
from .upcoming import UpcomingMatches
from .api_auth import (SESSION_COOKIE_NAME, api_token_configured, api_token_is_valid, create_dashboard_session, dashboard_password_is_valid, dashboard_session_is_valid, require_api_token, revoke_dashboard_session)

SYNTHETIC_PAPER_ENABLED = os.getenv("ALOHABOT_SYNTHETIC_PAPER_ENABLED", "1").strip().lower() in {"1", "true", "yes", "on"}
if SYNTHETIC_PAPER_ENABLED:
    from .synthetic_paper import SyntheticPaperSimulator

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"
ALOHA_SCHEMA_PATH = Path(__file__).resolve().parent / "schemas" / "aloha-match-batch-1.0.schema.json"
with ALOHA_SCHEMA_PATH.open("r", encoding="utf-8") as schema_file:
    ALOHA_SCHEMA = json.load(schema_file)
Draft202012Validator.check_schema(ALOHA_SCHEMA)
ALOHA_SCHEMA_VALIDATOR = Draft202012Validator(ALOHA_SCHEMA, format_checker=FormatChecker())
DB = Database()
TELEGRAM = TelegramService(DB)
PAPER = PaperEngine(DB)
SCORE_FEED = ScoreFeed(DB.selected_matches)
LIVE_ENGINE = LiveTradingEngine(
    DB, None, TELEGRAM, execution_enabled=_real_order_execution_configured(),
    score_blocker=SCORE_FEED.blocker,
)
SCORE_FEED.on_goal = LIVE_ENGINE.wake  # a goal is acted on at once, not at the end of the second
BOTS_MONEY = bots.Account()
HEALTH_MONITOR = HealthMonitor(
    DB, money=BOTS_MONEY, account_status=polymarket_account_status,
    polymarket_status=lambda: polymarket_connectivity_status(polymarket_account_status()),
    prices_status=market_prices_connectivity_status,
    stream_connected=stream_connected,
    engine_state=lambda: LIVE_ENGINE._bot_state(),
)
LIVE_START_IN_PROGRESS = False
LIVE_START_CANCEL_REQUESTED = False
START_REFUSALS = {
    "polymarket_collateral_empty": "START refuzat: nu sunt bani în cont.",
    "polymarket_untracked_open_orders": "START refuzat: ai în Polymarket ordine puse de mână.",
    "polymarket_untracked_positions": "START refuzat: ai în Polymarket poziții deschise de mână.",
    "polymarket_trading_approvals_missing": "START refuzat: lipsesc aprobările de tranzacționare.",
    "polymarket_geoblock_unverified": "START refuzat: Polymarket nu permite tranzacții de pe server.",
}
SYNTHETIC_PAPER = SyntheticPaperSimulator() if SYNTHETIC_PAPER_ENABLED else None
LOGGER = logging.getLogger(__name__)
ALOHA_HEARTBEAT_TIMEOUT_SECONDS = 90
ALOHA_HEARTBEAT_CHECK_SECONDS = 10
LOGIN_GUARD = login_guard.LoginGuard()
MATCH_FEED_KEEP_DAYS = 7
MATCH_FEED_CLEANUP_SECONDS = 60 * 60
FINISHED_MATCH_KEEP_HOURS = 12


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def local_timestamp(value: datetime) -> str:
    timezone_name = os.getenv("APP_TIMEZONE", "Europe/Bucharest")
    try:
        zone = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError:
        zone = timezone.utc
    return value.astimezone(zone).isoformat(timespec="seconds")


def require_aloha_token(authorization: str | None) -> None:
    expected = os.getenv("ALOHABOT_ALOHA_INGEST_TOKEN", "")
    if not expected:
        raise HTTPException(status_code=503, detail="Aloha ingestion is not configured.")
    supplied = authorization or ""
    if not supplied.startswith("Bearer ") or not hmac.compare_digest(supplied[7:], expected):
        raise HTTPException(status_code=401, detail="Invalid integration credentials.")


def parse_aloha_batch(payload: dict) -> AlohaMatchBatch:
    errors = sorted(
        ALOHA_SCHEMA_VALIDATOR.iter_errors(payload),
        key=lambda error: tuple(str(part) for part in error.absolute_path),
    )
    if errors:
        first = errors[0]
        path = ".".join(str(part) for part in first.absolute_path) or "$"
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Payload does not match the AlohaScan JSON Schema 1.0 contract.",
                "path": path,
                "reason": first.message,
            },
        )
    try:
        return AlohaMatchBatch.model_validate(payload)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors(include_url=False)) from exc




def require_aware_timestamps(batch: AlohaMatchBatch) -> None:
    values = [batch.generated_at_utc]
    for match in batch.matches:
        values.extend([match.kickoff_utc, match.updated_at_utc])
        if match.source_match_id != str(match.source.fixture_id):
            raise HTTPException(
                status_code=422,
                detail="source_match_id must match source.fixture_id from AlohaScan.",
            )
    if any(value.tzinfo is None or value.utcoffset() is None for value in values):
        raise HTTPException(status_code=422, detail="All timestamps must include an explicit timezone (UTC recommended).")


def mark_aloha_api_stale(now: datetime | None = None) -> bool:
    current = now or utc_now()
    with DB.connection() as conn:
        row = conn.execute(
            "SELECT status, checked_at_utc FROM service_checks WHERE service='aloha_api'"
        ).fetchone()
        if not row or row["status"] != "connected" or not row["checked_at_utc"]:
            return False
        checked_at = row["checked_at_utc"]
        try:
            last = datetime.fromisoformat(str(checked_at).replace("Z", "+00:00"))
            if last.tzinfo is None:
                last = last.replace(tzinfo=timezone.utc)
            expired = (current - last).total_seconds() >= ALOHA_HEARTBEAT_TIMEOUT_SECONDS
        except (TypeError, ValueError):
            expired = True
        if not expired:
            return False
        cursor = conn.execute(
            """UPDATE service_checks SET status='disconnected',
               detail='No authenticated AlohaScan ingestion received within heartbeat timeout.'
               WHERE service='aloha_api' AND status='connected' AND checked_at_utc=?""",
            (checked_at,),
        )
        changed = cursor.rowcount == 1
    return changed


async def monitor_aloha_api() -> None:
    while True:
        try:
            if await asyncio.to_thread(mark_aloha_api_stale):
                await sockets.request_dashboard_update()
        except asyncio.CancelledError:
            raise
        except Exception:
            LOGGER.exception("Aloha API heartbeat monitor failed")
        await asyncio.sleep(ALOHA_HEARTBEAT_CHECK_SECONDS)



def require_paper_control_token(supplied: str | None) -> None:
    expected = os.getenv("ALOHABOT_PAPER_CONTROL_TOKEN", "").strip()
    if not expected:
        raise HTTPException(status_code=503, detail="PAPER control is not configured.")
    if not supplied or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="Invalid PAPER control credentials.")


async def handle_telegram_command(command_text: str, user_id: str, chat_id: str, update_id: int) -> str:
    parts = command_text.strip().split(maxsplit=1)
    command = parts[0].split("@", 1)[0].casefold()
    argument = parts[1].strip() if len(parts) > 1 else ""
    event_key = f"telegram-command:{update_id}"

    if command in {"/paper_help", "/help"}:
        return "Comenzi PAPER: /paper_status, /paper_configure <USDC>, /paper_start, /paper_stop, /paper_reset_loss <motiv>. Nu există comenzi pentru ordine reale."
    if command == "/paper_status":
        status = await asyncio.to_thread(PAPER.status)
        position = status.get("open_position")
        position_text = (
            f"Poziție: {position['source_match_id']} ({position['shares']} shares)."
            if position else "Poziție deschisă: nu."
        )
        return (
            f"PAPER: {status['state']}\nBalanță disponibilă: {status['available_balance']} USDC\n"
            f"Blocată: {status['locked_balance']} USDC\nRetrageri virtuale: {status['withdrawn_balance']} USDC\n"
            f"Tranzacții închise: {status['closed_trade_count']}\n{position_text}"
        )
    if command == "/paper_configure":
        try:
            amount = Decimal(argument)
        except (InvalidOperation, ValueError):
            return "Format invalid. Folosește /paper_configure 200"
        result = await asyncio.to_thread(PAPER.configure_balance, amount, event_key)
        if not result.get("ok"):
            return f"Configurare refuzată: {result.get('reason')}."
        await asyncio.to_thread(TELEGRAM.enqueue, f"paper-configured:{update_id}", f"PAPER — balanță virtuală configurată: {amount} USDC.")
        return f"Balanța virtuală PAPER a fost configurată la {amount} USDC. Motorul este încă oprit."
    if command == "/paper_start":
        return "PAPER este suspendat până la integrarea datelor de piață prin contul privat Deposit Wallet."
    if command == "/paper_stop":
        result = await asyncio.to_thread(PAPER.stop, event_key)
        if not result.get("ok"):
            return f"STOP refuzat: {result.get('reason')}."
        await asyncio.to_thread(TELEGRAM.enqueue, f"paper-stop:{update_id}", f"PAPER — STOP manual; stare: {result['state']}.")
        return f"PAPER STOP: stare {result['state']}. Poziția deschisă va fi gestionată până la închidere/rezoluție."
    if command == "/paper_reset_loss":
        if not argument:
            return "Reset refuzat: adaugă motivul manual, de exemplu /paper_reset_loss verificare finalizată."
        result = await asyncio.to_thread(PAPER.manual_reset_loss_latch, event_key, argument, operator_confirmed=True)
        if not result.get("ok"):
            return f"Reset refuzat: {result.get('reason')}."
        await asyncio.to_thread(TELEGRAM.enqueue, f"paper-loss-reset:{update_id}", "PAPER — loss latch resetat manual prin Telegram.")
        return "Loss latch resetat manual. PAPER rămâne oprit; folosește /paper_start separat."
    return "Comandă necunoscută. Folosește /paper_help."


TELEGRAM.command_handler = handle_telegram_command
TELEGRAM.keyboard_reader = lambda event_id: team_links.keyboard_for(DB, event_id)
TELEGRAM.button_handler = lambda data: team_links.handle(DB, data)


def _paper_display_number(value: Any, places: int = 2) -> str:
    number = Decimal(str(value))
    rendered = f"{number:.{places}f}"
    return rendered.rstrip("0").rstrip(".") if "." in rendered else rendered


def _paper_local_time(value: str) -> str:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return local_timestamp(parsed)[11:19]


def _paper_buy_message(match_name: str, result: dict) -> str:
    price_cents = Decimal(str(result["average_entry_price"])) * Decimal("100")
    return (
        "ALOHA-BOT · PAPER | BUY\n"
        f"{match_name}\n"
        "Piață: Over 0.5 Goals\n"
        f"Preț cumpărare: {_paper_display_number(price_cents, 2)}¢\n"
        f"Ora cumpărării: {_paper_local_time(result['executed_at_utc'])}\n"
        f"Minutul meciului: {result.get('minute')}'\n"
        f"Shares cumpărate: {_paper_display_number(result['shares'], 6)}\n"
        f"Sumă investită: {_paper_display_number(result['invested_total'], 2)} USDC"
    )


def _paper_sell_message(result: dict) -> str:
    profit = Decimal(str(result["net_profit"]))
    status = "MECI CÂȘTIGAT" if profit > 0 else (
        "MECI PIERDUT" if profit < 0 else "POZIȚIE ÎNCHISĂ"
    )
    result_label = (
        f"PROFIT: +{_paper_display_number(profit, 2)} USDC" if profit > 0 else
        f"PIERDERE: {_paper_display_number(profit, 2)} USDC" if profit < 0 else
        "REZULTAT NET: 0 USDC"
    )
    return (
        "ALOHA-BOT · PAPER | SELL\n"
        f"{result.get('match_name') or 'Meci'}\n"
        "Piață: Over 0.5 Goals\n"
        f"Shares vândute: {_paper_display_number(result['shares'], 6)}\n"
        f"Ora vânzării: {_paper_local_time(result['sold_at_utc'])}\n\n"
        f"{status}\n"
        f"{result_label}"
    )


def _synthetic_local_time(value: str | None) -> str:
    if not value:
        return "—"
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return local_timestamp(parsed)[11:19]


def _synthetic_paper_buy_message(position: dict, status: dict) -> str:
    match_name = html.escape(str(position.get("match_name") or position.get("source_match_id") or "Meci"))
    invested = Decimal(str(position.get("invested") or "0"))
    entry_price = Decimal(str(position.get("average_entry_price") or "0"))
    entry_minute = position.get("entry_minute")
    minute_text = f"{entry_minute}'" if entry_minute is not None else "—"
    return (
        "↓ <b>CUMPĂRARE · BUY</b>\n"
        f"<b>{match_name}</b>\n"
        f"<b>+{invested:.2f} $</b>\n"
        "<b>SUMĂ INVESTITĂ</b>\n"
        f"Preț cumpărare: <b>{entry_price:.2f} $</b>\n"
        f"Ora cumpărării: {_synthetic_local_time(position.get('entry_time'))}\n"
        f"Minutul meciului: {minute_text}"
    )


def _synthetic_paper_sell_message(closed: dict, status: dict) -> str:
    source_id = str(closed.get("source_match_id") or "unknown")
    match_name = html.escape(str(closed.get("match_name") or source_id))
    profit = Decimal(str(closed.get("realized_profit") or "0"))
    profit_text = f"+{profit:.2f}" if profit >= 0 else f"{profit:.2f}"
    sell_price = Decimal(str(closed.get("exit_price") or "0"))
    total_balance = Decimal(str(status.get("total_balance") or "0"))
    return (
        "↑ <b>VÂNZARE · SELL</b>\n"
        f"<b>{match_name}</b>\n"
        f"<b>{profit_text} $</b>\n"
        "<b>PROFIT REALIZAT</b>\n"
        f"Preț vânzare: <b>{sell_price:.2f} $</b>\n"
        f"Ora vânzării: {_synthetic_local_time(closed.get('exit_time'))}\n"
        f"Sold cont: <b>{total_balance:.2f} $</b>"
    )

async def monitor_synthetic_paper() -> None:
    previous_status = SYNTHETIC_PAPER.status()
    previous = json.dumps(previous_status, sort_keys=True, separators=(",", ":"))
    while True:
        try:
            current_status = SYNTHETIC_PAPER.tick()
            opened = current_status.get("open_position")
            previous_opened = previous_status.get("open_position")
            session_id = str(current_status.get("session_id") or "unknown")
            if opened and not previous_opened:
                source_id = str(opened.get("source_match_id") or "unknown")
                event_id = f"synthetic-paper-buy:{session_id}:{source_id}"
                if not await asyncio.to_thread(
                    TELEGRAM.enqueue,
                    event_id,
                    _synthetic_paper_buy_message(opened, current_status),
                ):
                    LOGGER.warning("Synthetic PAPER BUY notification was not queued: %s", event_id)
            closed = current_status.get("closed_position")
            if closed and not previous_status.get("closed_position"):
                source_id = str(closed.get("source_match_id") or "unknown")
                event_id = f"synthetic-paper-sell:{session_id}:{source_id}"
                if not await asyncio.to_thread(
                    TELEGRAM.enqueue,
                    event_id,
                    _synthetic_paper_sell_message(closed, current_status),
                ):
                    LOGGER.warning("Synthetic PAPER SELL notification was not queued: %s", event_id)
            current = json.dumps(current_status, sort_keys=True, separators=(",", ":"))
            if current != previous:
                previous = current
                await sockets.request_dashboard_update()
            previous_status = current_status
        except asyncio.CancelledError:
            raise
        except Exception:
            LOGGER.exception("Synthetic PAPER monitor cycle failed")
        await asyncio.sleep(1)


async def clean_match_feed() -> None:
    """Every hour: finished matches leave the list, old match history is dropped."""
    while True:
        try:
            now = utc_now()
            await asyncio.to_thread(DB.prune_finished_matches, iso_utc(now - timedelta(hours=FINISHED_MATCH_KEEP_HOURS)), iso_utc(now))
            cutoff = iso_utc(utc_now() - timedelta(days=MATCH_FEED_KEEP_DAYS))
            while await asyncio.to_thread(DB.prune_match_feed, cutoff):
                await asyncio.sleep(0.1)
        except asyncio.CancelledError:
            raise
        except Exception:
            LOGGER.exception("Could not clean the match history")
        await asyncio.sleep(MATCH_FEED_CLEANUP_SECONDS)


@asynccontextmanager
async def lifespan(_: FastAPI):
    DB.initialize()
    TELEGRAM.initialize()
    if TELEGRAM.configured and TELEGRAM.authorized_user_id:
        try:
            if await TELEGRAM.verify():
                await TELEGRAM.poll_commands()
            else:
                TELEGRAM._command_polling_healthy = False
        except Exception:
            TELEGRAM._command_polling_healthy = False
            LOGGER.exception("Initial Telegram command-control verification failed")
    await asyncio.to_thread(PAPER.reconcile)
    await sockets.start()
    aloha_monitor = asyncio.create_task(monitor_aloha_api(), name="aloha-api-heartbeat")
    private_account_sync_worker = asyncio.create_task(run_private_account_sync(), name="polymarket-private-account-sync")
    synthetic_paper_monitor = (
        asyncio.create_task(monitor_synthetic_paper(), name="synthetic-paper-monitor")
        if SYNTHETIC_PAPER_ENABLED else None
    )
    market_price_monitor = (
        asyncio.create_task(run_market_price_monitor(DB, on_change=broadcast_market_update), name="polymarket-market-prices")
        if market_prices_enabled() else None
    )
    account_positions_monitor = asyncio.create_task(
        run_account_positions_monitor(), name="polymarket-account-positions",
    )
    withdrawal_monitor = asyncio.create_task(
        withdrawal.run_withdrawal_monitor(
            DB, notify=TELEGRAM.enqueue, on_change=broadcast_market_update, money=BOTS_MONEY),
        name="withdrawal",
    )
    # The engine loop idles while the bot is stopped. With execution off (the default) it only
    # plans entries after START and never sends an order.
    live_engine_worker = asyncio.create_task(LIVE_ENGINE.run(), name="live-engine")
    score_feed_worker = asyncio.create_task(SCORE_FEED.run(), name="polymarket-score")
    telegram_worker = asyncio.create_task(TELEGRAM.run(), name="telegram-outbox")
    health_monitor = asyncio.create_task(run_health_monitor(HEALTH_MONITOR), name="health-monitor")
    match_feed_cleaner = asyncio.create_task(clean_match_feed(), name="match-feed-cleanup")
    try:
        yield
    finally:
        live_engine_worker.cancel()
        score_feed_worker.cancel()
        account_positions_monitor.cancel()
        withdrawal_monitor.cancel()
        health_monitor.cancel()
        match_feed_cleaner.cancel()
        if market_price_monitor is not None:
            market_price_monitor.cancel()
        aloha_monitor.cancel()
        private_account_sync_worker.cancel()
        if synthetic_paper_monitor is not None:
            synthetic_paper_monitor.cancel()
        telegram_worker.cancel()
        await LIVE_ENGINE.close()
        try:
            await aloha_monitor
        except asyncio.CancelledError:
            pass
        try:
            await private_account_sync_worker
        except asyncio.CancelledError:
            pass
        if synthetic_paper_monitor is not None:
            try:
                await synthetic_paper_monitor
            except asyncio.CancelledError:
                pass
        if market_price_monitor is not None:
            try:
                await market_price_monitor
            except asyncio.CancelledError:
                pass
        for worker in (live_engine_worker, account_positions_monitor, withdrawal_monitor, health_monitor,
                       match_feed_cleaner, score_feed_worker):
            try:
                await worker
            except asyncio.CancelledError:
                pass
        try:
            await telegram_worker
        except asyncio.CancelledError:
            pass
        await sockets.stop()
        await TELEGRAM.close()


app = FastAPI(
    title="Aloha-Bot API",
    version="0.2.0",
    description="Aloha selected-match dashboard with LIVE execution behind explicit START and read-only wallet, approval, and server-IP geoblock preflight. No automatic approvals.",
    lifespan=lifespan,
)
# The dashboard is opened from a phone: page, script and data travel compressed.
app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=5)
app.include_router(polymarket_account_router)
EURO_RATE = EuroRate()


class DashboardSockets:
    BROADCAST_INTERVAL_SECONDS = 0.3

    def __init__(self) -> None:
        self.clients: set[WebSocket] = set()
        self._update_requested = asyncio.Event()
        self._update_task: asyncio.Task | None = None

    async def start(self) -> None:
        if self._update_task is None or self._update_task.done():
            # Lifespans can restart under tests; bind a fresh Event to the active loop.
            self._update_requested = asyncio.Event()
            self._update_task = asyncio.create_task(self._run_updates(), name="dashboard-broadcast-coalescer")

    async def stop(self) -> None:
        task = self._update_task
        self._update_task = None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    async def request_dashboard_update(self) -> None:
        if self._update_task is None or self._update_task.done():
            payload = await asyncio.to_thread(dashboard_snapshot)
            await self.broadcast({"type": "dashboard", "data": payload})
            return
        self._update_requested.set()

    async def _run_updates(self) -> None:
        loop = asyncio.get_running_loop()
        last_broadcast = 0.0
        while True:
            await self._update_requested.wait()
            self._update_requested.clear()
            delay = max(0.0, self.BROADCAST_INTERVAL_SECONDS - (loop.time() - last_broadcast))
            if delay:
                await asyncio.sleep(delay)
            self._update_requested.clear()
            try:
                snapshot = await asyncio.to_thread(dashboard_snapshot)
                await self.broadcast({"type": "dashboard", "data": snapshot})
            except asyncio.CancelledError:
                raise
            except Exception:
                LOGGER.exception("Dashboard snapshot broadcast failed")
            last_broadcast = loop.time()

    async def connect(self, socket: WebSocket) -> None:
        await socket.accept()
        self.clients.add(socket)

    def disconnect(self, socket: WebSocket) -> None:
        self.clients.discard(socket)

    async def broadcast(self, payload: dict) -> None:
        stale: list[WebSocket] = []
        for socket in list(self.clients):
            try:
                await socket.send_json(payload)
            except Exception:
                stale.append(socket)
        for socket in stale:
            self.disconnect(socket)


sockets = DashboardSockets()


async def broadcast_market_update() -> None:
    await sockets.request_dashboard_update()


TELEGRAM.set_update_callback(broadcast_market_update)
TELEGRAM.balance_reader = read_wallet_total


MISSED = MissedMatches(DB)  # only notes how close a lost match came to its price
UPCOMING = UpcomingMatches()  # only for the "Cursa" page; nothing is bought from it


def dashboard_snapshot() -> dict:
    now = utc_now()
    data = DB.dashboard()
    data["updated_at_utc"] = iso_utc(now)
    data["updated_at_local"] = now.astimezone(owner_zone()).strftime("%d.%m.%Y, %H:%M:%S")
    attach_quotes(data, now)
    data["upcoming"] = UPCOMING.current(now)
    try:
        eligible = [item for item in DB.eligible_selected_matches() if SCORE_FEED.blocker(item) is None]
        data["next_choice"] = next_choice(
            eligible,
            {str(item.get("source_match_id")): item.get("market_quote") or {}
             for item in data.get("selected_matches") or []},
            DB.get_bot_settings(), now)
    except Exception:  # only a colour on the screen: never worth losing the dashboard for
        LOGGER.exception("Could not work out the next choice")
        data["next_choice"] = None
    aloha_check = data.get("connectivity", {}).get("aloha_api", {})
    checked_at = aloha_check.get("checked_at_utc")
    if checked_at and aloha_check.get("status") == "connected":
        try:
            checked = datetime.fromisoformat(str(checked_at).replace("Z", "+00:00"))
            if checked.tzinfo is None:
                checked = checked.replace(tzinfo=timezone.utc)
            if (now - checked.astimezone(timezone.utc)).total_seconds() >= ALOHA_HEARTBEAT_TIMEOUT_SECONDS:
                aloha_check["status"] = "stale"
        except (TypeError, ValueError):
            aloha_check["status"] = "unknown"
    account_status = polymarket_account_status()
    data["polymarket_account"] = polymarket_account_for_screen(account_status)
    connectivity = data.setdefault("connectivity", {})
    connectivity["polymarket"] = polymarket_connectivity_status(account_status)
    connectivity["market_prices"] = market_prices_connectivity_status(now)
    bot_status = bot_dashboard_status(DB, account_status, engine_available=True)
    bot_status["execution_enabled"] = LIVE_ENGINE.execution_enabled
    bot_status["entry_decisions"] = {
        key: dict(value) for key, value in list(LIVE_ENGINE.last_entry_decisions.items())
    }
    if LIVE_START_IN_PROGRESS:
        bot_status["state"] = "starting"
        bot_status["can_start"] = False
        bot_status["can_stop"] = True
        bot_status["start_in_progress"] = True
    else:
        bot_status["start_in_progress"] = False
    orders = DB.live_orders_requiring_reconciliation()
    data["pending_orders"] = [
        {
            "side": item.get("side"), "status": item.get("status"),
            "match_name": item.get("match_name"),
            "price": (item.get("request_json") or {}).get("price"),
            "size": (item.get("request_json") or {}).get("size"),
            "bot": item.get("bot_name"),
        }
        for item in orders
    ]
    data.update(bots_screen.screen(
        DB, account_status, BOTS_MONEY, now, running=bot_status.get("state") == "running",
        blocker=LIVE_ENGINE.wallet_blocker if bot_status.get("state") == "running" else None,
        bet_matches=data.get("bet_matches") or [],
        sell_cents=int(data["bot_settings"]["min_sell_price_cents_x100"]) / 100))
    bot_status["note"] = bot_note(
        state=str(bot_status.get("state") or "stopped"), blockers=bot_status.get("start_blockers") or [],
        gate_blocker=LIVE_ENGINE._last_gate_blocker, decisions=bot_status["entry_decisions"],
        matches=data.get("selected_matches") or [], orders=orders,
        bots=data["bots"],
        wallet_blocker="bots_money_short" if data["split"]["short"] else
        None if LIVE_ENGINE.wallet_blocker == "bots_money_short" else LIVE_ENGINE.wallet_blocker,
    )
    data["bot"] = bot_status
    data["paper"] = PAPER.status()
    data["withdrawal"] = withdrawal.status(DB)
    data["notifications"] = {
        "settings": DB.get_notification_settings(),
        "watchdog": watchdog_status(HEALTH_MONITOR.watchdog_path),
    }
    data["synthetic_paper_enabled"] = SYNTHETIC_PAPER_ENABLED
    if SYNTHETIC_PAPER_ENABLED and SYNTHETIC_PAPER is not None:
        data["synthetic_paper"] = SYNTHETIC_PAPER.status()
    return data


@app.post("/api/v1/auth/login")
async def dashboard_login(payload: dict, request: Request) -> JSONResponse:
    password = payload.get("password") if isinstance(payload, dict) else None
    if not isinstance(password, str) or len(password) > 1024:
        raise HTTPException(status_code=401, detail="Parolă incorectă.")
    client = login_guard.client_address(request)
    wait = LOGIN_GUARD.begin(client)
    if wait:
        LOGGER.warning("Dashboard login refused: too many attempts")
        raise HTTPException(
            status_code=429, headers={"Retry-After": str(wait)},
            detail=f"Prea multe încercări. Încearcă din nou peste {(wait + 59) // 60} min.",
        )
    if not await login_guard.verify(dashboard_password_is_valid, password):
        raise HTTPException(status_code=401, detail="Parolă incorectă.")
    LOGIN_GUARD.succeeded(client)
    now = utc_now()
    token = secrets.token_urlsafe(48)
    expires = now + timedelta(days=30)
    await asyncio.to_thread(create_dashboard_session, token, iso_utc(now), iso_utc(expires))
    result = JSONResponse({"authenticated": True, "expires_at_utc": iso_utc(expires)})
    result.set_cookie(
        key=SESSION_COOKIE_NAME, value=token, max_age=30 * 24 * 60 * 60,
        expires=30 * 24 * 60 * 60, path="/", secure=False, httponly=True,
        samesite="strict",
    )
    result.headers["Cache-Control"] = "no-store"
    return result


@app.get("/api/v1/auth/session")
def dashboard_session(request: Request) -> dict:
    valid = dashboard_session_is_valid(request.cookies.get(SESSION_COOKIE_NAME))
    return {"authenticated": valid}


@app.post("/api/v1/auth/logout")
def dashboard_logout(request: Request) -> JSONResponse:
    revoke_dashboard_session(request.cookies.get(SESSION_COOKIE_NAME), iso_utc(utc_now()))
    result = JSONResponse({"authenticated": False})
    result.delete_cookie(key=SESSION_COOKIE_NAME, path="/", secure=False, httponly=True, samesite="strict")
    result.headers["Cache-Control"] = "no-store"
    return result


@app.get("/health")
def health() -> dict:
    try:
        return {"status": "ok", "database": DB.health()}
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Database unavailable") from exc


@app.get("/api/v1/dashboard", dependencies=[Depends(require_api_token)])
async def get_dashboard() -> dict:
    try:
        return await asyncio.to_thread(dashboard_snapshot)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Dashboard data unavailable") from exc


@app.get("/api/v1/fx", dependencies=[Depends(require_api_token)])
async def euro_rate() -> dict[str, Any]:
    """Only for showing the balance in euro."""
    return await EURO_RATE.current()


def aloha_rules() -> dict:
    """What AlohaScan shows and needs: the minutes, the price by lambda, and the matches with a bet or an order.

    AlohaScan chooses nothing by price; an older one still reads "buy_cents" and "max_entry_cents": the highest step,
    so that it holds no match back.
    """
    settings = DB.get_bot_settings()
    steps = [price / 100 for price in settings["buy_steps_x100"]]
    return {"exclude_minute": int(settings["exclude_minute"]), "min_minute": int(settings["min_minute"]),
            "buy_steps": [{"from_lambda": float(low), "cents": cents}
                          for low, cents in zip((0, *price_steps.BOUNDS), steps)],
            "buy_cents": max(steps), "max_entry_cents": max(steps), "sends_all": True,
            "sell_cents": int(settings["min_sell_price_cents_x100"]) / 100,  # only for the colours on the history page
            "held_match_ids": DB.held_match_ids()}


def aloha_state() -> dict:
    """What AlohaAdmin shows about the bot. Only for showing: AlohaScan decides nothing by it."""
    try:
        return {"bot": {"engine": LIVE_ENGINE._bot_state(), "bots": [
            {"name": bot["name"], "enabled": bot["enabled"], "bet": bot["bet"] is not None} for bot in bots.overview(DB)]}}
    except Exception:  # never worth refusing the live matches for
        LOGGER.exception("Could not read the bot state for AlohaAdmin")
        return {}


@app.post("/api/v1/integration/aloha/matches")
async def receive_aloha_matches(payload: dict, authorization: str | None = Header(default=None)) -> dict:
    require_aloha_token(authorization)
    batch = parse_aloha_batch(payload)
    require_aware_timestamps(batch)
    received_at = iso_utc(utc_now())
    normalized = []
    for match in batch.matches:
        item = match.model_dump(mode="json")
        item["kickoff_utc"] = iso_utc(match.kickoff_utc)
        item["updated_at_utc"] = iso_utc(match.updated_at_utc)
        normalized.append(item)
    try:
        def load_ingest_context():
            with DB.connection() as conn:
                return {
                    str(row["source_match_id"])
                    for row in conn.execute("SELECT source_match_id FROM selected_matches").fetchall()
                }

        previous_match_ids = await asyncio.to_thread(load_ingest_context)
        counts = await asyncio.to_thread(DB.ingest_aloha_matches, normalized, received_at)
        LIVE_ENGINE.note_scores(normalized)
        try:
            quotes = {str(item["source_match_id"]): quote_for_dashboard(str(item["source_match_id"])) or {}
                      for item in normalized}
            await asyncio.to_thread(MISSED.note, normalized, quotes, received_at)
        except Exception:  # only a note: never worth refusing the live matches for
            LOGGER.exception("Could not note the lowest prices")

        def record_ingest_heartbeat():
            with DB.connection() as conn:
                conn.execute(
                    """INSERT INTO service_checks(service,status,checked_at_utc,detail)
                       VALUES('aloha_api','connected',?,?)
                       ON CONFLICT(service) DO UPDATE SET status=excluded.status,
                       checked_at_utc=excluded.checked_at_utc,detail=excluded.detail""",
                    (received_at, f"Authenticated AlohaScan batch accepted; matches={len(normalized)}."),
                )

        await asyncio.to_thread(record_ingest_heartbeat)
        try:
            UPCOMING.put(payload.get("upcoming"))
        except Exception:  # only shown: never worth refusing the live matches for
            LOGGER.exception("Could not read the upcoming matches")
        if counts["inserted"] > 0:
            inserted_matches = [
                item for item in normalized
                if str(item["source_match_id"]) not in previous_match_ids
            ]
            fingerprint_source = "|".join(sorted(
                f"{item['source_match_id']}:{item['updated_at_utc']}" for item in inserted_matches
            ))
            fingerprint = hashlib.sha256(fingerprint_source.encode("utf-8")).hexdigest()[:24]
            event_id = f"aloha-ingest:{batch.batch_id or fingerprint}"
            await asyncio.to_thread(
                TELEGRAM.enqueue,
                event_id,
                "ALOHA-BOT — selecția de meciuri a fost sincronizată. "
                f"Noi: {counts['inserted']}; actualizate: {counts['updated']}; "
                f"duplicate: {counts['duplicates']}; învechite: {counts['stale']}.",
            )
        await sockets.request_dashboard_update()
        return {
            "status": "accepted",
            "batch_id": batch.batch_id,
            "received_at_utc": received_at,
            "matches_received": len(normalized),
            **counts,
            # AlohaScan keeps to the owner's own minutes and shows his prices.
            **await asyncio.to_thread(aloha_rules),
            **await asyncio.to_thread(aloha_state),
        }
    except Exception as exc:
        LOGGER.exception("Aloha match batch persistence failed")
        raise HTTPException(status_code=503, detail="Could not persist Aloha matches.") from exc


@app.delete("/api/v1/integration/aloha/matches/{source_match_id}")
async def remove_aloha_match(source_match_id: str, provisional: bool = False,
                             authorization: str | None = Header(default=None)) -> dict:
    require_aloha_token(authorization)
    removed_at = iso_utc(utc_now())
    removed = await asyncio.to_thread(DB.remove_selected_match, source_match_id, removed_at, provisional=provisional)
    if removed is None:
        raise HTTPException(status_code=409, detail="The bot holds this match; it stays.")
    if not removed:
        raise HTTPException(status_code=404, detail="Selected match not found.")
    try:
        await asyncio.to_thread(MISSED.removed, source_match_id, removed_at)
    except Exception:  # only a note
        LOGGER.exception("Could not note the missed match")
    if not provisional:  # AlohaScan swaps matches every minute: no message for each
        await asyncio.to_thread(
            TELEGRAM.enqueue,
            f"aloha-match-removed:{source_match_id}:{removed_at}",
            f"ALOHA-BOT — meciul {source_match_id} a fost eliminat din selecția Aloha.",
        )
    await sockets.request_dashboard_update()
    return {"status": "removed", "source_match_id": source_match_id}



@app.get("/api/v1/paper/status")
def get_paper_status(x_paper_control_token: str | None = Header(default=None)) -> dict:
    require_paper_control_token(x_paper_control_token)
    return PAPER.status()


@app.post("/api/v1/paper/configure")
def configure_paper(payload: dict, x_paper_control_token: str | None = Header(default=None)) -> dict:
    require_paper_control_token(x_paper_control_token)
    try:
        initial_balance = Decimal(str(payload.get("initial_balance_usdc")))
    except (InvalidOperation, TypeError, ValueError):
        raise HTTPException(status_code=422, detail="initial_balance_usdc must be a positive decimal.")
    result = PAPER.configure_balance(initial_balance, f"paper-configure:{initial_balance}")
    if not result.get("ok"):
        raise HTTPException(status_code=409, detail=result.get("reason", "PAPER configuration refused."))
    TELEGRAM.enqueue(
        f"paper-configured:{initial_balance}",
        f"PAPER — balanță virtuală configurată: {initial_balance} USDC. Motorul rămâne oprit până la START manual.",
    )
    return result


@app.post("/api/v1/paper/start")
def start_paper(x_paper_control_token: str | None = Header(default=None)) -> dict:
    require_paper_control_token(x_paper_control_token)
    raise HTTPException(status_code=503, detail="PAPER is suspended until private Deposit Wallet market data is integrated.")


@app.post("/api/v1/paper/stop")
def stop_paper(x_paper_control_token: str | None = Header(default=None)) -> dict:
    require_paper_control_token(x_paper_control_token)
    result = PAPER.stop(f"paper-stop:{iso_utc(utc_now())}")
    if not result.get("ok"):
        raise HTTPException(status_code=409, detail=result.get("reason", "PAPER stop refused."))
    TELEGRAM.enqueue(f"paper-stop:{iso_utc(utc_now())}", f"PAPER — STOP manual; stare: {result['state']}.")
    return result


@app.post("/api/v1/paper/reset-loss")
def reset_paper_loss(payload: dict, x_paper_control_token: str | None = Header(default=None)) -> dict:
    require_paper_control_token(x_paper_control_token)
    reason = str(payload.get("reason") or "").strip()
    result = PAPER.manual_reset_loss_latch(
        f"paper-manual-reset:{iso_utc(utc_now())}", reason, operator_confirmed=bool(reason)
    )
    if not result.get("ok"):
        raise HTTPException(status_code=409, detail=result.get("reason", "PAPER loss reset refused."))
    TELEGRAM.enqueue(f"paper-loss-reset:{iso_utc(utc_now())}", "PAPER — loss latch resetat manual; motorul este oprit și necesită START separat.")
    return result


def require_synthetic_paper_enabled() -> None:
    if not SYNTHETIC_PAPER_ENABLED or SYNTHETIC_PAPER is None:
        raise HTTPException(status_code=404, detail="Synthetic PAPER is disabled.")


def get_synthetic_paper_status(x_paper_control_token: str | None = Header(default=None)) -> dict:
    require_synthetic_paper_enabled()
    require_paper_control_token(x_paper_control_token)
    return SYNTHETIC_PAPER.status()


async def start_synthetic_paper(x_paper_control_token: str | None = Header(default=None)) -> dict:
    require_synthetic_paper_enabled()
    require_paper_control_token(x_paper_control_token)
    result = SYNTHETIC_PAPER.start()
    if not result.get("ok"):
        raise HTTPException(status_code=409, detail=result.get("reason", "Synthetic PAPER start refused."))
    await sockets.request_dashboard_update()
    return result


async def stop_synthetic_paper(x_paper_control_token: str | None = Header(default=None)) -> dict:
    require_synthetic_paper_enabled()
    require_paper_control_token(x_paper_control_token)
    result = SYNTHETIC_PAPER.stop()
    if not result.get("ok"):
        raise HTTPException(status_code=409, detail=result.get("reason", "Synthetic PAPER stop refused."))
    await sockets.request_dashboard_update()
    return result


async def close_synthetic_paper_position(x_paper_control_token: str | None = Header(default=None)) -> dict:
    require_synthetic_paper_enabled()
    require_paper_control_token(x_paper_control_token)
    result = SYNTHETIC_PAPER.close_position()
    if not result.get("ok"):
        raise HTTPException(status_code=409, detail=result.get("reason", "Synthetic PAPER close refused."))
    await sockets.request_dashboard_update()
    return result


if SYNTHETIC_PAPER_ENABLED:
    app.add_api_route("/api/v1/synthetic-paper/status", get_synthetic_paper_status, methods=["GET"], name="get_synthetic_paper_status")
    app.add_api_route("/api/v1/synthetic-paper/start", start_synthetic_paper, methods=["POST"], name="start_synthetic_paper")
    app.add_api_route("/api/v1/synthetic-paper/stop", stop_synthetic_paper, methods=["POST"], name="stop_synthetic_paper")
    app.add_api_route("/api/v1/synthetic-paper/close", close_synthetic_paper_position, methods=["POST"], name="close_synthetic_paper_position")


@app.get("/api/v1/telegram/status")
def get_telegram_status() -> dict:
    return {
        "configured": TELEGRAM.configured,
        "connectivity": DB.dashboard()["connectivity"]["telegram"],
        "outbox": DB.telegram_outbox_counts(),
    }


@app.get("/api/v1/bot/settings", dependencies=[Depends(require_api_token)])
def get_bot_price_settings() -> dict:
    return DB.get_bot_settings()


def _price_cents_x100(raw_value: Any, *, field: str, minimum: Decimal, maximum: Decimal) -> int:
    if isinstance(raw_value, bool):
        raise HTTPException(status_code=422, detail=f"{field} must have at most two decimal places.")
    try:
        value = Decimal(str(raw_value))
    except (InvalidOperation, TypeError, ValueError):
        raise HTTPException(status_code=422, detail=f"{field} must be a valid decimal price.")
    scaled = value * Decimal("100")
    if (not value.is_finite() or value < minimum or value > maximum
            or scaled != scaled.to_integral_value()):
        raise HTTPException(
            status_code=422,
            detail=f"{field} must be between {minimum:.2f} and {maximum:.2f} cents with at most two decimal places.",
        )
    return int(scaled)


@app.put("/api/v1/bot/settings", dependencies=[Depends(require_api_token)])
def update_bot_price_settings(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="Settings payload must be an object.")
    current = DB.get_bot_settings()
    if {"max_buy_price_cents", "max_buy_price_cents_exact"} & payload.keys():
        # An old page still open: the single price no longer exists, so it must not look as if it were saved.
        raise HTTPException(status_code=422, detail="Prețul se alege acum după λ. Reîncarcă pagina.")
    steps = None
    if "buy_steps" in payload:
        wanted = payload["buy_steps"]
        if not isinstance(wanted, list) or len(wanted) != len(price_steps.DEFAULT_X100):
            raise HTTPException(status_code=422, detail="buy_steps must hold six prices.")
        steps = [_price_cents_x100(price, field="buy_steps", minimum=Decimal(price_steps.MIN_X100) / 100,
                                   maximum=Decimal(price_steps.MAX_X100) / 100) for price in wanted]

    if "min_sell_price_cents_exact" in payload:
        sell_x100 = _price_cents_x100(
            payload["min_sell_price_cents_exact"], field="min_sell_price_cents_exact",
            minimum=Decimal("80"), maximum=Decimal("99.99"),
        )
    else:
        sell_x100 = int(current["min_sell_price_cents_x100"])

    mode = payload.get("stake_mode", current["stake_mode"])
    if mode not in ("fixed", "unlimited"):
        raise HTTPException(status_code=422, detail="stake_mode must be fixed or unlimited.")
    raw_amount = payload.get("stake_amount_usdc", current["stake_amount_usdc"])
    if isinstance(raw_amount, bool):
        raise HTTPException(status_code=422, detail="stake_amount_usdc must be an integer from 1 to 5000.")
    try:
        amount = Decimal(str(raw_amount))
    except (InvalidOperation, TypeError, ValueError):
        raise HTTPException(status_code=422, detail="stake_amount_usdc must be an integer from 1 to 5000.")
    if not amount.is_finite() or amount != amount.to_integral_value() or amount < 1 or amount > 5000:
        raise HTTPException(status_code=422, detail="stake_amount_usdc must be an integer from 1 to 5000.")
    minutes = {}
    for field, last in (("exclude_minute", 90), ("min_minute", 60)):
        raw_minute = payload.get(field, current[field])
        try:
            minute = None if isinstance(raw_minute, bool) else Decimal(str(raw_minute))
        except (InvalidOperation, TypeError, ValueError):
            minute = None
        if minute is None or not minute.is_finite() or minute != minute.to_integral_value() or not 1 <= minute <= last:
            raise HTTPException(status_code=422, detail=f"{field} must be an integer from 1 to {last}.")
        minutes[field] = int(minute)
    if minutes.keys() & payload.keys() and minutes["min_minute"] >= minutes["exclude_minute"]:
        raise HTTPException(status_code=422, detail="„Cumpără de la minutul” trebuie să fie mai mic decât „Până la minutul”.")
    if (steps or "min_sell_price_cents_exact" in payload) and max(steps or current["buy_steps_x100"]) >= sell_x100:
        raise HTTPException(status_code=422, detail="Prețul de cumpărare trebuie să fie sub cel de vânzare.")
    return DB.update_bot_settings(
        iso_utc(utc_now()), stake_mode=mode, stake_amount_usdc=int(amount), buy_steps_x100=steps,
        **{field: value for field, value in minutes.items() if field in payload},
        min_sell_price_cents_x100=sell_x100,
    )


def _bots_change(change: Any, *args: Any) -> None:
    try:
        change(DB, *args)
    except bots.BotError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


async def _bots_answer() -> dict:
    LIVE_ENGINE.wake()  # a bot switched off gives up its waiting BUY at once
    data = await asyncio.to_thread(dashboard_snapshot)
    await sockets.request_dashboard_update()
    return {"bots": data["bots"], "split": data["split"]}


@app.put("/api/v1/bots/{bot_id}", dependencies=[Depends(require_api_token)])
async def change_bot(bot_id: str, payload: dict) -> dict:
    """Its switch or its stake."""
    now = iso_utc(utc_now())
    if set(payload) == {"enabled"}:
        await asyncio.to_thread(_bots_change, bots.set_enabled, bot_id, payload["enabled"], now)
    elif "stake_mode" in payload and set(payload) <= {"stake_mode", "stake_amount_usdc"}:
        await asyncio.to_thread(_bots_change, bots.set_stake, bot_id, payload["stake_mode"],
                                payload.get("stake_amount_usdc"), now)
    else:
        raise HTTPException(status_code=422, detail="Trimite butonul sau miza botului.")
    return await _bots_answer()


@app.put("/api/v1/bots/{bot_id}/program", dependencies=[Depends(require_api_token)])
async def change_bot_program(bot_id: str, payload: dict) -> dict:
    """Its hours and the number of won bets after which it stops; ``start`` also switches it on."""
    if set(payload) != {"from", "to", "stop_wins", "start"}:
        raise HTTPException(status_code=422, detail="Trimite programul întreg al botului.")
    await asyncio.to_thread(_bots_change, bots.set_program, bot_id, payload["from"], payload["to"],
                            payload["stop_wins"], payload["start"], iso_utc(utc_now()))
    return await _bots_answer()


@app.post("/api/v1/bots/{bot_id}/money", dependencies=[Depends(require_api_token)])
async def move_bot_money(bot_id: str, payload: dict) -> dict:
    """Give a bot unallocated money or take back its free money. Bookkeeping only: nothing moves on Polymarket."""
    def change() -> None:
        giving = payload.get("direction") == "give"
        if not giving and payload.get("direction") != "take":
            raise bots.BotError("Alege Adaugă sau Ia.")
        amount, now = bots.parse_amount(payload.get("amount")), utc_now()

        def unallocated(conn) -> bots.Split:
            if withdrawal.in_progress(conn, now):
                raise bots.BotError("O retragere este în curs. Dă bani după ce se termină.")
            return BOTS_MONEY.split(conn, bots.reading(polymarket_account_status()), now)
        bots.move_money(DB, bot_id, amount if giving else -amount, unallocated, iso_utc(now))

    try:
        await asyncio.to_thread(change)
    except bots.BotError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return await _bots_answer()


@app.put("/api/v1/withdrawal", dependencies=[Depends(require_api_token)])
async def save_withdrawal(payload: dict) -> dict:
    try:
        result = await asyncio.to_thread(withdrawal.save, DB, payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    await sockets.request_dashboard_update()
    return result


@app.post("/api/v1/withdrawal/stop", dependencies=[Depends(require_api_token)])
async def stop_withdrawal() -> dict:
    result = await asyncio.to_thread(withdrawal.stop, DB)
    await sockets.request_dashboard_update()
    return result


@app.put("/api/v1/notifications", dependencies=[Depends(require_api_token)])
async def save_notification_settings(payload: dict) -> dict:
    try:
        changes = notifications.validate(payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    result = await asyncio.to_thread(DB.update_notification_settings, changes, iso_utc(utc_now()))
    await sockets.request_dashboard_update()
    return {"settings": result}


@app.post("/api/v1/notifications/test", dependencies=[Depends(require_api_token)])
async def send_test_notification(payload: dict) -> dict:
    """Send one sample to Telegram, whatever the switches say. It never touches trading."""
    option = payload.get("option") if isinstance(payload, dict) else None
    if not isinstance(option, str) or option not in notifications.OPTIONS:
        raise HTTPException(status_code=422, detail="Opțiune necunoscută.")
    if not TELEGRAM.configured:
        raise HTTPException(status_code=409, detail="Telegram nu este configurat pe server.")
    event_id = f"{notifications.TEST_PREFIX}{option}:{iso_utc(utc_now())}"
    if not await asyncio.to_thread(TELEGRAM.enqueue, event_id, notifications.sample_message(option)):
        raise HTTPException(status_code=503, detail="Mesajul de test nu a putut fi trimis.")
    return {"queued": True}


@app.post("/api/v1/bot/start", dependencies=[Depends(require_api_token)])
async def start_bot() -> dict:
    global LIVE_START_IN_PROGRESS, LIVE_START_CANCEL_REQUESTED
    if LIVE_START_IN_PROGRESS:
        raise HTTPException(
            status_code=409,
            detail={"code": "live_start_in_progress", "message": "START este deja în curs de verificare."},
        )
    LIVE_START_IN_PROGRESS = True
    LIVE_START_CANCEL_REQUESTED = False
    try:
        try:
            await sockets.request_dashboard_update()
        except Exception:
            LOGGER.exception("Could not broadcast LIVE start-preflight state")
        return await _start_bot_impl()
    finally:
        LIVE_START_IN_PROGRESS = False
        LIVE_START_CANCEL_REQUESTED = False


async def _start_bot_impl() -> dict:
    account = polymarket_account_status()
    live_work_pending = bool(
        DB.live_open_positions() or DB.live_orders_requiring_reconciliation()
    )
    account_ready, blockers = polymarket_account_readiness(
        account, allow_zero_collateral=live_work_pending,
    )
    if not account_ready:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "polymarket_account_not_ready",
                "message": "START refuzat: contul Polymarket nu este complet conectat și autorizat.",
                "blockers": blockers,
            },
        )
    if LIVE_START_CANCEL_REQUESTED:
        raise HTTPException(
            status_code=409,
            detail={"code": "start_cancelled_by_stop", "message": "START a fost anulat de comanda STOP."},
        )
    try:
        preflight = await LIVE_ENGINE.preflight()
    except LiveTradingPreflightError as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": exc.code, "message": START_REFUSALS.get(exc.code, str(exc))},
        ) from exc
    except Exception as exc:
        LOGGER.exception("LIVE trading preflight failed")
        raise HTTPException(
            status_code=503,
            detail={"code": "live_preflight_failed",
                    "message": "Verificarea LIVE read-only nu a putut fi finalizată."},
        ) from exc

    if LIVE_START_CANCEL_REQUESTED:
        raise HTTPException(
            status_code=409,
            detail={"code": "start_cancelled_by_stop", "message": "START a fost anulat de comanda STOP."},
        )

    now = iso_utc(utc_now())
    with DB.connection() as conn:
        current = conn.execute("SELECT state FROM live_engine_control WHERE id=1").fetchone()
        if current is None:
            raise HTTPException(
                status_code=503,
                detail={"code": "live_engine_control_missing",
                        "message": "Starea de siguranță LIVE nu este inițializată."},
            )
        if str(current["state"]) != "stopped":
            raise HTTPException(
                status_code=409,
                detail={"code": "bot_not_stopped", "message": "Botul nu este în starea stopped."},
            )
        conn.execute(
            "UPDATE live_engine_control SET state='running',message=?,updated_at_utc=? WHERE id=1",
            ("LIVE pornit după verificările read-only ale contului și portofelului.", now),
        )
        conn.execute(
            "INSERT INTO audit_log(event_type,detail,created_at_utc) VALUES (?,?,?)",
            ("live_bot_started", json.dumps(preflight, separators=(",", ":")), now),
        )
    LIVE_ENGINE.notify_start()
    try:
        TELEGRAM.enqueue(notifications.notify_id("live_control", f"start:{now}"),
                         control_messages.started(DB, utc_now()))
    except Exception:
        LOGGER.exception("Could not enqueue Telegram START notification")
    await sockets.request_dashboard_update()
    return {"state": "running", "message": "LIVE bot pornit.", "preflight": preflight}


@app.post("/api/v1/bot/stop", dependencies=[Depends(require_api_token)])
async def stop_bot() -> dict:
    global LIVE_START_CANCEL_REQUESTED
    if LIVE_START_IN_PROGRESS and LIVE_ENGINE._bot_state() == "stopped":
        LIVE_START_CANCEL_REQUESTED = True
        message = "START a fost anulat înainte ca motorul LIVE să pornească."
        await sockets.request_dashboard_update()
        return {"state": "stopped", "message": message}
    now = iso_utc(utc_now())
    result = await LIVE_ENGINE.request_stop(now)
    if result.get("ok") is not True:
        raise HTTPException(
            status_code=409,
            detail={"code": result.get("code") or "bot_not_running", "message": "Botul nu rulează."},
        )
    next_state = str(result["state"])
    message = str(result["message"])
    try:
        # While a BUY is still being cancelled the worker sends the message once it has stopped.
        if next_state == "stopped":
            TELEGRAM.enqueue(f"live-stop:v1:{now}", control_messages.stopped(DB))
    except Exception:
        LOGGER.exception("Could not enqueue Telegram STOP notification")
    await sockets.request_dashboard_update()
    return {"state": next_state, "message": message}


@app.websocket("/ws/dashboard")
async def dashboard_websocket(socket: WebSocket) -> None:
    await socket.accept()
    cookie_token = socket.cookies.get(SESSION_COOKIE_NAME)
    try:
        cookie_valid = await asyncio.to_thread(dashboard_session_is_valid, cookie_token)
    except HTTPException:
        await socket.close(code=1011, reason="Session store unavailable.")
        return
    if not cookie_valid:
        try:
            authentication = await asyncio.wait_for(socket.receive_json(), timeout=10)
        except (asyncio.TimeoutError, WebSocketDisconnect, ValueError):
            await socket.close(code=4401, reason="Authentication required.")
            return
        supplied_token = authentication.get("token") if isinstance(authentication, dict) and authentication.get("type") == "authenticate" else None
        if not api_token_is_valid(supplied_token):
            await socket.close(code=4401, reason="Unauthorized.")
            return
    sockets.clients.add(socket)
    try:
        initial_snapshot = await asyncio.to_thread(dashboard_snapshot)
        await socket.send_json({"type": "dashboard", "data": initial_snapshot})
        while True:
            try:
                await asyncio.wait_for(socket.receive_text(), timeout=25)
            except asyncio.TimeoutError:
                await socket.send_json({"type": "heartbeat", "at_utc": iso_utc(utc_now())})
    except WebSocketDisconnect:
        sockets.disconnect(socket)
    except Exception:
        sockets.disconnect(socket)


if FRONTEND.is_dir():
    app.mount("/assets", StaticFiles(directory=FRONTEND / "assets"), name="assets")


@app.get("/", include_in_schema=False)
def frontend_index():
    index = FRONTEND / "index.html"
    if not index.is_file():
        raise HTTPException(status_code=404, detail="Frontend not installed")
    # Google, Bing etc. must not list the bot.
    return FileResponse(index, headers={"X-Robots-Tag": "noindex, nofollow, noarchive"})

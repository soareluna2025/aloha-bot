from __future__ import annotations

import asyncio
import logging
import sqlite3
from datetime import datetime, timedelta, timezone
from decimal import ROUND_DOWN, Decimal
from typing import Any, Callable

from . import bots, control_messages, notifications, telegram_texts
from .alerts import BOT_COMMANDS
from .entry_choice import _market_ask, entry_rank, next_choice, shots_on_target
from .live_engine import reconcile_persisted_order, submit_persisted_order
from .reconciliation import (
    SHARE_DUST, find_redeem_transaction, follow_trades, record_outside_sales, trades_to_follow,
)
from .live_trading import (
    best_entry_price,
    build_fak_sell_arguments,
    build_limit_arguments,
    LIMIT_BUY_TRIGGER_OFFSET,
    limit_buy_price,
    plan_limit_entry,
    stake_setting,
    resolve_sell_minimum_price,
    collateral_usdc_from_base_units,
    parse_account_trade,
    is_trade_for_order,
)
from .match_eligibility import match_minute, within_selection_window
from .market_prices import quote_for_dashboard
from .paper import TEMPORARY_LIVE_SOURCE, evaluate_entry_candidate, match_max_age
from .price_steps import limit_x100, match_lambda
from .polymarket_deposit_wallet import (
    PolymarketDepositWalletSDK,
    fetch_geoblock_state,
)
from .market_stream import MarketBookState, MarketStream
from .private_market_data import PrivateMarketData, default_market_data, parse_order_book, to_plain

LOGGER = logging.getLogger(__name__)
JOURNAL = logging.getLogger("uvicorn.error")  # the only logger whose INFO lines reach the journal

PERPS_DEPOSIT_CONTRACT = "0xDCa4af75705dbB50f62437045afF9921947917d2"

def _clob_approvals_confirmed(approvals):
    full = approvals.get("is_fully_approved") is True if isinstance(approvals, dict) else getattr(approvals, "is_fully_approved", False) is True
    if full: return True
    missing = approvals.get("missing") if isinstance(approvals, dict) else getattr(approvals, "missing", None)
    erc20 = missing.get("erc20") if isinstance(missing, dict) else getattr(missing, "erc20", None)
    erc1155 = missing.get("erc1155") if isinstance(missing, dict) else getattr(missing, "erc1155", None)
    if not isinstance(erc20, (list, tuple)) or not isinstance(erc1155, (list, tuple)) or erc1155 or not erc20: return False
    return all(isinstance((spender := (item.get("spender") if isinstance(item, dict) else getattr(item, "spender", None))), str) and spender.lower() == PERPS_DEPOSIT_CONTRACT.lower() for item in erc20)
# With execution off the entry scan resolves every queued market; keep it well below CLOB rate limits.
DRY_RUN_SCAN_SECONDS = 15
# With execution on, the price has to be seen while it is still inside the one-cent entry window.
LIVE_SCAN_SECONDS = 1
# A resting BUY is pulled when AlohaScan has been silent for this long (placing needs 10 s).
RESTING_BUY_MAX_DATA_AGE_SECONDS = 90
# The temporary source speaks every one or two minutes (measured on 2 January 2027): at 90 s every waiting order was
# pulled between two readings. Only while the Polymarket score channel is alive; a new BUY keeps its stricter limit.
RESTING_BUY_TEMPORARY_AGE_SECONDS = 180
# Pause before re-sending an order for the same match or position after an attempt.
ORDER_RETRY_SECONDS = 30
# A resting BUY is pulled for these before anything else in the pass.
URGENT_CANCEL_REASONS = {"goal", "goal_confirmation_pending", "goal_confirmed_after_grace_period", "red_card",
                         "match_finished"}
# How often open positions are compared with the wallet and the account trades.
POSITION_SYNC_SECONDS = 10
# Polymarket unreachable: keep trying silently this long before the Telegram alert.
CONNECTION_ALERT_SECONDS = 60
CONNECTION_FAULT_GAP_SECONDS = 120
# The wallet must show fewer shares for this long, over several reads, before the database follows.
WALLET_SHORTFALL_SECONDS = 300
WALLET_SHORTFALL_READS = 3
# A signed redemption expires after 600 s (Polymarket SDK). Only later than that, with the shares
# still in the wallet over several reads, is it certain that it can no longer go through.
REDEEM_RETRY_AFTER_SECONDS = 900
HALF_PAYOUT = Decimal("0.5")  # what Polymarket pays for a share of a match without a result
HALF_CONFIRM_SECONDS = 600
REDEEM_HELD_READS = 3
# Without proof either way for this long, the owner is told (again every hour).
REDEEM_UNPROVEN_ALERT_SECONDS = 1800
# Waits between attempts while Polymarket keeps refusing the SELL of one position. The first one is short:
# right after a BUY the shares may take a few seconds to reach the wallet.
SELL_REFUSAL_WAITS_SECONDS = (3, 30, 120, 600, 3600)
# The best match has no fresh price: wait this long for it before taking the next one, at most once
# per PRICE_WAIT_AGAIN_SECONDS and match, so that a match without a market does not hold the bot.
PRICE_WAIT_SECONDS = 5
PRICE_WAIT_AGAIN_SECONDS = 60
_PRICE_MISSING = {"market_quote_not_websocket_valid", "market_quote_stale_or_unsynchronized",
                  "full_order_book_depth_missing", "ask_depth_missing"}
# A rejected BUY is retried on the same match this many times in total before moving on.
REJECTED_BUY_ATTEMPTS = 3
# A match whose live price is above its step is read from Polymarket in full only this often: the price stream
# tells at once when it comes down, and only then is everything about it read again before the BUY.
FULL_READ_SECONDS = 15
# How often a reason that blocks the buying is read again while there is no match to buy.
WALLET_RECHECK_SECONDS = 30


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _field(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, dict):
        return value.get(name, default)
    return getattr(value, name, default)


_TERMINAL_POSITION_STATUSES = {
    "REDEEMABLE", "REDEEMED", "RESOLVED", "SETTLED", "CLOSED", "ARCHIVED", "CANCELLED", "CANCELED",
}


def _is_terminal_position(item: Any) -> bool:
    """True for a wallet position whose market is already resolved (nothing left to trade)."""
    if _field(item, "redeemable", False) is True or _field(item, "archived", False) is True:
        return True
    return str(_field(item, "status", "") or "").strip().upper() in _TERMINAL_POSITION_STATUSES


def _balance_data(value: Any) -> dict[str, Any]:
    if hasattr(value, "model_dump"):
        data = value.model_dump(mode="json", by_alias=True)
        return data if isinstance(data, dict) else {}
    return value if isinstance(value, dict) else {}


def _order_id(value: Any) -> str:
    return str(_field(value, "id", "") or "")


def _match_name(match: dict[str, Any]) -> str:
    home = match.get("home_team") or match.get("home") or {}
    away = match.get("away_team") or match.get("away") or {}
    if not isinstance(home, dict):
        home = {"name": home}
    if not isinstance(away, dict):
        away = {"name": away}
    return f"{home.get('name') or 'Home'} vs {away.get('name') or 'Away'}"


def parse_order_book_meta(book: Any) -> tuple[Decimal, Decimal] | None:
    """Tick and minimum size of a book; asks may be empty when we only want to sell."""
    data = to_plain(book)
    try:
        tick = Decimal(str(data["tick_size"]))
        minimum = Decimal(str(data["min_order_size"]))
    except Exception:
        return None
    return (tick, minimum) if Decimal("0") < tick < 1 and minimum > 0 else None


class LiveTradingPreflightError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class LiveTradingEngine:
    """One LIVE worker for every bot: each bot holds at most one bet or BUY order, with its own money.

    All external writes pass through durable intents."""

    def __init__(
        self,
        database: Any,
        unused_dependency: Any,
        telegram: Any,
        *,
        sdk_factory: Callable[[], Any] | None = None,
        geoblock_checker: Callable[[], Any] | None = None,
        sleep: Callable[[float], Any] = asyncio.sleep,
        market_data_factory: Callable[[Any], Any] | None = None,
        market_stream_factory: Callable[..., Any] | None = None,
        execution_enabled: bool = False,
        score_blocker: Callable[[dict[str, Any]], str | None] | None = None,
    ) -> None:
        self.database = database
        # Goals seen directly on Polymarket (score_feed.py); None = no such source.
        self.score_blocker = score_blocker or (lambda match: None)
        # Real order submission is OFF unless a caller opts in explicitly. With it off the
        # worker still plans entries from private market data, but only records the decision.
        self.execution_enabled = execution_enabled is True
        self.market_data_factory = market_data_factory or default_market_data
        self.market_stream_factory = market_stream_factory or MarketStream
        self._market_stream_state = None
        self._market_stream_task = None
        self._market_stream_stop = None
        self._market_stream_assets = ()
        self.last_entry_decisions: dict[str, dict[str, Any]] = {}
        self._connection_faults: dict[str, tuple[datetime, datetime]] = {}
        self.telegram = telegram
        self.sdk_factory = sdk_factory or PolymarketDepositWalletSDK.connect_from_server_credentials
        self.geoblock_checker = geoblock_checker or fetch_geoblock_state
        self.sleep = sleep
        self._sdk: Any | None = None
        self._stop = asyncio.Event()
        self._last_geoblock_check: datetime | None = None
        self._last_entry_scan_at: datetime | None = None
        self._trading_allowed = False
        self._geoblock_allowed = False
        self._last_gate_blocker: str | None = None
        self._startup_recovery_done = False
        # Serialize the final BUY submission boundary against an explicit STOP request.
        self._entry_lock = asyncio.Lock()
        self._cycle_lock = asyncio.Lock()
        self._last_stop_cancel_at: datetime | None = None
        self._last_attempt: dict[str, datetime] = {}
        self._wake_event = asyncio.Event()
        self._no_longer_clean: set[str] = set()  # matches with a goal or a red card, already told
        # Why the wallet blocks every entry (shown on the dashboard); None when it does not.
        self.wallet_blocker: str | None = None
        self._last_position_sync: datetime | None = None
        self._last_trade_check: datetime | None = None
        # position id -> (first time the wallet showed fewer shares, reads since then)
        self._shortfalls: dict[str, tuple[datetime, int]] = {}
        # position id -> reads in a row that still show the shares of an unanswered redemption
        self._redeem_held: dict[str, int] = {}
        self._half_since: dict[str, datetime] = {}  # position -> since when its market pays half
        # position id -> (refusals in a row, time of the last one, its reason)
        self._refused_sells: dict[str, tuple[int, datetime, str]] = {}
        # (bot id, match id) -> (attempts used, time of the last one) after a rejected BUY
        self._rejected_buys: dict[tuple[str, str], tuple[int, datetime]] = {}
        # match id -> since when its missing price is waited for
        self._price_waits: dict[str, datetime] = {}
        # bot id -> the match whose BUY is being moved to the new market price: bought first, without a pause.
        self._moving_buys: dict[str, str] = {}
        # match id -> (its market as read in full, when): see FULL_READ_SECONDS
        self._market_reads: dict[str, tuple[dict[str, Any], datetime]] = {}
        self._last_wallet_check: datetime | None = None
        # exchange order id -> last cancel reason written down (a cancel can take several tries)
        self._cancel_reasons: dict[str, str] = {}

    def _bot_state(self) -> str:
        with self.database.connection() as conn:
            row = conn.execute("SELECT state FROM live_engine_control WHERE id=1").fetchone()
        return str(row["state"]) if row else "stopped"

    def _set_bot_state(self, state: str, message: str, now_utc: str) -> None:
        with self.database.connection() as conn:
            conn.execute(
                "UPDATE live_engine_control SET state=?,message=?,updated_at_utc=? WHERE id=1",
                (state, message, now_utc),
            )

    async def request_stop(self, now_utc: str) -> dict[str, Any]:
        """Persist STOP immediately and expose stopped only after the active cycle is quiescent."""
        with self.database.connection() as conn:
            current = conn.execute(
                "SELECT state FROM live_engine_control WHERE id=1"
            ).fetchone()
            current_state = str(current["state"]) if current else "stopped"
            if current_state not in {"running", "stopping"}:
                return {"ok": False, "code": "bot_not_running", "state": current_state}
            # Keep START locked out until the active worker cycle has fully quiesced.
            conn.execute(
                "UPDATE live_engine_control SET state='stopping',message=?,updated_at_utc=? WHERE id=1",
                ("STOP solicitat: se anulează ordinul de cumpărare; nu se mai execută strategia.", now_utc),
            )

        self._wake_event.set()
        async with self._cycle_lock:
            pending_buy = self._pending_buys()
            next_state = "stopping" if pending_buy else "stopped"
            final_message = (
                "STOP solicitat: ordinul de cumpărare este anulat și reconciliat."
                if pending_buy else "Botul este oprit. Un ordin de vânzare deja pus rămâne în Polymarket."
            )
            self._set_bot_state(next_state, final_message, now_utc)
        return {"ok": True, "state": next_state, "message": final_message}

    def _pending_buys(self) -> list[dict[str, Any]]:
        return [item for item in self.database.live_orders_requiring_reconciliation()
                if str(item.get("side") or "").upper() == "BUY"]

    async def _connect_sdk(self) -> Any:
        if self._sdk is None:
            self._sdk = await self.sdk_factory()
        return self._sdk

    async def _stop_market_stream(self) -> None:
        stop, task = self._market_stream_stop, self._market_stream_task
        self._market_stream_stop = None
        self._market_stream_task = None
        self._market_stream_state = None
        self._market_stream_assets = ()
        if stop is not None:
            stop.set()
        if task is not None:
            try:
                await asyncio.wait_for(task, timeout=2.0)
            except asyncio.TimeoutError:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            except Exception:
                LOGGER.exception("Could not stop LIVE market stream")

    async def _markets_with_websocket(self, sdk: Any, markets: dict, now: datetime) -> dict:
        assets = tuple(sorted({str(m.get("yes_asset_id")) for m in markets.values() if m.get("status") == "matched" and m.get("yes_asset_id")}))
        # A client without a stream (test doubles) keeps the REST quote; the real one always has it.
        if not assets or (self.market_stream_factory is MarketStream and not hasattr(sdk, "subscribe")):
            return markets
        if self._market_stream_task is None or self._market_stream_task.done():
            await self._stop_market_stream()
            state = MarketBookState(list(assets))
            added = set(assets)
            stop = asyncio.Event()
            async def reconcile(asset_id):
                raw = await sdk.get_order_book(asset_id=asset_id)
                return parse_order_book(raw, datetime.now(timezone.utc))
            stream = self.market_stream_factory(sdk, state, reconcile_book=reconcile, name="cumpărare")
            self._market_stream_state = state
            self._market_stream_stop = stop
            self._market_stream_assets = assets
            self._market_stream_task = asyncio.create_task(stream.run(stop))
        else:
            # A match that starts, scores or ends changes the list: the others keep their live price.
            state = self._market_stream_state
            added = set(assets) - set(self._market_stream_assets)
            for asset in set(self._market_stream_assets) - set(assets):
                state.untrack(asset)
            for asset in added:
                state.track(asset)
            self._market_stream_assets = assets
        snapshots = {}
        for attempt in range(20):
            snapshots = {asset: state.snapshot(asset, datetime.now(timezone.utc)) for asset in assets}
            # Only a new market is waited for: one without a price must not slow down the others.
            if all(snapshots[asset].get("quote_valid") is True for asset in added):
                break
            if attempt < 19:
                await asyncio.sleep(0.05)
        result = dict(markets)
        for source_id, market in markets.items():
            if market.get("status") != "matched":
                continue
            asset = str(market.get("yes_asset_id") or "")
            snap = snapshots.get(asset) or {}
            if snap.get("quote_valid") is not True:
                # No live price yet: block the entry, but keep the book so this is not reported
                # as a planning error (or as a balance problem).
                result[source_id] = {**market, "quote_valid": False, "quote_connection": None,
                                     "quote_reason": snap.get("reason") or "websocket_no_snapshot"}
                continue
            book = dict(snap.get("book") or {})
            book["min_order_size"] = (market.get("book") or {}).get("min_order_size")
            result[source_id] = {**market, "quote_valid": snap.get("quote_valid") is True, "quote_connection": "websocket" if snap.get("quote_valid") is True else None, "quote_confirmed_at_utc": snap.get("quote_confirmed_at_utc"), "quote_reason": snap.get("reason") or "websocket_no_snapshot", "book": book}
        return result

    async def _close_sdk(self) -> None:
        await self._stop_market_stream()
        sdk, self._sdk = self._sdk, None
        if sdk is not None:
            try:
                await sdk.close()
            except Exception:
                LOGGER.exception("Could not close LIVE Deposit Wallet SDK")

    def _has_untracked_wallet_positions(self, wallet_positions: list[Any], now: datetime | None = None) -> bool:
        """True only for shares that no bot bought.

        The wallet reading lags behind our own trades, so fewer shares than booked, shares of a bet that
        has just ended and shares of an order still being filled are ours, not somebody else's.
        """
        now = now or _utc_now()
        recent = _iso(now - timedelta(seconds=WALLET_SHORTFALL_SECONDS))
        moving = {str(item.get("position_id")) for item in self.database.live_orders_requiring_reconciliation()}
        expected: dict[tuple[str, str], Decimal] = {}
        settling: set[tuple[str, str]] = set(self.database.live_assets_closed_since(recent))
        for item in self.database.live_open_positions():
            try:
                shares = Decimal(str(item.get("filled_shares") or "0"))
            except Exception as exc:
                raise ValueError("Persisted LIVE position size is invalid.") from exc
            if not shares.is_finite() or shares < 0:
                raise ValueError("Persisted LIVE position size is invalid.")
            identity = (str(item.get("condition_id") or ""), str(item.get("asset_id") or ""))
            if shares > 0:
                expected[identity] = expected.get(identity, Decimal("0")) + shares
            if str(item["id"]) in moving or str(item.get("updated_at_utc") or "") >= recent:
                settling.add(identity)

        observed: dict[tuple[str, str], Decimal] = {}
        for item in wallet_positions:
            try:
                size = Decimal(str(_field(item, "current_size", "0") or "0"))
            except Exception as exc:
                raise ValueError("Deposit Wallet returned an invalid position size.") from exc
            if not size.is_finite() or size < 0:
                raise ValueError("Deposit Wallet returned an invalid position size.")
            if size > 0:
                identity = (
                    str(_field(item, "condition_id", "") or ""),
                    str(_field(item, "asset_id", "") or ""),
                )
                # A resolved or redeemable position that the engine does not own cannot interfere
                # with new entries, so it must not block START or the entry scan.
                if identity not in expected and _is_terminal_position(item):
                    continue
                observed[identity] = observed.get(identity, Decimal("0")) + size
        return any(identity not in settling and size - expected.get(identity, Decimal("0")) >= SHARE_DUST
                   for identity, size in observed.items())

    def _foreign_orders(self, open_orders: list[Any]) -> list[Any]:
        """The waiting orders that no bot placed."""
        ours = self.database.live_exchange_order_ids()
        # An order whose answer was lost has no ID yet: until it is found, one on its market may be it.
        unanswered = {str(item.get("asset_id")) for item in self.database.live_orders_requiring_reconciliation()
                      if not item.get("exchange_order_id")}
        return [item for item in open_orders if _order_id(item) not in ours
                and str(_field(item, "asset_id", "") or _field(item, "token_id", "") or "") not in unanswered]

    async def _verify_read_only_preflight(self, sdk: Any) -> dict[str, Any]:
        geoblock = await self.geoblock_checker()
        if (
            not isinstance(geoblock, dict)
            or geoblock.get("blocked") is not False
            or not str(geoblock.get("ip") or "").strip()
        ):
            raise LiveTradingPreflightError(
                "polymarket_geoblock_unverified",
                "Polymarket server-IP geoblock check is blocked or unverified.",
            )
        closed_only = await sdk.get_closed_only_mode()
        if closed_only is not False:
            raise LiveTradingPreflightError(
                "polymarket_closed_only_mode_unverified",
                "Polymarket closed-only mode could not be confirmed disabled.",
            )
        approvals = await sdk.get_trading_approvals_state()
        fully_approved = _clob_approvals_confirmed(approvals)
        # Approvals and funding only matter when real orders can be sent. With execution off the
        # engine plans entries and records decisions without spending anything.
        if self.execution_enabled and not fully_approved:
            missing = approvals.get("missing") if isinstance(approvals, dict) else getattr(approvals, "missing", None)
            LOGGER.error("Missing Polymarket trading approvals: %s", missing)
            raise LiveTradingPreflightError(
                "polymarket_trading_approvals_missing",
                "Required Polymarket trading approvals are not confirmed. No approval was submitted.",
            )
        balance = _balance_data(await sdk.get_collateral_balance_allowance())
        available = collateral_usdc_from_base_units(balance.get("balance"))
        live_work_pending = bool(
            self.database.live_open_positions()
            or self.database.live_orders_requiring_reconciliation()
        )
        if self.execution_enabled and not live_work_pending and available <= 0:
            raise LiveTradingPreflightError(
                "polymarket_collateral_empty",
                "Deposit Wallet has no available USDC collateral for a new LIVE entry.",
            )
        open_orders = await sdk.list_wallet_open_orders_all()
        if self._foreign_orders(open_orders):
            raise LiveTradingPreflightError(
                "polymarket_untracked_open_orders",
                "Deposit Wallet has open orders not owned by the LIVE engine; reconcile them first.",
            )
        wallet_positions = await sdk.list_positions_all()
        try:
            untracked_positions = self._has_untracked_wallet_positions(wallet_positions)
        except ValueError as exc:
            raise LiveTradingPreflightError(
                "polymarket_position_state_invalid", str(exc),
            ) from exc
        if untracked_positions:
            raise LiveTradingPreflightError(
                "polymarket_untracked_positions",
                "Deposit Wallet has open positions not owned by the LIVE engine.",
            )
        return {
            "server_ip": geoblock.get("ip"),
            "country": geoblock.get("country"),
            "available_usdc": str(available),
            "live_work_pending": live_work_pending,
            "open_orders": len(open_orders),
            "approvals_confirmed": fully_approved,
            "closed_only_mode": False,
            "execution_enabled": self.execution_enabled,
        }

    async def preflight(self) -> dict[str, Any]:
        """Read-only readiness check. It never signs, posts, approves, or redeems."""
        sdk = await self.sdk_factory()
        try:
            return await self._verify_read_only_preflight(sdk)
        finally:
            await sdk.close()

    async def _refresh_execution_gate(
        self, sdk: Any, now: datetime, *, force: bool = False,
    ) -> bool:
        if (
            not force
            and self._last_geoblock_check is not None
            and (now - self._last_geoblock_check).total_seconds() < 60
        ):
            return self._trading_allowed
        self._last_geoblock_check = now
        try:
            # Three independent reads, asked together: this runs right before every BUY.
            answers = await asyncio.gather(
                self.geoblock_checker(), sdk.get_closed_only_mode(), sdk.get_trading_approvals_state(),
                return_exceptions=True)
            for answer in answers:
                if isinstance(answer, BaseException):
                    raise answer
            geoblock, closed_only, approvals = answers
            fully_approved = _clob_approvals_confirmed(approvals)
            self._geoblock_allowed = (
                isinstance(geoblock, dict)
                and geoblock.get("blocked") is False
                and bool(str(geoblock.get("ip") or "").strip())
            )
            self._trading_allowed = (
                self._geoblock_allowed
                and closed_only is False
                and fully_approved
            )
            if not self._trading_allowed:
                if not self._geoblock_allowed:
                    blocker = "server_ip_geoblock"
                elif closed_only is not False:
                    blocker = "closed_only_mode"
                else:
                    blocker = "trading_approvals_missing"
                LOGGER.error(
                    "LIVE CLOB execution gate closed: geoblock=%s closed_only=%s approvals=%s",
                    geoblock.get("blocked") if isinstance(geoblock, dict) else "unknown",
                    closed_only, fully_approved,
                )
                if blocker != self._last_gate_blocker:
                    self._enqueue_error("execution-gate", blocker)
                self._last_gate_blocker = blocker
            else:
                self._last_gate_blocker = None
        except Exception as exc:
            self._trading_allowed = False
            self._geoblock_allowed = False
            blocker = "preflight_" + type(exc).__name__
            if blocker != self._last_gate_blocker:
                self._enqueue_error("execution-gate", blocker)
            self._last_gate_blocker = blocker
            LOGGER.exception("LIVE CLOB execution preflight failed: %s", type(exc).__name__)
        return self._trading_allowed

    def notify_start(self) -> None:
        """Wake the worker immediately after the API persists an explicit START."""
        self._rejected_buys.clear()
        self._refused_sells.clear()
        self._wake_event.set()

    def wake(self) -> None:
        """Start the next pass now instead of at the end of its second."""
        self._wake_event.set()

    def note_scores(self, matches: list[dict[str, Any]]) -> None:
        """AlohaScan's news: the first goal or red card of a match starts the next pass now."""
        for match in matches:
            source_id = str(match.get("source_match_id") or "")
            score, cards = match.get("score") or {}, match.get("cards") or {}
            if any(score.get(side) for side in ("home", "away")) or any(
                    cards.get(side) for side in ("home_red", "away_red")):
                if source_id not in self._no_longer_clean:
                    self._no_longer_clean.add(source_id)
                    self.wake()
            else:
                self._no_longer_clean.discard(source_id)

    async def _wait_for_next_cycle(self) -> None:
        try:
            await asyncio.wait_for(self._wake_event.wait(), timeout=1.0)
        except asyncio.TimeoutError:
            pass
        self._wake_event.clear()

    async def run(self) -> None:
        """Background loop. START wakes it immediately; STOP runs only its exit path."""
        while not self._stop.is_set():
            self._release_profit()
            self._finish_programs()
            state = self._bot_state()
            if state not in {"running", "stopping"}:
                try:
                    if not await self.sync_while_stopped():
                        await self._close_sdk()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    LOGGER.exception("Sync while stopped failed: %s", type(exc).__name__)
                    self._enqueue_error("sync", type(exc).__name__)
                    await self._close_sdk()
                await self._wait_for_next_cycle()
                continue
            try:
                sdk = await self._connect_sdk()
                if state == "running" and not self._startup_recovery_done:
                    self.database.recover_live_redeem_submissions(_iso(_utc_now()))
                    self._startup_recovery_done = True
                await self.run_once(sdk=sdk)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                LOGGER.exception("LIVE trading worker cycle failed: %s", type(exc).__name__)
                self._enqueue_error("worker", type(exc).__name__)
            await self._wait_for_next_cycle()
        await self._close_sdk()

    def _release_profit(self) -> None:
        """What a bot with a fixed stake has above it leaves the bot; a failure here never stops the trading."""
        try:
            for bot_id, amount in bots.release_profit(self.database, _iso(_utc_now())).items():
                JOURNAL.info("LIVE bot %s: %s $ above its fixed stake went to the unallocated money", bot_id, amount)
        except Exception:
            LOGGER.exception("Could not release the money above the fixed stake")

    def _finish_programs(self, now: datetime | None = None) -> bool:
        """Switch off the bots whose hour or number of wins has come. False = not known, so nothing may be bought."""
        try:
            now_text = _iso(now or _utc_now())
            for done in bots.finish_programs(self.database, now_text):
                JOURNAL.info("LIVE %s switched off by its program: %s", done["name"], done["why"])
                self.telegram.enqueue(
                    notifications.notify_id("live_control", f"program:{done['id']}:{now_text}"),
                    telegram_texts.bot_program_done(done["name"], done["why"], open_bet=done["open_bet"]))
            return True
        except Exception:
            LOGGER.exception("Could not follow the programs of the bots")
            return False

    async def sync_while_stopped(self) -> bool:
        """STOP still keeps the database true: reads Polymarket, never sends an order.

        Returns False when there is nothing to follow, so the client can be closed.
        """
        if not self.execution_enabled or not (
            self.database.live_open_positions() or self.database.live_orders_requiring_reconciliation()
            or trades_to_follow(self.database, _utc_now())
        ):
            return False
        now = _utc_now()
        if (self._last_position_sync is not None
                and (now - self._last_position_sync).total_seconds() < POSITION_SYNC_SECONDS):
            return True
        sdk = await self._connect_sdk()
        async with self._cycle_lock:
            if self._bot_state() in {"running", "stopping"}:
                return True
            await self._reconcile_pending(sdk, _iso(now))
            await self._follow_trades(sdk, now, _iso(now))
            await self._sync_positions(sdk, now, _iso(now))
        return True

    async def _follow_trades(self, sdk: Any, now: datetime, now_text: str) -> None:
        """Take out of the books what Polymarket cancelled after its order was finished."""
        if (self._last_trade_check is not None
                and (now - self._last_trade_check).total_seconds() < POSITION_SYNC_SECONDS):
            return
        self._last_trade_check = now
        try:
            for trade_id in await follow_trades(self.database, sdk, now, now_utc=now_text):
                JOURNAL.info("LIVE trade %s was cancelled by Polymarket and left the books", trade_id)
        except Exception as exc:
            LOGGER.exception("Could not follow the trades on the chain")
            self._enqueue_error("sync", "trades_" + type(exc).__name__)

    async def _pull_sells_without_shares(self, sdk: Any, now: datetime) -> None:
        """A SELL put for shares whose purchase was then cancelled: it goes, and the rest of the bet is sold anew."""
        for order in self.database.live_orders_requiring_reconciliation():
            order_id = str(order.get("exchange_order_id") or "")
            if str(order.get("side")) != "SELL" or not order["trade_failed"] or not order_id:
                continue
            left = (Decimal(str((order.get("request_json") or {}).get("size") or "0"))
                    - Decimal(str(order.get("filled_shares") or "0")))
            if (left - Decimal(str(order.get("position_shares") or "0")) < SHARE_DUST
                    or not self._may_attempt("cancel:" + order_id, now)):
                continue
            self._note_cancel(order, "purchase_cancelled_by_polymarket")
            try:
                await sdk.cancel_wallet_orders([order_id])
            except Exception as exc:
                LOGGER.exception("Could not cancel a SELL without shares")
                self._last_attempt.pop("cancel:" + order_id, None)
                self._enqueue_error(str(order.get("id")), "cancel_" + type(exc).__name__)

    async def _sync_positions(self, sdk: Any, now: datetime, now_text: str) -> None:
        """Make open positions agree with Polymarket (sold or redeemed outside the bot)."""
        if (self._last_position_sync is not None
                and (now - self._last_position_sync).total_seconds() < POSITION_SYNC_SECONDS):
            return
        self._last_position_sync = now
        positions = self.database.live_open_positions()
        self._shortfalls = {key: value for key, value in self._shortfalls.items()
                            if any(str(item["id"]) == key for item in positions)}
        if not positions:
            return
        for position in positions:
            position_id = str(position["id"])
            try:
                pending = [item for item in self.database.live_orders_requiring_reconciliation()
                           if str(item.get("position_id")) == position_id]
                # An order without an ID could own these trades; it is resolved first.
                if any(not item.get("exchange_order_id") for item in pending):
                    continue
                redeem_status = str(position.get("redeem_status") or "not_started")
                if redeem_status == "submitting":
                    # Redemptions run under the cycle lock held here, so this one was interrupted.
                    self.database.recover_live_redeem_submissions(now_text)
                    continue
                if redeem_status == "reconciliation_required":
                    await self._resolve_unknown_redeem(sdk, position, now, now_text)
                    continue
                if redeem_status != "not_started":
                    continue
                sales = await record_outside_sales(self.database, sdk, position, now_utc=now_text)
                if sales:
                    continue  # the SELL message itself says that it was sold outside the bot
                # While running, _manage_position does this (and also redeems); STOP only records.
                if (not pending and self._bot_state() != "running"
                        and Decimal(str(position.get("filled_shares") or "0")) > 0
                        and await self._market_result(sdk, position) == "lost"):
                    self.database.mark_live_position_lost(position_id, now_text)
                    continue
                await self._follow_wallet(sdk, position, pending, now, now_text)
            except Exception as exc:
                LOGGER.exception("Could not sync LIVE position %s", position_id)
                self._enqueue_error(position_id, "sync_" + type(exc).__name__)

    def _close_dust_positions(self, now_text: str) -> None:
        """Close a position whose rest is too small to sell, or it would keep the bot from buying."""
        pending = {str(item.get("position_id")) for item in self.database.live_orders_requiring_reconciliation()}
        for position in self.database.live_open_positions():
            position_id = str(position["id"])
            left = Decimal(str(position.get("filled_shares") or "0"))
            if (not Decimal("0") < left < SHARE_DUST or position_id in pending
                    or str(position.get("redeem_status") or "not_started") != "not_started"):
                continue
            try:
                self.database.align_live_position_shares(position_id, Decimal("0"), now_text)
                LOGGER.info("Closed LIVE position %s, unsellable rest of %s shares", position_id, left)
            except Exception as exc:
                LOGGER.exception("Could not close the rest of LIVE position %s", position_id)
                self._enqueue_error(position_id, "dust_" + type(exc).__name__)

    async def _resolve_unknown_redeem(
        self, sdk: Any, position: dict[str, Any], now: datetime, now_text: str,
    ) -> None:
        """Settle a redemption whose answer was lost. Reads only; the normal flow redeems again."""
        position_id = str(position["id"])
        tx_hash = await find_redeem_transaction(sdk, position)
        since = datetime.fromisoformat(str(position["redeem_updated_at_utc"]).replace("Z", "+00:00"))
        age = (now - since).total_seconds()
        if tx_hash:
            self._redeem_held.pop(position_id, None)
            market_result = await self._market_result(sdk, position)
            if market_result in {"won", "half"}:
                self.database.mark_live_redeem_reconciled(
                    position_id, "redeemed", now_text, tx_hash,
                    per_share=HALF_PAYOUT if market_result == "half" else Decimal("1"))
            elif age >= REDEEM_UNPROVEN_ALERT_SECONDS:  # paid, but how much is not known: never guessed
                self._enqueue_error(position_id, "redeem_unproven")
            return
        if age < REDEEM_RETRY_AFTER_SECONDS:
            return
        held = Decimal(str(position.get("filled_shares") or "0"))
        wallet = self._wallet_position_shares(
            await sdk.list_positions_all(), asset_id=str(position["asset_id"]),
            condition_id=str(position["condition_id"]),
        )
        if held > 0 and abs(held - wallet) < SHARE_DUST <= wallet:
            reads = self._redeem_held.get(position_id, 0) + 1
            self._redeem_held[position_id] = reads
            if reads >= REDEEM_HELD_READS:
                self._redeem_held.pop(position_id, None)
                self.database.mark_live_redeem_reconciled(position_id, "not_started", now_text)
                self.telegram.enqueue(
                    f"live-sync:v1:redeem-retry:{position_id}:{now_text[:16]}",
                    telegram_texts.redeem_retry(str(position.get("match_name") or "meci"), position.get("bot_name")),
                )
            return
        self._redeem_held.pop(position_id, None)
        if age >= REDEEM_UNPROVEN_ALERT_SECONDS:
            self._enqueue_error(position_id, "redeem_unproven")

    async def _follow_wallet(
        self, sdk: Any, position: dict[str, Any], pending: list[dict[str, Any]],
        now: datetime, now_text: str,
    ) -> None:
        position_id = str(position["id"])
        held = Decimal(str(position.get("filled_shares") or "0"))
        # A BUY in progress, or one the chain has not confirmed, changes the amount; the wallet read lags behind it.
        arriving = "BUY" in self._unsettled(position_id, now)
        if held <= 0 or arriving or any(str(item.get("side") or "").upper() == "BUY" for item in pending):
            self._shortfalls.pop(position_id, None)
            return
        wallet = self._wallet_position_shares(
            await sdk.list_positions_all(), asset_id=str(position["asset_id"]),
            condition_id=str(position["condition_id"]),
        )
        if wallet >= SHARE_DUST and held - wallet < SHARE_DUST:
            self._shortfalls.pop(position_id, None)
            self.database.note_position_check(position_id, False, now_text)
            return
        first, reads = self._shortfalls.get(position_id, (now, 0))
        self._shortfalls[position_id] = (first, reads + 1)
        if reads + 1 < WALLET_SHORTFALL_READS or (now - first).total_seconds() < WALLET_SHORTFALL_SECONDS:
            return
        name = str(position.get("match_name") or "meci")
        if pending:
            # A resting SELL without shares behind it: pull it, then align on the next pass.
            if self._bot_state() == "running":
                for item in pending:
                    self._note_cancel(item, "shares_missing_from_wallet")
                await sdk.cancel_wallet_orders([str(item["exchange_order_id"]) for item in pending])
            return
        # The shares of a finished market leave the wallet by themselves or with a redemption by hand.
        market_result = await self._market_result(sdk, position)
        if market_result == "lost":
            self.database.mark_live_position_lost(position_id, now_text)
            self._shortfalls.pop(position_id, None)
            return
        remaining = wallet if wallet >= SHARE_DUST else Decimal("0")
        if remaining == 0:
            tx_hash = await find_redeem_transaction(sdk, position) if market_result in {"won", "half"} else None
            if tx_hash:
                self.database.mark_live_redeem_reconciled(
                    position_id, "redeemed", now_text, tx_hash, outside=True,
                    per_share=HALF_PAYOUT if market_result == "half" else Decimal("1"))
                self._shortfalls.pop(position_id, None)
                return
            # Never closed without a result: it stays "de verificat" and is asked again at every sync.
            if self.database.note_position_check(position_id, True, now_text):
                LOGGER.warning("LIVE position %s has no shares in the wallet and no known result (%s)",
                               position_id, market_result)
            self._enqueue_error(position_id, "shares_missing_result_unknown")
            return
        self.database.align_live_position_shares(position_id, remaining, now_text)
        self._shortfalls.pop(position_id, None)
        self.telegram.enqueue(
            f"live-sync:v1:aligned:{position_id}:{now_text[:16]}",
            telegram_texts.position_aligned(name, held, remaining, BOT_COMMANDS, position.get("bot_name")),
        )

    def _unsettled(self, position_id: str, now: datetime) -> set[str]:
        """The sides of its booked trades that the chain has not confirmed."""
        with self.database.connection() as conn:
            return {item["side"] for item in bots.unsettled(conn, now) if str(item["position_id"]) == position_id}

    async def _market_result(self, sdk: Any, position: dict[str, Any]) -> str:
        """"won", "lost" or "half" for a resolved market, "unclear" for any other price, else "open".

        "half": a match that was not played to the end is paid 50 cents a share, for either side.
        """
        market = to_plain(await sdk.get_market(id=str(position["market_id"])))
        state = market.get("state") or market
        resolution = market.get("resolution") or market
        if (state.get("closed") is not True
                or str(resolution.get("resolution_status") or "").casefold() != "resolved"):
            return "open"
        yes = ((market.get("outcomes") or {}).get("yes") or {}).get("price")
        price = Decimal(str(yes)) if yes is not None else None
        if price is not None and price >= Decimal("0.999"):
            return "won"
        if price is not None and abs(price - HALF_PAYOUT) <= Decimal("0.0001"):
            return "half"
        return "lost" if price is not None and price <= Decimal("0.001") else "unclear"

    def _half_confirmed(self, position_id: str, market_result: str, now: datetime) -> bool:
        """Half a dollar must be read the same for a while: it could also be the last price of a market just closed."""
        if market_result != "half":
            self._half_since.pop(position_id, None)
            return False
        return (now - self._half_since.setdefault(position_id, now)).total_seconds() >= HALF_CONFIRM_SECONDS

    async def close(self) -> None:
        self._stop.set()
        self._wake_event.set()
        await self._close_sdk()

    async def _cancel_owned_open_orders(self, sdk: Any) -> None:
        """Cancel only tracked BUY orders; leave user orders and existing SELLs untouched."""
        tracked_buy_ids = {
            str(item.get("exchange_order_id") or "").strip(): item
            for item in self.database.live_orders_requiring_reconciliation()
            if str(item.get("side") or "").upper() == "BUY"
            and str(item.get("exchange_order_id") or "").strip()
        }
        if not tracked_buy_ids:
            return
        open_orders = await sdk.list_wallet_open_orders_all()
        cancel_ids = sorted({
            _order_id(item) for item in open_orders
            if _order_id(item) in tracked_buy_ids
            and str(_field(item, "side", "") or "").upper() == "BUY"
        })
        for order_id in cancel_ids:
            self._note_cancel(tracked_buy_ids[order_id], "stop")
        if cancel_ids:
            await sdk.cancel_wallet_orders(cancel_ids)

    def _wallet_position_shares(
        self, wallet_positions: list[Any], *, asset_id: str, condition_id: str,
    ) -> Decimal:
        total = Decimal("0")
        for item in wallet_positions:
            if (str(_field(item, "asset_id", "") or "") != asset_id
                    or str(_field(item, "condition_id", "") or "") != condition_id):
                continue
            try:
                size = Decimal(str(_field(item, "current_size", "0") or "0"))
            except Exception as exc:
                raise ValueError("Polymarket wallet returned an invalid position size") from exc
            if not size.is_finite() or size < 0:
                raise ValueError("Polymarket wallet returned an invalid position size")
            total += size
        return total

    async def _run_stop_cycle(self, sdk: Any, now: datetime, now_text: str) -> None:
        """STOP mode: cancel resting BUYs and reconcile. No new order of any kind is sent."""
        if not self.execution_enabled:
            self._set_bot_state(
                "stopped", "Botul este oprit (execuția reală este dezactivată).", now_text,
            )
            return
        if (
            self._last_stop_cancel_at is None
            or (now - self._last_stop_cancel_at).total_seconds() >= 5
        ):
            self._last_stop_cancel_at = now
            try:
                await self._cancel_owned_open_orders(sdk)
            except Exception as exc:
                LOGGER.exception("Could not cancel tracked LIVE BUY orders during STOP")
                self._enqueue_error("stop-cancel", type(exc).__name__)
        await self._reconcile_pending(sdk, now_text)
        if not self._pending_buys():
            self._set_bot_state(
                "stopped", "STOP finalizat. Un ordin de vânzare deja pus rămâne în Polymarket.", now_text,
            )
            self.telegram.enqueue(f"live-stop:v1:completed:{now_text[:16]}", control_messages.stopped(self.database))

    async def _reconcile_pending(self, sdk: Any, now_text: str) -> None:
        for order in self.database.live_orders_requiring_reconciliation():
            try:
                result = await reconcile_persisted_order(
                    self.database, sdk, order, reconciled_at_utc=now_text,
                )
                if result.get("status") == "unresolved":
                    self._notify_uncertain_order(order)
                elif order.get("status") == "submission_unknown" and (
                    result.get("reason") in {"found_resting_on_polymarket",
                                             "found_in_account_trades", "not_on_polymarket"}
                ):
                    found = result.get("reason") != "not_on_polymarket"
                    self.telegram.enqueue(
                        f"live-sync:v1:resolved:{order.get('id')}",
                        telegram_texts.order_resolved(
                            str(order.get("side") or "").upper(), order.get("match_name"), found=found,
                            bot=order.get("bot_name")),
                    )
            except Exception as exc:
                LOGGER.exception("LIVE order reconciliation failed for %s", order.get("id"))
                self._enqueue_error(str(order.get("id") or "reconcile"), type(exc).__name__)

    def _notify_uncertain_order(self, order: dict[str, Any]) -> None:
        request = order.get("request_json") or {}
        self.telegram.enqueue(
            f"live-error:v1:uncertain:{order.get('id')}",
            telegram_texts.order_unresolved(
                str(order.get("side") or "").upper(), order.get("match_name"), BOT_COMMANDS,
                shares=request.get("size"), price=request.get("price"), bot=order.get("bot_name"),
            ),
        )

    async def run_once(self, *, sdk: Any | None = None) -> None:
        # Serialize an entire normal worker cycle against STOP, not only the BUY boundary.
        async with self._cycle_lock:
            await self._run_once_locked(sdk=sdk)

    async def _run_once_locked(self, *, sdk: Any | None = None) -> None:
        state = self._bot_state()
        if state != "running" and state != "stopping":
            return
        sdk = sdk or await self._connect_sdk()
        now = _utc_now()
        now_text = _iso(now)
        if state == "stopping":
            await self._run_stop_cycle(sdk, now, now_text)
            return

        if not self.execution_enabled:
            # Dry run: the engine only plans entries and records decisions. It never reconciles,
            # manages positions or checks the execution gate, because nothing is sent.
            await self._maybe_buy(sdk, now, now_text)
            return

        await self._pull_buys_after_goal(sdk, now)
        await self._refresh_execution_gate(sdk, now)
        state_after_gate = self._bot_state()
        if state_after_gate == "stopping":
            stop_now = _utc_now()
            await self._run_stop_cycle(sdk, stop_now, _iso(stop_now))
            return
        if state_after_gate != "running":
            return

        await self._reconcile_pending(sdk, now_text)

        state_after_reconcile = self._bot_state()
        if state_after_reconcile == "stopping":
            stop_now = _utc_now()
            await self._run_stop_cycle(sdk, stop_now, _iso(stop_now))
            return
        if state_after_reconcile != "running":
            return

        await self._follow_trades(sdk, now, now_text)
        await self._pull_sells_without_shares(sdk, now)
        self._close_dust_positions(now_text)
        await self._sync_positions(sdk, now, now_text)
        await self._watch_resting_buys(sdk, now)
        pending = self.database.live_orders_requiring_reconciliation()
        for position in self.database.live_open_positions():
            if self._bot_state() != "running":
                break
            try:
                await self._manage_position(
                    sdk, position, pending=pending, now=now, now_utc=now_text,
                )
            except Exception as exc:
                LOGGER.exception("LIVE position management failed for %s", position.get("id"))
                self._enqueue_error(str(position.get("id") or "position"), type(exc).__name__)

        state_after_management = self._bot_state()
        if state_after_management == "stopping":
            stop_now = _utc_now()
            await self._run_stop_cycle(sdk, stop_now, _iso(stop_now))
            return
        if state_after_management != "running":
            return
        if self._trading_allowed:
            await self._maybe_buy(sdk, now, now_text)

    def _bots_in_turn(self, now: datetime) -> list[dict[str, Any]]:
        """The bots that may buy now, the one that bought longest ago first."""
        pending = {str(item.get("bot_id")) for item in self.database.live_orders_requiring_reconciliation()}
        with self.database.connection() as conn:
            everyone = bots.listing(conn)
        for bot in everyone:
            if not bot["enabled"] or (bot["bet"] and bot["bet"]["bought_at_utc"]):
                self._moving_buys.pop(bot["id"], None)
        result = []
        for bot in bots.in_turn(everyone):
            if bot["id"] in pending or bots.waits(bot, now) or not self._has_money(bot, bot["free"]):
                continue
            result.append(bot)
        return result

    def _has_money(self, bot: dict[str, Any], available: Decimal) -> bool:
        """False when its stake does not fit in its own free money; the owner is told once."""
        if available >= bots.needed(bot):
            if bot["alert"] == "funds":
                bots.note_alert(self.database, bot["id"], None)
                bot["alert"] = None
            return True
        self._tell_stake_problem(bot, "funds", available)
        return False

    def _tell_stake_problem(self, bot: dict[str, Any], code: str, available: Decimal) -> None:
        if bots.note_alert(self.database, bot["id"], code):
            fixed = Decimal(bot["stake_amount_usdc"]) if bot["stake_mode"] == "fixed" else None
            self.telegram.enqueue(
                notifications.notify_id("insufficient_funds", f"{bot['id']}:{code}:{_iso(_utc_now())}"),
                telegram_texts.bot_stake_problem(bot["name"], available, fixed, below_minimum=code == "minimum"))

    def _held_match(self, bot_id: str, matches: list[dict[str, Any]], now: datetime) -> str | None:
        """The match whose BUY of this bot was refused: tried again until its attempts are used up."""
        return next((
            source_id for source_id in (str(item.get("source_match_id") or "") for item in matches)
            if 0 < self._rejected_buys.get((bot_id, source_id), (0, now))[0] < REJECTED_BUY_ATTEMPTS
        ), None)

    async def _maybe_buy(self, sdk: Any, now: datetime, now_text: str) -> None:
        """At most one BUY per pass, for the first bot in turn that has a match, a price and the money."""
        if self._bot_state() != "running":
            return
        scan_interval = LIVE_SCAN_SECONDS if self.execution_enabled else DRY_RUN_SCAN_SECONDS
        if (
            self._last_entry_scan_at is not None
            and (now - self._last_entry_scan_at).total_seconds() < scan_interval
        ):
            return
        self._last_entry_scan_at = now
        # A win booked in this very pass counts before the next purchase.
        if not self._finish_programs(now):
            return
        turn = self._bots_in_turn(now)
        if not turn:
            await self._while_nothing_to_buy(sdk, now)
            return
        matches = [
            item for item in self.database.eligible_selected_matches()
            if within_selection_window(item, now)
        ]
        # Same order as the dashboard list: earliest kickoff first, then order of arrival.
        matches.sort(key=lambda item: str(item.get("kickoff_utc") or ""))
        if not matches:
            await self._while_nothing_to_buy(sdk, now)
            return
        # What each bot looks at: the match of its refused or moved BUY alone, otherwise every match that
        # no other bot is coming back to.
        returning = {bot["id"]: self._moving_buys.get(bot["id"]) or self._held_match(bot["id"], matches, now)
                     for bot in bots.overview(self.database) if bot["enabled"] and bot["bet"] is None}
        looks: list[tuple[dict[str, Any], str | None, str | None, set[str]]] = []
        for bot in turn:
            held = self._held_match(bot["id"], matches, now)
            if held is not None and (
                    now - self._rejected_buys[(bot["id"], held)][1]).total_seconds() < ORDER_RETRY_SECONDS:
                continue
            moving = self._moving_buys.get(bot["id"]) if held is None else None
            ids = {str(item.get("source_match_id") or "") for item in matches}
            if moving is not None and moving not in ids:
                self._moving_buys.pop(bot["id"])
                moving = None
            if moving:
                ids = {moving}
            else:  # a refused BUY is tried again on its own match, but the others are judged with it
                ids -= {match_id for bot_id, match_id in returning.items() if bot_id != bot["id"] and match_id}
            looks.append((bot, held, moving, ids))
        # Judge every match on AlohaScan data first: only those that pass cost a Polymarket read.
        candidates = []
        for match in matches:
            source_id = str(match.get("source_match_id") or "")
            lookers = [(bot, held) for bot, held, _moving, ids in looks if source_id in ids]
            if not lookers:
                continue
            reason = self._match_blocker(match, now)
            if reason is None:
                candidates.append(match)
                continue
            self.last_entry_decisions[source_id] = {"eligible": False, "reason": reason, "at_utc": now_text}
            for bot, held in lookers:
                if source_id == held:
                    self._spend_attempt(bot["id"], source_id, now)
        if not candidates:
            for bot, *_rest in looks:
                self._moving_buys.pop(bot["id"], None)
            await self._while_nothing_to_buy(sdk, now)
            return
        spare = await self._wallet_check(sdk, now)
        if spare is None or self._bot_state() != "running":
            return
        settings = self.database.get_bot_settings()
        # One authenticated read-only client resolves every match; no public endpoint exists.
        try:
            markets = await self._read_markets(sdk, candidates, settings, now)
            markets = await self._markets_with_websocket(sdk, markets, now)
        except Exception as exc:
            LOGGER.exception("LIVE market data unavailable: %s", type(exc).__name__)
            return
        if self._bot_state() != "running":
            return
        # Reading prices takes time: re-read the matches and the clock, or a price fetched
        # after the old "now" counts as not fresh and nothing is ever bought.
        current = {str(item.get("source_match_id") or ""): item
                   for item in self.database.eligible_selected_matches()}
        matches = [current[key] for key in
                   (str(item.get("source_match_id") or "") for item in candidates) if key in current]
        now = _utc_now()
        matches.sort(key=entry_rank)
        for bot, held, moving, ids in looks:
            # Rounded fees may leave the wallet a few cents short of the books (at most bots.TOLERANCE, checked
            # above): the stake gives way, not the order. Whether the bot has its money is judged by its books.
            if not self._has_money(bot, bot["free"]):
                continue
            missing = max(Decimal("0"), -spare)
            available = bot["free"] - missing
            if await self._buy_for(
                    sdk, bot, [item for item in matches if str(item.get("source_match_id") or "") in ids], markets,
                    {**bots.stake_settings(settings, bot), "stake_may_miss": missing}, available, now, held=held, moving=moving):
                return

    async def _wallet_check(self, sdk: Any, now: datetime) -> Decimal | None:
        """The cash above the money of the bots; None = nothing may be bought. Keeps ``wallet_blocker`` true."""
        self._last_wallet_check = now
        # The balance is read before the orders: an order still whole afterwards had taken nothing from it.
        balance, wallet_orders, wallet_positions = await self._read_wallet(sdk)
        if self._bot_state() != "running":
            return None
        for result in (wallet_orders, wallet_positions, balance):
            if isinstance(result, BaseException):
                LOGGER.error("LIVE entry blocked, wallet could not be verified: %s", type(result).__name__)
                return None
        if self._foreign_orders(wallet_orders):
            self.wallet_blocker = "untracked_open_orders"
            self._enqueue_error("wallet", self.wallet_blocker)
            return None
        try:
            untracked = self._has_untracked_wallet_positions(wallet_positions, now)
        except ValueError:
            LOGGER.exception("LIVE entry blocked because wallet positions could not be verified")
            return None
        if untracked:
            self.wallet_blocker = "untracked_positions_or_share_mismatch"
            self._enqueue_error("wallet", self.wallet_blocker)
            return None
        cash = collateral_usdc_from_base_units(_balance_data(balance).get("balance"))
        spare = self._cash_above_bots(cash, wallet_orders)
        if spare < -bots.TOLERANCE:
            # Money left the account outside the bots. health_monitor.py sends the message.
            self.wallet_blocker = "bots_money_short"
            return None
        self.wallet_blocker = None
        return spare

    async def _while_nothing_to_buy(self, sdk: Any, now: datetime) -> None:
        """No match to choose from: a reason that stopped the buying is still read again, or it stays on the screen."""
        if self.wallet_blocker is not None and (
                self._last_wallet_check is None
                or (now - self._last_wallet_check).total_seconds() >= WALLET_RECHECK_SECONDS):
            await self._wallet_check(sdk, now)

    async def _read_markets(
        self, sdk: Any, matches: list[dict[str, Any]], settings: dict[str, Any], now: datetime,
    ) -> dict[str, dict[str, Any]]:
        """Read every market in full, except those whose live price is above their step and were just read.

        With every live match in the list this keeps a pass short. A match that can be bought is always read again.
        """
        known, wanted = {}, []
        for match in matches:
            source_id = str(match.get("source_match_id") or "")
            market, at = self._market_reads.get(source_id, ({}, now))
            if 0 <= (now - at).total_seconds() < FULL_READ_SECONDS and self._live_price_is_above(match, market, settings, now):
                known[source_id] = market
            else:
                wanted.append(match)
        fresh = await self.market_data_factory(sdk).resolve_markets(wanted) if wanted else {}
        listed = {str(item.get("source_match_id") or "") for item in matches}
        self._market_reads = {key: value for key, value in self._market_reads.items() if key in listed}
        self._market_reads.update({key: (market, now) for key, market in fresh.items()})
        return {**known, **fresh}

    def _live_price_is_above(
        self, match: dict[str, Any], market: dict[str, Any], settings: dict[str, Any], now: datetime,
    ) -> bool:
        asset, limit = str(market.get("yes_asset_id") or ""), limit_x100(settings, match)
        if market.get("status") != "matched" or limit is None or asset not in self._market_stream_assets:
            return False
        live = self._market_stream_state.snapshot(asset, _utc_now())
        ask = _market_ask(live)
        return live.get("quote_valid") is True and ask is not None and ask > Decimal(limit) / 10000 + LIMIT_BUY_TRIGGER_OFFSET

    async def _read_wallet(self, sdk: Any) -> tuple[Any, Any, Any]:
        async def money_then_orders() -> tuple[Any, Any]:
            return await sdk.get_collateral_balance_allowance(), await sdk.list_wallet_open_orders_all()

        first, positions = await asyncio.gather(
            money_then_orders(), sdk.list_positions_all(), return_exceptions=True)
        return (first, first, positions) if isinstance(first, BaseException) else (*first, positions)

    def _cash_above_bots(self, cash: Decimal, wallet_orders: list[Any]) -> Decimal:
        """Wallet cash minus the money of all bots; negative = the account no longer covers them.

        Money that an unfinished BUY may have taken already, before we booked it, is not missing.
        """
        with self.database.connection() as conn:
            on_the_way = sum(bots.on_the_way(conn, wallet_orders).values(), Decimal("0"))
            return cash + on_the_way - bots.total_free(conn)

    async def _buy_for(
        self, sdk: Any, bot: dict[str, Any], matches: list[dict[str, Any]], markets: dict[str, Any],
        settings: dict[str, Any], available: Decimal, now: datetime, *, held: str | None, moving: str | None,
    ) -> bool:
        """Choose and buy for one bot. True ends this pass; False lets the next bot try."""
        bot_id, now_text = bot["id"], _iso(now)
        may_wait = self.execution_enabled
        too_small = 0  # matches refused only because the stake of this bot is under the market's minimum
        passed: list[tuple[dict[str, Any], dict[str, Any], Any, int]] = []  # best first
        for match in matches:
            source_id = str(match.get("source_match_id") or "")
            used = self._rejected_buys.get((bot_id, source_id), (0, now))[0]
            if used >= REJECTED_BUY_ATTEMPTS:
                continue
            scored = self.score_blocker(match)
            if scored is not None:  # a goal that came while the prices were read
                self.last_entry_decisions[source_id] = {"eligible": False, "reason": scored, "at_utc": now_text}
                if source_id == held:
                    self._spend_attempt(bot_id, source_id, now)
                continue
            market = markets.get(source_id)
            if not market or market.get("status") != "matched":
                self.last_entry_decisions[source_id] = {
                    "eligible": False,
                    "reason": str((market or {}).get("reason") or "market_not_resolved"),
                    "at_utc": now_text,
                }
                # Its market is known but could not be read just now: that is a missing price too.
                if may_wait and not passed and str((market or {}).get("reason") or "").startswith("market_data_unavailable"):
                    if self._waits_for_price(source_id, None, None, now):
                        return True
                    may_wait = False
                if source_id == held:
                    self._spend_attempt(bot_id, source_id, now)
                continue
            try:
                plan = plan_limit_entry(match, market, settings, available, now)
            except Exception as exc:
                LOGGER.warning("LIVE entry planning rejected %s: %s", source_id, type(exc).__name__)
                self.last_entry_decisions[source_id] = {
                    "eligible": False, "reason": "entry_plan_" + type(exc).__name__,
                    "at_utc": now_text,
                }
                if self.execution_enabled:
                    self._enqueue_error(source_id, "entry_plan_" + type(exc).__name__)
                continue
            self.last_entry_decisions[source_id] = {
                "eligible": bool(plan.decision.eligible),
                "reason": str(plan.decision.reason),
                "best_ask": str(plan.decision.best_ask) if plan.decision.best_ask is not None else None,
                "at_utc": now_text,
            }
            if not plan.decision.eligible:
                too_small += str(plan.decision.reason) == "stake_below_polymarket_minimum"
                if may_wait and not passed and str(plan.decision.reason) in _PRICE_MISSING:
                    if self._waits_for_price(source_id, market, plan.price, now):
                        return True
                    may_wait = False  # one wait per purchase: the next one is judged as it is
                if source_id == held:
                    # Conditions not met at retry time: that attempt is spent too.
                    self._spend_attempt(bot_id, source_id, now)
                continue
            if not self.execution_enabled:
                LOGGER.info("LIVE entry would be placed for %s (execution disabled)", source_id)
                self.last_entry_decisions[source_id]["reason"] = "execution_disabled_dry_run"
                # Dry run: record a decision for every eligible match, not only the first one.
                continue
            passed.append((match, market, plan, used))
        if too_small and not passed:
            self._tell_stake_problem(bot, "minimum", available)
        if held is not None and not any(str(item[0].get("source_match_id") or "") == held for item in passed):
            return False  # its attempt is already spent above
        if held is not None:
            passed = [item for item in passed if str(item[0].get("source_match_id") or "") == held]
        # A match that can be bought now comes before one that is only waited for; the lambda order stays within each.
        passed.sort(key=lambda item: item[2].waits)
        for match, market, plan, used in passed:
            if self._bot_state() != "running":
                return True
            source_id = str(match.get("source_match_id") or "")
            if source_id == moving:
                self._moving_buys.pop(bot_id, None)
                self._last_attempt.pop("buy:" + source_id, None)
            if not self._may_attempt("buy:" + source_id, now):
                continue
            if not await self._refresh_execution_gate(sdk, now, force=True):
                return True
            if self._bot_state() != "running":
                return True
            arguments = build_limit_arguments(
                plan.asset_id, "BUY", plan.price, plan.size, post_only=False)
            market_id = str(market.get("market_id") or "")
            condition_id = str(market.get("condition_id") or "")
            asset_id = str(market.get("yes_asset_id") or "")
            if not market_id or not condition_id or not asset_id:
                continue
            # STOP and the final BUY sign+POST sequence are mutually exclusive.
            async with self._entry_lock:
                if self._bot_state() != "running" or self.score_blocker(match) is not None:
                    return True
                try:
                    intent = self.database.prepare_live_buy_intent(
                        idempotency_key=f"live-buy:v2:{source_id}:{market_id}:{now_text}",
                        source_match_id=source_id,
                        match_name=_match_name(match),
                        market="Over 0.5 Goals YES",
                        market_id=market_id,
                        condition_id=condition_id,
                        asset_id=asset_id,
                        match_payload=match,
                        request={**arguments, "stake": stake_setting(settings), "budget": str(plan.cost),
                                 "fee": market.get("fee_info")},
                        now_utc=now_text, bot_id=bot_id,
                    )
                except (RuntimeError, sqlite3.IntegrityError) as exc:
                    # Switched off, its money taken back or the match lost while the prices were read.
                    JOURNAL.info("LIVE BUY of %s not sent for %s: %s", bot["name"], source_id, exc)
                    return True
                if not intent.get("created"):
                    continue
                result = await submit_persisted_order(
                    self.database, sdk, order_id=intent["order_id"],
                    order_arguments=arguments, side="BUY", now_utc=now_text,
                )
                if result.get("status") == "rejected":
                    self._rejected_buys[(bot_id, source_id)] = (used + 1, now)
                else:
                    self._rejected_buys.pop((bot_id, source_id), None)
                    if bot["alert"]:
                        bots.note_alert(self.database, bot_id, None)
            self._record_choice(match, matches, markets, settings, available, now, now_text, bot["name"])
            return True
        self._moving_buys.pop(bot_id, None)  # the moved match no longer passes: the next scan looks at all of them
        return False

    def _record_choice(
        self, chosen: dict[str, Any], matches: list[dict[str, Any]], markets: dict[str, Any],
        settings: dict[str, Any], available: Decimal, now: datetime, now_text: str, bot_name: str,
    ) -> None:
        """Write to the audit log why this match was bought and why each other live one was not.

        Runs after the order was sent, and a failure here never reaches the trading cycle.
        """
        try:
            chosen_id = str(chosen.get("source_match_id") or "")
            best = entry_rank(chosen)
            chosen_ask = _market_ask(markets.get(chosen_id))
            chosen_waits = chosen_ask is not None and chosen_ask * 10000 > (limit_x100(settings, chosen) or 0)
            details = []
            for match in matches:
                source_id = str(match.get("source_match_id") or "")
                market, ask, value = markets.get(source_id), _market_ask(markets.get(source_id)), match_lambda(match)
                rank = entry_rank(match)
                if source_id == chosen_id:
                    reason = "chosen"
                elif any(key[1] == source_id and value[0] >= REJECTED_BUY_ATTEMPTS
                         for key, value in self._rejected_buys.items()):
                    reason = "buy_attempts_used_up"
                elif not market or market.get("status") != "matched":
                    reason = str((market or {}).get("reason") or "market_not_resolved")
                else:
                    try:
                        reason = str(plan_limit_entry(match, market, settings, available, now).decision.reason)
                    except Exception as exc:
                        reason = "entry_plan_" + type(exc).__name__
                    if reason == "eligible":
                        reason = ("one_cent_above_its_price" if ask is not None and not chosen_waits
                                  and ask * 10000 > (limit_x100(settings, match) or 0)
                                  else "lower_lambda" if rank[0] != best[0]
                                  else "same_lambda_fewer_shots_on_target" if rank[1] != best[1]
                                  else "same_lambda_older_match" if rank[2] != best[2]
                                  else "same_lambda_not_first")
                details.append({
                    "bot": bot_name, "match": _match_name(match), "source_match_id": source_id, "reason": reason,
                    "shots_on_target": shots_on_target(match), "limit_x100": limit_x100(settings, match),
                    "lambda": str(value) if value is not None else None,
                    "ask": str(ask) if ask is not None else None, "minute": match.get("minute"),
                    "chosen_match_id": chosen_id,
                })
            # The chosen match is written last, so the newest-first activity list opens with it.
            details.sort(key=lambda item: item["reason"] == "chosen")
            self.database.record_match_choices(details, now_text)
        except Exception:
            LOGGER.exception("Could not record why the match was chosen")

    def _spend_attempt(self, bot_id: str, source_id: str, now: datetime) -> None:
        key = (bot_id, source_id)
        self._rejected_buys[key] = (self._rejected_buys.get(key, (0, now))[0] + 1, now)

    def _waits_for_price(
        self, source_id: str, market: dict[str, Any] | None, limit: Decimal | None, now: datetime,
    ) -> bool:
        """True while the best match gets its few seconds to show a fresh price again."""
        ask = _market_ask(market)  # the last price read, even when the live one is missing
        if ask is not None and limit is not None and ask > limit + LIMIT_BUY_TRIGGER_OFFSET:
            return False  # too expensive is not a missing price
        since = self._price_waits.get(source_id)
        if since is None or (now - since).total_seconds() >= PRICE_WAIT_AGAIN_SECONDS:
            self._price_waits[source_id] = since = now
            JOURNAL.info("LIVE BUY waits up to %s s for the price of match %s", PRICE_WAIT_SECONDS, source_id)
        return (now - since).total_seconds() < PRICE_WAIT_SECONDS

    def _match_blocker(self, match: dict[str, Any], now: datetime) -> str | None:
        """The match-only entry rules; None means its market is worth reading."""
        settings = self.database.get_bot_settings()
        decision = evaluate_entry_candidate(
            match, None, now, max_live_minute=int(settings["exclude_minute"]),
            min_live_minute=int(settings["min_minute"]))
        if decision.reason != "market_data_missing":
            return decision.reason
        return self.score_blocker(match) or ("lambda_missing" if match_lambda(match) is None else None)

    def _may_attempt(self, key: str, now: datetime) -> bool:
        previous = self._last_attempt.get(key)
        if previous is not None and (now - previous).total_seconds() < ORDER_RETRY_SECONDS:
            return False
        self._last_attempt[key] = now
        return True

    def _buy_cancel_reason(self, order: dict[str, Any], now: datetime) -> str | None:
        """Why a resting BUY must be pulled; None keeps it in the book (half time included)."""
        source_id = str(order.get("match_id") or "")
        match = next((item for item in self.database.selected_matches()
                      if str(item.get("source_match_id")) == source_id), None)
        if match is None:
            return "match_removed"
        if match.get("eligibility_state") != "eligible":
            return str(match.get("eligibility_reason") or "not_eligible")
        score = match.get("score") or {}
        cards = match.get("cards") or {}
        try:
            if int(score["home"]) or int(score["away"]):
                return "goal"
            if self.score_blocker(match) == "score_not_0_0":
                return "goal"
            if int(cards["home_red"]) or int(cards["away_red"]):
                return "red_card"
            settings = self.database.get_bot_settings()
            if match_minute(match) >= int(settings["exclude_minute"]):
                return "minute_limit"
            if match_minute(match) < int(settings["min_minute"]):  # the first minute was moved up meanwhile
                return "minute_too_early"
            updated = datetime.fromisoformat(str(match["updated_at_utc"]).replace("Z", "+00:00"))
            if (now - updated).total_seconds() > self._resting_max_age(match):
                return "match_data_stale"
        except (KeyError, TypeError, ValueError):
            return "match_data_invalid"
        return None

    def _resting_max_age(self, match: dict[str, Any]) -> int:
        """How old AlohaScan's reading may be for a BUY that already waits in the market."""
        if match.get("live_source") == TEMPORARY_LIVE_SOURCE and self.score_blocker(match) is None:
            return RESTING_BUY_TEMPORARY_AGE_SECONDS
        return max(RESTING_BUY_MAX_DATA_AGE_SECONDS, match_max_age(match))

    def _another_match_is_ready(self, settings: dict[str, Any], current_id: str, now: datetime) -> bool:
        """True when a match without a bet or an order is at most one cent above its own price.

        The prices are the live ones of the dashboard; the next scan reads its own before it buys.
        """
        matches = [item for item in self.database.eligible_selected_matches()
                   if str(item.get("source_match_id") or "") != current_id
                   and within_selection_window(item, now) and self._match_blocker(item, now) is None]
        quotes = {}
        for item in matches:
            source_id = str(item.get("source_match_id") or "")
            quotes[source_id] = quote_for_dashboard(source_id, now) or {}
        return next_choice(matches, quotes, settings, now) is not None

    async def _buy_settings_mismatch(
        self, sdk: Any, order: dict[str, Any], now: datetime, bot: dict[str, Any] | None,
    ) -> str | None:
        """Why a resting BUY no longer fits the settings or the market; None keeps it.

        An unfilled order that the market left behind is moved up ("price_moved_up"), still at or under the
        price of its lambda. When the market is more than one cent above that price the order stays where it is, first in
        line for when the market comes back; it goes out ("market_above_step") only if another match can be bought now.
        """
        settings = self.database.get_bot_settings()
        if bot is not None:
            settings = bots.stake_settings(settings, bot)
        request = order.get("request_json") or {}
        price = Decimal(str(request.get("price") or "0"))
        match = next((item for item in self.database.selected_matches()
                      if str(item.get("source_match_id")) == str(order.get("match_id") or "")), {})
        # Never leave a bid above the owner's price, not even the unfilled rest of a partial fill.
        limit = limit_x100(settings, match)
        if limit is None or price * 10000 > limit:
            return "price_above_slider"
        if str(order.get("status")) == "partially_filled":
            return None  # there is one BUY per match: its rest stays in the market
        stake = request.get("stake")
        if stake is not None and stake != stake_setting(settings):
            return "stake_changed"
        try:
            book = parse_order_book(await sdk.get_order_book(asset_id=str(request.get("asset_id") or "")), now)
            if book["depth_valid"] is not True:
                return None
            tick, ask = Decimal(book["tick_size"]), Decimal(book["best_ask"])
            wanted = best_entry_price(limit_buy_price(settings, match, tick), ask, tick)
        except Exception:
            LOGGER.exception("Could not compare the resting BUY with the market")
            return None
        if wanted is None:
            return "market_above_step" if self._another_match_is_ready(settings, str(order.get("match_id") or ""), now) else None
        return "price_moved_up" if ask > price and wanted > price else None

    def _note_cancel(self, order: dict[str, Any], reason: str) -> None:
        """Write why an order is cancelled to the journal and the audit log, once per reason."""
        order_id = str(order.get("exchange_order_id") or "")
        if self._cancel_reasons.get(order_id) == reason:
            return
        self._cancel_reasons[order_id] = reason
        side, name = str(order.get("side") or "").upper(), str(order.get("match_name") or "?")
        price = (order.get("request_json") or {}).get("price")
        JOURNAL.info("LIVE %s cancelled for %s at %s, reason: %s", side, name, price, reason)
        try:
            self.database.record_order_cancel({
                "order_id": str(order.get("id") or ""), "match": name, "side": side,
                "price": price, "reason": reason}, _iso(_utc_now()))
        except Exception:  # a failed note never stops the cancel
            LOGGER.exception("Could not record why the order was cancelled")

    async def _pull_buys_after_goal(self, sdk: Any, now: datetime) -> None:
        """First thing in a pass: after a goal every second in the market counts."""
        for order in self._pending_buys():
            if order.get("exchange_order_id"):
                reason = self._buy_cancel_reason(order, now)
                if reason in URGENT_CANCEL_REASONS:
                    await self._pull_buy(sdk, order, reason, now)

    async def _pull_buy(self, sdk: Any, order: dict[str, Any], reason: str, now: datetime) -> None:
        order_id = str(order["exchange_order_id"])
        if not self._may_attempt("cancel:" + order_id, now):
            return
        self._note_cancel(order, reason)
        try:
            await sdk.cancel_wallet_orders([order_id])
        except Exception as exc:
            LOGGER.exception("Could not cancel the resting BUY")
            self._last_attempt.pop("cancel:" + order_id, None)
            self._enqueue_error(str(order.get("id")), "cancel_" + type(exc).__name__)

    async def _watch_resting_buys(self, sdk: Any, now: datetime) -> None:
        orders = self._pending_buys()
        everyone = {bot["id"]: bot for bot in bots.overview(self.database)} if orders else {}
        with self.database.connection() as conn:
            promised = bots.reserved(conn) if orders else {}
        for order in orders:
            order_id = str(order.get("exchange_order_id") or "")
            if not order_id:
                continue
            bot_id, bot = str(order.get("bot_id") or ""), everyone.get(str(order.get("bot_id") or ""))
            reason = ("bot_off" if bot is not None and (not bot["enabled"] or bots.waits(bot, now))
                      # Its last sale was cancelled by Polymarket: the order would be paid with the money of others.
                      else "money_gone" if bot is not None and promised.get(bot_id, 0) > bot["free"] + bots.TOLERANCE
                      else self._buy_cancel_reason(order, now)
                      or await self._buy_settings_mismatch(sdk, order, now, bot))
            # The new order is only sent once the reconciliation has proved that this one is gone
            # with nothing filled: until then the position stays pending and nothing is bought.
            # A market that comes back down meanwhile does not undo a move already asked for.
            moving = (reason or self._cancel_reasons.get(order_id)) == "price_moved_up"
            if moving:
                self._moving_buys[bot_id] = str(order.get("match_id") or "")
            else:
                self._moving_buys.pop(bot_id, None)
            if reason is not None:
                await self._pull_buy(sdk, order, reason, now)

    async def _manage_position(
        self, sdk: Any, position: dict[str, Any], *,
        pending: list[dict[str, Any]], now: datetime, now_utc: str,
    ) -> None:
        """Rest a SELL at the slider price; redeem or write off once the market is resolved."""
        position_id = str(position["id"])
        if str(position.get("redeem_status") or "not_started") != "not_started":
            return
        shares = Decimal(str(position.get("filled_shares") or "0"))
        if shares <= 0:
            return
        orders = [item for item in pending if str(item.get("position_id")) == position_id]
        sells = [item for item in orders if str(item.get("side") or "").upper() == "SELL"]
        market_result = await self._market_result(sdk, position)
        half_confirmed = self._half_confirmed(position_id, market_result, now)
        if market_result != "open":
            if orders:
                return  # wait until the exchange has closed our orders
            if market_result == "half" and not half_confirmed:
                return
            if market_result in {"won", "half"}:
                if self._unsettled(position_id, now):
                    return  # which shares are paid is known only when its last trade is confirmed or cancelled
                if getattr(sdk, "can_redeem", True) is False:
                    # Leave the position untouched so it is redeemed once the key exists.
                    self._enqueue_error(position_id, "relayer_key_missing_redeem_waiting")
                    return
                condition = self.database.mark_live_redeem_started(position_id, now_utc)["condition_id"]
                try:
                    result = await sdk.redeem_positions(condition_id=condition)
                    tx_hash = str(_field(result, "transaction_hash", "") or "")
                    if not tx_hash:
                        raise RuntimeError("redemption returned no transaction hash")
                except Exception as exc:
                    LOGGER.exception("LIVE redemption has no confirmed answer")
                    # The retry clock starts now, after signing, not at the start of the cycle.
                    self.database.mark_live_redeem_unknown(
                        position_id, _iso(_utc_now()), type(exc).__name__)
                    self._enqueue_error(position_id, "redeem_outcome_unknown")
                    return
                self.database.mark_live_redeem_completed(
                    position_id, tx_hash, now_utc, per_share=HALF_PAYOUT if market_result == "half" else Decimal("1"))
            elif market_result == "lost":
                self.database.mark_live_position_lost(position_id, now_utc)
            else:
                self._enqueue_error(position_id, "market_resolved_without_clear_winner")
            return
        if not self._trading_allowed:
            return
        book = parse_order_book_meta(await sdk.get_order_book(asset_id=str(position["asset_id"])))
        if book is None:
            return
        tick, minimum = book
        wanted = resolve_sell_minimum_price(
            Decimal(int(self.database.get_bot_settings()["min_sell_price_cents_x100"])) / Decimal("10000"),
            tick,
        )
        if wanted is None:
            return  # the market price grid cannot express the slider price yet
        if any(str(item.get("side") or "").upper() == "BUY" for item in orders):
            return  # the BUY can still add shares; sell once it is finished or pulled
        if sells:
            resting = Decimal(str((sells[0].get("request_json") or {}).get("price") or "0"))
            order_id = str(sells[0].get("exchange_order_id") or "")
            if order_id and resting != wanted and self._may_attempt("cancel:" + order_id, now):
                self._note_cancel(sells[0], "sell_price_changed")
                await sdk.cancel_wallet_orders([order_id])
            return
        size = shares.quantize(Decimal("0.01"), rounding=ROUND_DOWN)
        refused = self._refused_sells.get(position_id)
        if refused is not None:
            waits = SELL_REFUSAL_WAITS_SECONDS
            if (now - refused[1]).total_seconds() < waits[min(refused[0], len(waits)) - 1]:
                return
            if refused[0] > 1 and "balance" in refused[2].casefold():
                # Offer only what the wallet really holds; not on the quick retry, while shares are still arriving.
                held = self._wallet_position_shares(
                    await sdk.list_positions_all(), asset_id=str(position["asset_id"]),
                    condition_id=str(position["condition_id"]),
                ).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
                if Decimal("0") < held < size:
                    size = held
        if size < minimum or not self._may_attempt("sell:" + position_id, now):
            return  # too small for a limit order: held until the market resolves
        arguments = build_limit_arguments(str(position["asset_id"]), "SELL", wanted, size)
        intent = self.database.prepare_live_sell_intent(
            idempotency_key=f"live-sell:v2:{position_id}:{now_utc}",
            position_id=position_id, now_utc=now_utc,
            request={**arguments, "fee": position["fee_rule"]} if position.get("fee_rule") else arguments,
        )
        if intent.get("created"):
            result = await submit_persisted_order(
                self.database, sdk, order_id=intent["order_id"],
                order_arguments=arguments, side="SELL", now_utc=now_utc,
            )
            if result.get("status") == "rejected":
                count = refused[0] + 1 if refused else 1
                self._refused_sells[position_id] = (count, now, str(result.get("reason") or ""))
                # Surely not in the market: from here on the waits above decide, not the pause after an attempt.
                self._last_attempt.pop("sell:" + position_id, None)
            else:
                self._refused_sells.pop(position_id, None)

    def _connection_fault_is_brief(self, key: str, now: datetime) -> bool:
        """True until the same step has kept failing for CONNECTION_ALERT_SECONDS."""
        first, last = self._connection_faults.get(key, (now, now))
        if (now - last).total_seconds() > CONNECTION_FAULT_GAP_SECONDS:
            first = now  # it worked in between: a new fault
        self._connection_faults[key] = (first, now)
        return (now - first).total_seconds() < CONNECTION_ALERT_SECONDS

    def _enqueue_error(self, identity: str, reason: str) -> None:
        now = _utc_now()
        # A dropped connection is only worth a message when repeating did not help.
        if reason.endswith("TransportError") and self._connection_fault_is_brief(f"{identity}:{reason}", now):
            return
        stamp = _iso(now)
        # One alert per hour and cause: a fault that returns tomorrow is reported again.
        event_id = f"live-error:v1:{identity}:{reason}:{stamp[:13]}"
        try:
            name, bot = self.database.match_name_for(identity), self.database.bot_name_for(identity)
        except Exception:
            LOGGER.exception("Could not read the match name for an alert")
            name = bot = None
        self.telegram.enqueue(event_id, telegram_texts.engine_error(
            notifications.option_for(event_id), reason, name, BOT_COMMANDS, bot))

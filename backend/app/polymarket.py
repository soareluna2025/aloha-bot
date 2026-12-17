from __future__ import annotations

import asyncio
from concurrent.futures import Future
import json
import logging
import re
import sqlite3
import threading
import unicodedata
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import httpx
import websockets

from .match_eligibility import within_selection_window

LOGGER = logging.getLogger(__name__)
GAMMA_BASE = "https://gamma-api.polymarket.com"
CLOB_BASE = "https://clob.polymarket.com"
DATA_BASE = "https://data-api.polymarket.com"
MARKET_WS = "wss://ws-subscriptions-clob.polymarket.com/ws/market"
DISCOVERY_RETRY_SECONDS = 60
POLL_SECONDS = 10
WS_HEARTBEAT_INTERVAL_SECONDS = 10
WS_HEARTBEAT_TIMEOUT_SECONDS = 10
WS_RECONNECT_DELAY_SECONDS = 2
CONNECTIVITY_STALE_SECONDS = 30
QUOTE_STALE_SECONDS = 30
ALLOWED_MARKET_SCOPE = "over_0_5_goals_yes"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _json_array(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, list) else []
        except (TypeError, ValueError):
            return []
    return []


def _normalise(value: Any) -> str:
    raw = unicodedata.normalize("NFKD", str(value or ""))
    raw = "".join(ch for ch in raw if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", " ", raw.casefold()).strip()


def _contains_team(text: str, team: str) -> bool:
    haystack, needle = _normalise(text), _normalise(team)
    return bool(needle and re.search(r"(?<![a-z0-9])" + re.escape(needle) + r"(?![a-z0-9])", haystack))


def _event_matches_kickoff(match: dict[str, Any], event: dict[str, Any]) -> bool:
    expected = match.get("kickoff_utc")
    observed = event.get("gameStartTime") or event.get("game_start_time") or event.get("startTime")
    if not expected or not observed:
        return True
    try:
        expected_dt = datetime.fromisoformat(str(expected).replace("Z", "+00:00"))
        observed_dt = datetime.fromisoformat(str(observed).replace("Z", "+00:00"))
        if expected_dt.tzinfo is None:
            expected_dt = expected_dt.replace(tzinfo=timezone.utc)
        if observed_dt.tzinfo is None:
            observed_dt = observed_dt.replace(tzinfo=timezone.utc)
        return abs((expected_dt - observed_dt).total_seconds()) <= 36 * 60 * 60
    except (TypeError, ValueError):
        return True


def _is_over_half_goals(question: str) -> bool:
    raw = str(question or "").strip()
    lowered = raw.casefold()
    # Reject period-specific markets before checking the goal line.
    if re.search(r"\b(?:1st|2nd|first|second)\s+half\b|\b[12]h\b", lowered):
        return False
    value = _normalise(raw)
    # Gamma soccer O/U markets commonly use "Team A vs Team B: O/U 0.5".
    # This is the same full-match line format used by AlohaScan.
    if re.search(r"\bo\s*/\s*u\s+0[.,]5(?:\s+goals?)?\s*$", lowered):
        return True
    # Also accept explicit Over 0.5 Goals wording and harmless decimal variants.
    return bool(
        re.search(r"\bover\s+0[.,]5\s+(?:total\s+)?goals?\b", lowered)
        or re.search(r"\btotal\s+goals?\s+over\s+0[.,]5\b", lowered)
        or re.search(r"\bover\s+0\s+5\s+(?:total\s+)?goals?\b", value)
        or re.search(r"\btotal\s+goals?\s+over\s+0\s+5\b", value)
    )


def _yes_outcome_index(outcomes: list[Any]) -> int | None:
    labels = [str(outcome or "").strip().casefold() for outcome in outcomes]
    # On Polymarket O/U markets, "Over" is the affirmative YES side.
    for accepted in ("yes", "over"):
        if accepted in labels:
            return labels.index(accepted)
    return next((i for i, label in enumerate(labels) if re.fullmatch(r"over(?:\s+0[.,]5)?", label)), None)


def _decimal(value: Any) -> Decimal | None:
    try:
        result = Decimal(str(value))
        return result if result.is_finite() else None
    except (InvalidOperation, TypeError, ValueError):
        return None


def normalise_book(raw: dict[str, Any]) -> dict[str, Any]:
    bids = []
    asks = []
    for side, target in ((raw.get("bids") or [], bids), (raw.get("asks") or [], asks)):
        for level in side:
            price, size = _decimal(level.get("price")), _decimal(level.get("size"))
            if price is not None and size is not None and size > 0 and Decimal("0") <= price <= Decimal("1"):
                target.append({"price": str(price), "size": str(size)})
    bids.sort(key=lambda item: Decimal(item["price"]), reverse=True)
    asks.sort(key=lambda item: Decimal(item["price"]))
    best_bid = bids[0]["price"] if bids else None
    best_ask = asks[0]["price"] if asks else None
    spread = None
    midpoint = None
    if best_bid is not None and best_ask is not None:
        spread = str(Decimal(best_ask) - Decimal(best_bid))
        midpoint = str((Decimal(best_ask) + Decimal(best_bid)) / 2)
    return {
        "bids": bids,
        "asks": asks,
        "best_bid": best_bid,
        "best_ask": best_ask,
        "spread": spread,
        "midpoint": midpoint,
        "bid_depth_shares": str(sum((Decimal(x["size"]) for x in bids), Decimal(0))),
        "ask_depth_shares": str(sum((Decimal(x["size"]) for x in asks), Decimal(0))),
        "bid_depth_usdc": str(sum((Decimal(x["price"]) * Decimal(x["size"]) for x in bids), Decimal(0))),
        "ask_depth_usdc": str(sum((Decimal(x["price"]) * Decimal(x["size"]) for x in asks), Decimal(0))),
        "last_trade_price": raw.get("last_trade_price", raw.get("lastTradePrice")),
        "last_trade_side": raw.get("last_trade_side", raw.get("lastTradeSide")),
        "book_hash": raw.get("hash"),
        "book_timestamp": raw.get("timestamp"),
        "minimum_order_size": raw.get("min_order_size", raw.get("minOrderSize")),
        "tick_size": raw.get("tick_size", raw.get("tickSize")),
        "neg_risk": raw.get("neg_risk", raw.get("negRisk")),
        "received_at_utc": utc_now(),
        "depth_valid": True,
    }


def estimate_buy(book: dict[str, Any] | None, budget_usdc: Decimal) -> dict[str, Any]:
    if budget_usdc <= 0:
        raise ValueError("budget_usdc must be greater than zero")
    asks = (book or {}).get("asks") or []
    remaining = budget_usdc
    shares = Decimal(0)
    cost = Decimal(0)
    levels_used = []
    for level in asks:
        price, available = _decimal(level.get("price")), _decimal(level.get("size"))
        if price is None or available is None or price <= 0 or available <= 0:
            continue
        take = min(available, remaining / price)
        if take <= 0:
            continue
        level_cost = take * price
        shares += take
        cost += level_cost
        remaining -= level_cost
        levels_used.append({"price": str(price), "shares": str(take), "cost_usdc": str(level_cost)})
        if remaining <= Decimal("0.00000001"):
            remaining = Decimal(0)
            break
    spent = budget_usdc - remaining
    return {
        "requested_budget_usdc": str(budget_usdc),
        "estimated_spend_usdc": str(spent),
        "estimated_shares": str(shares),
        "estimated_average_price": str(cost / shares) if shares else None,
        "unfilled_budget_usdc": str(remaining),
        "fully_fillable_from_visible_asks": remaining == 0,
        "fees_included": False,
        "levels_used": levels_used,
        "mode": "read_only_estimate_not_an_order",
        "note": "Estimate uses the visible YES asks only; excludes fees, private account balance and any later book changes.",
    }


# Result given to waiters when the caller that owned a refresh was cancelled.
_ABANDONED = object()


class PolymarketStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path, timeout=10) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS polymarket_market_state (
                    source_match_id TEXT PRIMARY KEY,
                    state_json TEXT NOT NULL,
                    updated_at_utc TEXT NOT NULL
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_poly_state_updated ON polymarket_market_state(updated_at_utc)")

    def get(self, source_match_id: str) -> dict[str, Any] | None:
        with sqlite3.connect(self.path, timeout=10) as conn:
            row = conn.execute(
                "SELECT state_json FROM polymarket_market_state WHERE source_match_id=?",
                (str(source_match_id),),
            ).fetchone()
        return json.loads(row[0]) if row else None

    def all(self) -> dict[str, dict[str, Any]]:
        with sqlite3.connect(self.path, timeout=10) as conn:
            rows = conn.execute("SELECT source_match_id,state_json FROM polymarket_market_state").fetchall()
        return {str(row[0]): json.loads(row[1]) for row in rows}

    def save(self, source_match_id: str, state: dict[str, Any]) -> None:
        now = utc_now()
        with sqlite3.connect(self.path, timeout=10) as conn:
            conn.execute(
                """INSERT INTO polymarket_market_state(source_match_id,state_json,updated_at_utc)
                   VALUES(?,?,?) ON CONFLICT(source_match_id) DO UPDATE SET
                   state_json=excluded.state_json, updated_at_utc=excluded.updated_at_utc""",
                (str(source_match_id), json.dumps(state, ensure_ascii=False, separators=(",", ":")), now),
            )

    def asset_ids(self) -> set[str]:
        ids = set()
        for state in self.all().values():
            if state.get("status") == "matched" and state.get("yes_asset_id"):
                ids.add(str(state["yes_asset_id"]))
        return ids


class PolymarketService:
    def __init__(self, db_path: Path, database: Any) -> None:
        self.store = PolymarketStore(db_path)
        self.database = database
        self.client = httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=5.0), headers={
            "User-Agent": "Aloha-Bot/1.0 read-only market-data",
            "Accept": "application/json",
        })
        self._stop = asyncio.Event()
        self._ws_task: asyncio.Task | None = None
        self._last_error: str | None = None
        self._update_callback = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._update_callback_pending = False
        self._books: dict[str, dict[str, Any]] = {}
        self._ws_connected = False
        self._ws_last_pong_at: str | None = None
        self._wake = asyncio.Event()
        self._book_versions: dict[str, int] = {}
        # match_id -> (fixture fingerprint, result of the refresh now running).
        # Deliberately kept across initialize(). concurrent.futures.Future works
        # across event loops and waiting on it never occupies an executor thread.
        self._inflight: dict[str, tuple[str, Future]] = {}
        self._inflight_guard = threading.Lock()

    def set_update_callback(self, callback: Any) -> None:
        self._update_callback = callback

    def _emit_update(self) -> None:
        if self._update_callback is None:
            return
        loop = self._loop
        if loop is None or loop.is_closed():
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                return
            self._loop = loop
        if self._update_callback_pending:
            return
        try:
            current_loop = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None
        if current_loop is loop:
            loop.create_task(self._update_callback())
            return
        self._update_callback_pending = True

        def dispatch() -> None:
            self._update_callback_pending = False
            callback = self._update_callback
            if callback is not None and not loop.is_closed():
                loop.create_task(callback())

        try:
            loop.call_soon_threadsafe(dispatch)
        except RuntimeError:
            self._update_callback_pending = False

    def initialize(self) -> None:
        self.store.initialize()
        if self.client.is_closed:
            self.client = httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=5.0), headers={
                "User-Agent": "Aloha-Bot/1.0 read-only market-data",
                "Accept": "application/json",
            })
        try:
            self._loop = asyncio.get_running_loop()
        except RuntimeError:
            self._loop = None
        self._update_callback_pending = False
        self._stop = asyncio.Event()
        self._wake = asyncio.Event()
        self._ws_task = None

    def notify_selection_changed(self) -> None:
        self._wake.set()

    async def close(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._ws_task:
            self._ws_task.cancel()
            try:
                await self._ws_task
            except asyncio.CancelledError:
                pass
        await self.client.aclose()

    def _set_connectivity(self, status: str, detail: str | None = None) -> None:
        if self.database is None:
            return
        try:
            checked_at = utc_now()
            with self.database.connection() as conn:
                previous = conn.execute(
                    "SELECT status FROM service_checks WHERE service='polymarket'"
                ).fetchone()
                conn.execute(
                    """INSERT INTO service_checks(service,status,checked_at_utc,detail)
                       VALUES('polymarket',?,?,?) ON CONFLICT(service) DO UPDATE SET
                       status=excluded.status, checked_at_utc=excluded.checked_at_utc,
                       detail=excluded.detail""",
                    (status, checked_at, (detail or "")[:240]),
                )
            changed = previous is None or previous["status"] != status
            if previous and previous["status"] != status:
                self.database.enqueue_telegram_notification(
                    f"service:polymarket:{previous['status']}:{status}:{checked_at}",
                    f"ALOHA-BOT — conexiunea Polymarket s-a schimbat: {previous['status']} → {status}. {detail or ''}".strip(),
                    checked_at,
                )
            if changed:
                self._emit_update()
        except Exception:
            LOGGER.exception("Could not update Polymarket connectivity state")

    def _mark_connectivity_stale(self, now: datetime | None = None) -> bool:
        if self.database is None:
            return False
        current = now or datetime.now(timezone.utc)
        try:
            with self.database.connection() as conn:
                row = conn.execute(
                    "SELECT status,checked_at_utc FROM service_checks WHERE service='polymarket'"
                ).fetchone()
                if not row or row["status"] != "connected" or not row["checked_at_utc"]:
                    return False
                checked_at = row["checked_at_utc"]
                try:
                    last = datetime.fromisoformat(str(checked_at).replace("Z", "+00:00"))
                    if last.tzinfo is None:
                        last = last.replace(tzinfo=timezone.utc)
                    expired = (current - last).total_seconds() >= CONNECTIVITY_STALE_SECONDS
                except (TypeError, ValueError):
                    expired = True
                if not expired:
                    return False
                cursor = conn.execute(
                    """UPDATE service_checks SET status='degraded',
                       detail='No successful Polymarket network confirmation within stale timeout.'
                       WHERE service='polymarket' AND status='connected' AND checked_at_utc=?""",
                    (checked_at,),
                )
                changed = cursor.rowcount == 1
                if changed:
                    self._emit_update()
                return changed
        except Exception:
            LOGGER.exception("Could not evaluate Polymarket connectivity freshness")
            return False

    async def _get_json(self, url: str, params: dict[str, Any] | None = None) -> Any:
        retryable_statuses = {429, 500, 502, 503, 504}
        for attempt in range(3):
            try:
                response = await self.client.get(url, params=params)
                response.raise_for_status()
                return response.json()
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code not in retryable_statuses or attempt == 2:
                    raise
                retry_after = exc.response.headers.get("Retry-After")
                try:
                    delay = min(5.0, max(0.0, float(retry_after))) if retry_after is not None else 0.5 * (2 ** attempt)
                except (TypeError, ValueError):
                    delay = 0.5 * (2 ** attempt)
                LOGGER.warning(
                    "Polymarket HTTP %s from %s; retry %s/2 in %.2fs",
                    exc.response.status_code, url, attempt + 1, delay,
                )
                await asyncio.sleep(delay)
            except httpx.TransportError:
                if attempt == 2:
                    raise
                delay = 0.5 * (2 ** attempt)
                LOGGER.warning("Polymarket transport error from %s; retry %s/2 in %.2fs", url, attempt + 1, delay)
                await asyncio.sleep(delay)
        raise RuntimeError("Polymarket request exhausted its retry budget.")

    async def discover(self, match: dict[str, Any]) -> dict[str, Any]:
        # Discovery follows AlohaScan's Soccer series/tag -> fixture matcher ->
        # secondary "-more-markets" event flow. No public-search fallback.
        from .polymarket_discovery import discover_soccer_market

        return await discover_soccer_market(self, match)

    async def fetch_book(self, state: dict[str, Any]) -> dict[str, Any]:
        if state.get("status") != "matched" or state.get("market_scope") != ALLOWED_MARKET_SCOPE or not _is_over_half_goals(state.get("question")):
            raise ValueError("Market access denied: only Over 0.5 Goals YES is authorized.")
        asset_id = state.get("yes_asset_id")
        if not asset_id:
            raise ValueError("Authorized Over 0.5 YES market has no YES asset ID.")
        raw = await self._get_json(f"{CLOB_BASE}/book", {"token_id": asset_id})
        return normalise_book(raw)

    async def fetch_resolution(self, state: dict[str, Any]) -> dict[str, Any]:
        """Resolve only a closed binary market with an exact 1/0 outcome-price pair."""
        market_id = str(state.get("market_id") or "")
        if not market_id:
            return {"resolved": False, "reason": "gamma_market_id_missing"}
        market = await self._get_json(f"{GAMMA_BASE}/markets/{market_id}")
        if not isinstance(market, dict):
            return {"resolved": False, "reason": "gamma_market_details_invalid"}
        if market.get("closed") is not True or market.get("acceptingOrders") is not False:
            return {"resolved": False, "reason": "market_not_closed"}
        labels = _json_array(market.get("outcomes"))
        prices = _json_array(market.get("outcomePrices"))
        yes_index = _yes_outcome_index(labels)
        if len(labels) != 2 or len(prices) != 2 or yes_index is None:
            return {"resolved": False, "reason": "binary_outcome_mapping_invalid"}
        no_index = 1 - yes_index
        yes_price, no_price = _decimal(prices[yes_index]), _decimal(prices[no_index])
        if yes_price == Decimal("1") and no_price == Decimal("0"):
            return {"resolved": True, "outcome": "yes", "source": "gamma_closed_market"}
        if yes_price == Decimal("0") and no_price == Decimal("1"):
            return {"resolved": True, "outcome": "no", "source": "gamma_closed_market"}
        return {"resolved": False, "reason": "market_not_final_binary_yes_no"}

    async def fetch_fee_info(self, state: dict[str, Any]) -> dict[str, Any]:
        """Read the market's authoritative Gamma fee schedule; fail closed if incomplete."""
        if state.get("status") != "matched" or state.get("market_scope") != ALLOWED_MARKET_SCOPE:
            raise ValueError("Fee metadata is restricted to matched Over 0.5 Goals YES markets.")
        protocol = str(state.get("protocol_version") or "").casefold()
        if protocol not in {"v1", "v2"}:
            return {"supported": False, "reason": "market_protocol_missing_or_unsupported"}
        market_id = str(state.get("market_id") or "")
        if not market_id:
            return {"supported": False, "reason": "gamma_market_id_missing"}
        market = await self._get_json(f"{GAMMA_BASE}/markets/{market_id}")
        if not isinstance(market, dict):
            return {"supported": False, "reason": "gamma_market_details_invalid"}
        fees_enabled = market.get("feesEnabled")
        if fees_enabled is False:
            return {"supported": True, "model": "gamma_no_fee", "rate": "0",
                    "exponent": "1", "source": "gamma_market_details"}
        if fees_enabled is not True:
            return {"supported": False, "reason": "gamma_fees_enabled_flag_missing"}
        schedule = market.get("feeSchedule")
        if schedule is None and isinstance(market.get("trading"), dict):
            schedule = market["trading"].get("feeSchedule")
        if isinstance(schedule, str):
            try:
                schedule = json.loads(schedule)
            except (TypeError, ValueError):
                schedule = None
        if not isinstance(schedule, dict):
            return {"supported": False, "reason": "gamma_fee_schedule_missing"}
        rate, exponent = _decimal(schedule.get("rate")), _decimal(schedule.get("exponent"))
        taker_only = schedule.get("takerOnly")
        if rate is None or exponent is None or rate < 0 or exponent < 0 or not isinstance(taker_only, bool):
            return {"supported": False, "reason": "gamma_fee_schedule_invalid"}
        return {
            "supported": True,
            "model": "gamma_market_fee_schedule",
            "rate": str(rate),
            "exponent": str(exponent),
            "taker_only": taker_only,
            "rebate_rate": str(_decimal(schedule.get("rebateRate")) or Decimal("0")),
            "source": "gamma_market_details",
        }

    async def fetch_history(self, state: dict[str, Any], interval: str = "1d") -> dict[str, Any]:
        if state.get("status") != "matched" or state.get("market_scope") != ALLOWED_MARKET_SCOPE or not _is_over_half_goals(state.get("question")):
            raise ValueError("Market access denied: only Over 0.5 Goals YES is authorized.")
        if interval not in ("1h", "6h", "1d", "1w", "1m", "max", "all"):
            raise ValueError("interval must be one of: 1h, 6h, 1d, 1w, 1m, max, all.")
        asset_id = state.get("yes_asset_id")
        if not asset_id:
            raise ValueError("Matched market has no YES outcome asset ID.")
        # Current Polymarket price history is served by Data API v2. The
        # token_id parameter is the CLOB outcome asset ID; V1 and V2 identifiers
        # are passed through unchanged. bucket_seconds is measured in seconds.
        params = {"token_id": asset_id, "interval": interval}
        if interval not in ("max", "all"):
            params["bucket_seconds"] = 3600
        return await self._get_json(f"{DATA_BASE}/v2/prices-history", params)

    def _mark_not_selected(self, source_id: str) -> bool:
        # A finished fixture is terminal; removing it from Aloha's active
        # selection queue must never downgrade its persisted lifecycle state.
        existing = self.store.get(source_id) or {}
        if existing.get("status") == "finished":
            return False
        if self.database is not None:
            try:
                if hasattr(self.database, "active_position_match_ids"):
                    if source_id in {str(value) for value in self.database.active_position_match_ids()}:
                        return False
                if hasattr(self.database, "paper_open_matches"):
                    if any(str(item.get("source_match_id")) == source_id
                           for item in self.database.paper_open_matches()):
                        return False
            except Exception:
                LOGGER.exception("Could not verify open-position protection; preserving market state")
                return False
        self.store.save(source_id, {
            "source_match_id": source_id,
            "status": "not_selected",
            "reason": "Fixture is no longer in the Aloha selection queue.",
            "updated_at_utc": utc_now(),
        })
        return True

    def _discovery_retry_due(self, state: dict[str, Any]) -> bool:
        raw = state.get("last_discovery_at_utc")
        if not raw:
            return True
        try:
            last = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            if last.tzinfo is None:
                last = last.replace(tzinfo=timezone.utc)
            return (datetime.now(timezone.utc) - last).total_seconds() >= DISCOVERY_RETRY_SECONDS
        except (TypeError, ValueError):
            return True

    def _set_book_snapshot(self, state: dict[str, Any], book: dict[str, Any], source: str) -> None:
        best = _decimal(book.get("best_ask"))
        asset_id = str(state.get("yes_asset_id") or "")
        state["book"] = book
        state["initial_book_loaded"] = True
        state["over_05_yes_best_ask_cents_exact"] = str(best * 100) if best is not None else None
        state["over_05_yes_best_ask_cents"] = (
            int((best * 100).quantize(Decimal("1"))) if best is not None else None
        )
        state["quote_valid"] = best is not None and self._ws_connected
        state["quote_connection"] = source if state["quote_valid"] else ("disconnected" if best is not None else "empty")
        state["quote_confirmed_at_utc"] = utc_now()
        state["last_market_update_at_utc"] = utc_now()
        if asset_id:
            self._books[asset_id] = book

    async def refresh_match(self, match: dict[str, Any]) -> dict[str, Any]:
        """Run at most one refresh per match; concurrent callers share its result."""
        match_id = str(match.get("source_match_id") or "")
        if not match_id:
            return {"status": "unmatched", "reason": "Missing Aloha source_match_id."}
        fingerprint = repr((
            (match.get("home_team") or match.get("home") or {}).get("name"),
            (match.get("away_team") or match.get("away") or {}).get("name"),
            match.get("kickoff_utc"),
            (match.get("source") or {}).get("fixture_id"),
        ))
        while True:
            with self._inflight_guard:
                running = self._inflight.get(match_id)
                if running is None:
                    future: Future = Future()
                    self._inflight[match_id] = (fingerprint, future)
                    break
            running_fingerprint, running_future = running
            # shield: cancelling one waiter must not cancel the shared result.
            result = await asyncio.shield(asyncio.wrap_future(running_future))
            if result is not _ABANDONED and running_fingerprint == fingerprint:
                return dict(result)
            # Owner was cancelled, or it refreshed older fixture data: run again.
        try:
            result = await self._refresh_match_locked(match)
        except asyncio.CancelledError:
            self._finish_refresh(match_id)
            future.set_result(_ABANDONED)
            raise
        except BaseException as exc:
            self._finish_refresh(match_id)
            future.set_exception(exc)
            raise
        self._finish_refresh(match_id)
        future.set_result(result)
        return result

    def _finish_refresh(self, match_id: str) -> None:
        with self._inflight_guard:
            self._inflight.pop(match_id, None)

    def _mark_not_selected_if_still_absent(self, source_id: str) -> bool:
        """Never let a poll cycle with an old selection snapshot erase a newer match."""
        with self._inflight_guard:
            if source_id in self._inflight:
                return False
            for item in self.database.selected_matches():
                if (str(item.get("source_match_id")) == source_id
                        and item.get("eligibility_state", "eligible") != "disqualified"
                        and within_selection_window(item)):
                    return False
            return self._mark_not_selected(source_id)

    async def _refresh_match_locked(self, match: dict[str, Any]) -> dict[str, Any]:
        match_id = str(match.get("source_match_id") or "")
        if not match_id:
            return {"status": "unmatched", "reason": "Missing Aloha source_match_id."}
        previous = await asyncio.to_thread(self.store.get, match_id) or {}
        state = dict(previous)
        # Purge legacy fields from older deployments; only Over 0.5 YES is retained.
        for forbidden_key in ("no_asset_id", "no_token_id", "metadata", "outcomes"):
            state.pop(forbidden_key, None)
        state["source_match_id"] = match_id
        previous_aloha_match = state.get("aloha_match") or {}
        current_aloha_match = {
            "home": ((match.get("home_team") or match.get("home") or {}).get("name")),
            "away": ((match.get("away_team") or match.get("away") or {}).get("name")),
            "kickoff_utc": match.get("kickoff_utc"),
            "fixture_id": (match.get("source") or {}).get("fixture_id"),
        }
        fixture_changed = bool(previous_aloha_match) and previous_aloha_match != current_aloha_match
        state["aloha_match"] = current_aloha_match
        matched_but_invalid = (
            state.get("status") == "matched"
            and (
                state.get("market_scope") != ALLOWED_MARKET_SCOPE
                or not _is_over_half_goals(state.get("question"))
            )
        )
        should_discover = (
            matched_but_invalid
            or not state.get("last_discovery_at_utc")
            or (
                state.get("status") != "matched"
                and (
                    fixture_changed
                    or (
                        state.get("status") != "market_resolved"
                        and self._discovery_retry_due(state)
                    )
                )
            )
        )
        if should_discover:
            try:
                discovered = await self.discover(match)
                await asyncio.to_thread(self._set_connectivity, "connected", "Gamma discovery request confirmed.")
                if (
                    discovered.get("status") not in ("matched", "unsupported_protocol")
                    or discovered.get("market_id") != state.get("market_id")
                    or discovered.get("protocol_version") != state.get("protocol_version")
                ):
                    for key in (
                        "event_id", "event_title", "event_slug", "market_id", "condition_id",
                        "question", "market_slug", "market_scope", "yes_asset_id",
                        "protocol_version", "market_active", "market_closed", "accepting_orders",
                        "over_05_yes_best_ask_cents", "over_05_yes_best_ask_cents_exact",
                        "quote_valid", "quote_connection", "quote_confirmed_at_utc", "initial_book_loaded",
                        "volume", "volume_24h", "liquidity", "maker_base_fee", "taker_base_fee",
                        "fees_enabled", "fee_type", "book", "last_market_update_at_utc",
                    ):
                        state.pop(key, None)
                state.update(discovered)
                state["last_discovery_at_utc"] = utc_now()
            except Exception as exc:
                self._last_error = f"{type(exc).__name__}: {exc}"
                state.update({"status": "error", "reason": "Polymarket discovery request failed."})
                state["last_discovery_at_utc"] = utc_now()
                state["last_error_at_utc"] = utc_now()
                await asyncio.to_thread(self._set_connectivity, "degraded", self._last_error)
                await asyncio.to_thread(self.store.save, match_id, state)
                return state
        if state.get("status") == "matched":
            asset_id = str(state.get("yes_asset_id") or "")
            version_before_request = self._book_versions.get(asset_id, 0)
            try:
                book = await self.fetch_book(state)
                if version_before_request == self._book_versions.get(asset_id, 0):
                    if self._ws_connected:
                        self._set_book_snapshot(state, book, "rest")
                    else:
                        state.pop("book", None)
                        state["over_05_yes_best_ask_cents"] = None
                        state["over_05_yes_best_ask_cents_exact"] = None
                        state["quote_valid"] = False
                        state["quote_connection"] = "disconnected"
                        state["initial_book_loaded"] = False
                    state.pop("market_data_error", None)
                    await asyncio.to_thread(self._set_connectivity, "connected", "Public Gamma/CLOB request confirmed.")
                else:
                    latest = await asyncio.to_thread(self.store.get, match_id)
                    if latest and latest.get("status") == "matched":
                        state.update(latest)
            except Exception as exc:
                if version_before_request == self._book_versions.get(asset_id, 0):
                    state["market_data_error"] = f"{type(exc).__name__}: {exc}"[:240]
                    existing_book = state.get("book") if isinstance(state.get("book"), dict) else {}
                    existing_best_ask = _decimal(existing_book.get("best_ask"))
                    # A failed REST reconciliation must not erase a valid quote
                    # while the market WebSocket is still connected. The WS
                    # heartbeat owns connection validity; disconnect handling
                    # invalidates the quote independently.
                    if (
                        self._ws_connected
                        and state.get("quote_valid") is True
                        and existing_best_ask is not None
                    ):
                        await asyncio.to_thread(
                            self._set_connectivity,
                            "connected",
                            "WebSocket remains active; REST order-book reconciliation failed.",
                        )
                    else:
                        state.pop("book", None)
                        state["initial_book_loaded"] = False
                        state["over_05_yes_best_ask_cents"] = None
                        state["over_05_yes_best_ask_cents_exact"] = None
                        state["quote_valid"] = False
                        state["quote_connection"] = "error"
                        await asyncio.to_thread(self._set_connectivity, "degraded", state["market_data_error"])
                else:
                    latest = await asyncio.to_thread(self.store.get, match_id)
                    if latest and latest.get("status") == "matched":
                        state.update(latest)
        state["updated_at_utc"] = utc_now()
        await asyncio.to_thread(self.store.save, match_id, state)
        if previous.get("status") != state.get("status") and self.database is not None:
            status = str(state.get("status") or "unknown")
            teams = f"{current_aloha_match.get('home') or '—'} vs {current_aloha_match.get('away') or '—'}"
            market = str(state.get("question") or "")
            event_id = f"polymarket-match:{match_id}:{status}:{state.get('market_id') or state.get('event_slug') or ''}:{state['updated_at_utc']}"
            message = f"ALOHA-BOT — Polymarket {teams}: {status}."
            if market and status == "matched":
                message += f" Piață: {market}."
            if state.get("reason") and status != "matched":
                message += f" Motiv: {state['reason']}"
            try:
                await asyncio.to_thread(self.database.enqueue_telegram_notification, event_id, message, state["updated_at_utc"])
            except Exception:
                LOGGER.exception("Could not enqueue Polymarket state notification")
        self._emit_update()
        return state

    def get_match_state(
        self,
        source_match_id: str,
        budget_usdc: str | None = None,
        *,
        cached_state: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        # Dashboard snapshots pass the already-loaded store row to avoid one SQLite
        # connection/query per tracked match. Other callers retain the normal lookup.
        state = cached_state if cached_state is not None else self.store.get(source_match_id)
        if not state:
            return None
        result = dict(state)
        if result.get("status") == "matched" and result.get("quote_valid") is True:
            quote_at = result.get("quote_confirmed_at_utc") or result.get("last_market_update_at_utc")
            try:
                parsed_quote_at = datetime.fromisoformat(str(quote_at).replace("Z", "+00:00"))
                if parsed_quote_at.tzinfo is None:
                    parsed_quote_at = parsed_quote_at.replace(tzinfo=timezone.utc)
                quote_age = (datetime.now(timezone.utc) - parsed_quote_at.astimezone(timezone.utc)).total_seconds()
                if quote_age > QUOTE_STALE_SECONDS:
                    result["quote_valid"] = False
                    result["quote_connection"] = "stale"
                    result["quote_stale"] = True
            except (TypeError, ValueError):
                result["quote_valid"] = False
                result["quote_connection"] = "stale"
                result["quote_stale"] = True
        if result.get("status") == "matched" and (
            result.get("market_scope") != ALLOWED_MARKET_SCOPE
            or not _is_over_half_goals(result.get("question"))
        ):
            result.update({"status": "market_access_blocked", "reason": "Only Over 0.5 Goals YES is authorized."})
            for forbidden_key in ("yes_asset_id", "no_asset_id", "no_token_id", "book", "over_05_yes_best_ask_cents", "over_05_yes_best_ask_cents_exact"):
                result.pop(forbidden_key, None)
        if result.get("status") != "matched" or result.get("quote_valid") is not True:
            result.pop("book", None)
            result.pop("over_05_yes_best_ask_cents", None)
            result.pop("over_05_yes_best_ask_cents_exact", None)
            result.pop("yes_asset_id", None)
            result["quote_valid"] = False
        result.pop("metadata", None)
        result.pop("no_asset_id", None)
        result.pop("no_token_id", None)
        result.pop("outcomes", None)
        if budget_usdc is not None:
            amount = _decimal(budget_usdc)
            if amount is None or amount <= 0:
                raise ValueError("budget_usdc must be a positive decimal.")
            book = state.get("book") if state.get("status") == "matched" and state.get("quote_valid") is True else None
            estimate_book = book if isinstance(book, dict) and book.get("depth_valid") is True else None
            result["paper_buy_estimate"] = estimate_buy(estimate_book, amount)
        return result

    async def run(self) -> None:
        self._ws_task = asyncio.create_task(self._websocket_loop(), name="polymarket-market-ws")
        while not self._stop.is_set():
            try:
                selected_rows = await asyncio.to_thread(self.database.selected_matches)
                selected = [
                    item for item in selected_rows
                    if item.get("eligibility_state", "eligible") != "disqualified"
                    and within_selection_window(item)
                ]
                open_matches = []
                if hasattr(self.database, "paper_open_matches"):
                    open_matches.extend(await asyncio.to_thread(self.database.paper_open_matches))
                if hasattr(self.database, "live_open_matches"):
                    open_matches.extend(await asyncio.to_thread(self.database.live_open_matches))
                open_by_id = {str(item.get("source_match_id")): item for item in open_matches if item.get("source_match_id")}
                selected_by_id = {str(item.get("source_match_id")): item for item in selected if item.get("source_match_id")}
                for source_id, open_match in open_by_id.items():
                    selected_by_id.setdefault(source_id, open_match)
                selected = list(selected_by_id.values())
                finished_statuses = {"ft", "aet", "pen", "full_time", "finished", "cancelled", "canceled", "abandoned"}
                finished_shorts = {"FT", "AET", "PEN", "CANC", "ABD", "AWD", "WO"}
                active_selected = []
                for match in selected:
                    source_id = str(match.get("source_match_id") or "")
                    status = str(match.get("status") or "").casefold().replace("-", "_")
                    status_short = str(match.get("status_short") or "").upper()
                    if status in finished_statuses or status_short in finished_shorts:
                        if source_id and source_id in open_by_id:
                            # Keep the original entry fixture monitored until the Polymarket
                            # market itself reaches a confirmed final resolution.
                            active_selected.append(open_by_id[source_id])
                            continue
                        if source_id:
                            await asyncio.to_thread(self.database.remove_selected_match, source_id, utc_now())
                            state = await asyncio.to_thread(self.store.get, source_id) or {"source_match_id": source_id}
                            state.update({
                                "status": "finished", "quote_valid": False,
                                "over_05_yes_best_ask_cents": None,
                                "over_05_yes_best_ask_cents_exact": None,
                                "book": None, "reason": "Fixture finished; removed from monitoring.",
                                "updated_at_utc": utc_now(),
                            })
                            await asyncio.to_thread(self.store.save, source_id, state)
                    else:
                        active_selected.append(match)
                selected = active_selected
                semaphore = asyncio.Semaphore(8)

                async def refresh_limited(match: dict[str, Any]) -> None:
                    async with semaphore:
                        await self.refresh_match(match)

                results = await asyncio.gather(
                    *(refresh_limited(match) for match in selected),
                    return_exceptions=True,
                )
                failures = [result for result in results if isinstance(result, Exception)]
                for failure in failures:
                    LOGGER.error("Polymarket match refresh failed: %s", failure)
                selected_ids = {str(m.get("source_match_id")) for m in selected}
                stored_states = await asyncio.to_thread(self.store.all)
                for source_id in set(stored_states) - selected_ids:
                    await asyncio.to_thread(self._mark_not_selected_if_still_absent, source_id)
                await asyncio.to_thread(self._mark_connectivity_stale)
            except asyncio.CancelledError:
                raise
            except Exception:
                LOGGER.exception("Polymarket polling cycle failed")
                await asyncio.to_thread(self._set_connectivity, "degraded", "Background market-data polling failed.")
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=POLL_SECONDS)
                self._wake.clear()
            except asyncio.TimeoutError:
                pass

    async def _websocket_loop(self) -> None:
        while not self._stop.is_set():
            asset_ids = sorted(await asyncio.to_thread(self.store.asset_ids))
            if not asset_ids:
                await asyncio.sleep(2)
                continue
            disconnect_reason = "connection_closed"
            try:
                async with websockets.connect(MARKET_WS, ping_interval=None, close_timeout=5, max_size=2**20) as ws:
                    await ws.send(json.dumps({"assets_ids": asset_ids, "type": "market", "custom_feature_enabled": True}))
                    self._ws_connected = True
                    pong_received = asyncio.Event()
                    send_lock = asyncio.Lock()

                    async def receive_messages() -> None:
                        while not self._stop.is_set():
                            if sorted(await asyncio.to_thread(self.store.asset_ids)) != asset_ids:
                                return
                            message = await ws.recv()
                            if message == "PONG":
                                pong_received.set()
                                self._ws_last_pong_at = utc_now()
                                await asyncio.to_thread(self._set_connectivity, "connected", "Polymarket WebSocket heartbeat confirmed.")
                                continue
                            if message == "PING":
                                async with send_lock:
                                    await ws.send("PONG")
                                continue
                            try:
                                events = json.loads(message)
                            except (TypeError, ValueError):
                                continue
                            valid_events = [
                                event for event in (events if isinstance(events, list) else [events])
                                if isinstance(event, dict)
                            ]
                            if valid_events:
                                await asyncio.to_thread(self._apply_market_events, valid_events)

                    async def send_heartbeats() -> None:
                        loop = asyncio.get_running_loop()
                        next_ping_at = loop.time() + WS_HEARTBEAT_INTERVAL_SECONDS
                        while not self._stop.is_set():
                            await asyncio.sleep(max(0.0, next_ping_at - loop.time()))
                            if self._stop.is_set():
                                return
                            # Keep PING cadence anchored to connection time, not PONG
                            # arrival time, so network latency cannot stretch intervals.
                            next_ping_at += WS_HEARTBEAT_INTERVAL_SECONDS
                            # Clear before sending so a delayed PONG from an earlier
                            # heartbeat cannot satisfy the current heartbeat.
                            pong_received.clear()
                            async with send_lock:
                                await ws.send("PING")
                            try:
                                await asyncio.wait_for(
                                    pong_received.wait(),
                                    timeout=WS_HEARTBEAT_TIMEOUT_SECONDS,
                                )
                            except asyncio.TimeoutError as exc:
                                raise ConnectionError(
                                    "Polymarket WebSocket heartbeat timed out: PONG not received."
                                ) from exc

                    receiver_task = asyncio.create_task(
                        receive_messages(), name="polymarket-market-ws-receiver"
                    )
                    heartbeat_task = asyncio.create_task(
                        send_heartbeats(), name="polymarket-market-ws-heartbeat"
                    )
                    resync_task = asyncio.create_task(
                        self._resync_assets(asset_ids), name="polymarket-market-ws-resync"
                    )
                    tasks = {receiver_task, heartbeat_task, resync_task}
                    try:
                        # Keep the receiver and heartbeat supervised while the
                        # initial REST book synchronization is still in progress.
                        done, _ = await asyncio.wait(
                            tasks, return_when=asyncio.FIRST_COMPLETED
                        )
                        if receiver_task in done or heartbeat_task in done:
                            for task in done:
                                task.result()
                            if self._stop.is_set():
                                disconnect_reason = "service_stopping"
                            elif sorted(await asyncio.to_thread(self.store.asset_ids)) != asset_ids:
                                disconnect_reason = "subscription_changed"
                            else:
                                raise ConnectionError(
                                    "Polymarket WebSocket task stopped during initial resync."
                                )
                        resync_task.result()
                        done, _ = await asyncio.wait(
                            {receiver_task, heartbeat_task},
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                        for task in done:
                            task.result()
                        if self._stop.is_set():
                            disconnect_reason = "service_stopping"
                        elif sorted(await asyncio.to_thread(self.store.asset_ids)) != asset_ids:
                            disconnect_reason = "subscription_changed"
                        else:
                            raise ConnectionError(
                                "Polymarket WebSocket receiver stopped unexpectedly."
                            )
                    finally:
                        for task in tasks:
                            if not task.done():
                                task.cancel()
                        await asyncio.gather(*tasks, return_exceptions=True)
            except asyncio.CancelledError:
                disconnect_reason = "service_stopping"
                await asyncio.to_thread(self._invalidate_quotes, disconnect_reason)
                LOGGER.info(
                    "Polymarket market WebSocket disconnected at %s: %s",
                    utc_now(), disconnect_reason,
                )
                raise
            except Exception as exc:
                disconnect_reason = f"{type(exc).__name__}: {exc}"
                LOGGER.warning(
                    "Polymarket market WebSocket disconnected at %s: %s",
                    utc_now(), disconnect_reason,
                )
                await asyncio.to_thread(self._invalidate_quotes, disconnect_reason)
                await asyncio.sleep(WS_RECONNECT_DELAY_SECONDS)
            else:
                LOGGER.info(
                    "Polymarket market WebSocket disconnected at %s: %s",
                    utc_now(), disconnect_reason,
                )
                await asyncio.to_thread(self._invalidate_quotes, disconnect_reason)
                if disconnect_reason == "subscription_changed":
                    await asyncio.sleep(0.1)

    async def _resync_assets(self, asset_ids: list[str]) -> None:
        all_states = await asyncio.to_thread(self.store.all)
        states = {
            str(item.get("yes_asset_id")): item
            for item in all_states.values()
            if item.get("status") == "matched" and str(item.get("yes_asset_id") or "") in asset_ids
        }
        semaphore = asyncio.Semaphore(8)

        async def sync(asset_id: str, state: dict[str, Any]) -> None:
            async with semaphore:
                version_before_request = self._book_versions.get(asset_id, 0)
                try:
                    book = await self.fetch_book(state)
                    if version_before_request != self._book_versions.get(asset_id, 0):
                        return
                    self._set_book_snapshot(state, book, "rest")
                    await asyncio.to_thread(self.store.save, str(state["source_match_id"]), state)
                    await asyncio.to_thread(self._set_connectivity, "connected", "CLOB YES order book resync confirmed.")
                    self._emit_update()
                except Exception as exc:
                    LOGGER.warning("CLOB resync failed for asset %s: %s", asset_id, exc)
                    if version_before_request == self._book_versions.get(asset_id, 0):
                        state["quote_valid"] = False
                        state["over_05_yes_best_ask_cents"] = None
                        state["over_05_yes_best_ask_cents_exact"] = None
                        state["book"] = None
                        state["quote_connection"] = "error"
                        await asyncio.to_thread(self.store.save, str(state["source_match_id"]), state)

        await asyncio.gather(
            *(sync(asset_id, state) for asset_id, state in states.items()),
            return_exceptions=True,
        )
        self._emit_update()

    def _invalidate_quotes(self, reason: str) -> None:
        self._ws_connected = False
        for source_id, state in self.store.all().items():
            if state.get("status") != "matched":
                continue
            asset_id = str(state.get("yes_asset_id") or "")
            if asset_id:
                self._book_versions[asset_id] = self._book_versions.get(asset_id, 0) + 1
            state["quote_valid"] = False
            state["quote_connection"] = "disconnected"
            state["over_05_yes_best_ask_cents"] = None
            state["over_05_yes_best_ask_cents_exact"] = None
            state["book"] = None
            state["initial_book_loaded"] = True
            state["quote_invalid_reason"] = reason
            self.store.save(source_id, state)
        self._books.clear()
        self._emit_update()

    def _apply_market_events(self, events: list[dict[str, Any]]) -> None:
        for event in events:
            self._apply_market_event(event)

    def _apply_market_event(self, event: dict[str, Any]) -> None:
        event_type = str(event.get("event_type") or event.get("type") or "")
        if event_type == "market_resolved":
            condition_id = str(event.get("market") or event.get("condition_id") or "")
            if not condition_id:
                return
            for source_id, state in self.store.all().items():
                if state.get("status") != "matched" or str(state.get("condition_id") or "") != condition_id:
                    continue
                asset_id = str(state.get("yes_asset_id") or "")
                if asset_id:
                    self._book_versions[asset_id] = self._book_versions.get(asset_id, 0) + 1
                    self._books.pop(asset_id, None)
                state.update({
                    "status": "market_resolved",
                    "market_active": False,
                    "market_closed": True,
                    "accepting_orders": False,
                    "quote_valid": False,
                    "quote_connection": "resolved",
                    "over_05_yes_best_ask_cents": None,
                    "over_05_yes_best_ask_cents_exact": None,
                    "book": None,
                    "reason": "Polymarket resolved this market; its quote is no longer usable.",
                    "market_resolved_at_utc": utc_now(),
                    "updated_at_utc": utc_now(),
                })
                self.store.save(source_id, state)
                if self.database is not None:
                    try:
                        self.database.enqueue_telegram_notification(
                            f"polymarket-market-resolved:{source_id}:{condition_id}",
                            f"ALOHA-BOT — piața Polymarket pentru {state.get('aloha_match', {}).get('home', '—')} vs {state.get('aloha_match', {}).get('away', '—')} a fost rezolvată.",
                            state["updated_at_utc"],
                        )
                    except Exception:
                        LOGGER.exception("Could not enqueue market-resolved notification")
            self._emit_update()
            return
        changes = event.get("price_changes") if event_type == "price_change" else None
        if isinstance(changes, list):
            for change in changes:
                if isinstance(change, dict):
                    self._apply_asset_change(str(change.get("asset_id") or ""), "price_change", change)
            return
        asset_id = str(event.get("asset_id") or "")
        if asset_id:
            self._apply_asset_change(asset_id, event_type, event)

    def _apply_asset_change(self, asset_id: str, event_type: str, event: dict[str, Any]) -> None:
        for source_id, state in self.store.all().items():
            if state.get("yes_asset_id") != asset_id or state.get("status") != "matched":
                continue
            book = dict(self._books.get(asset_id) or state.get("book") or {})
            if event_type == "book":
                book = normalise_book(event)
            elif event_type == "best_bid_ask":
                book.update({
                    "best_bid": event.get("best_bid"),
                    "best_ask": event.get("best_ask"),
                    "spread": event.get("spread"),
                    "bids": [],
                    "asks": [],
                })
                # This event carries top-of-book prices, not full depth. Drop
                # stale levels and prohibit estimates until a full book arrives.
                book["depth_valid"] = False
            elif event_type == "price_change":
                side = str(event.get("side") or "").casefold()
                price, size = _decimal(event.get("price")), _decimal(event.get("size"))
                if book.get("depth_valid") is True and side in ("buy", "sell") and price is not None and size is not None:
                    key = "bids" if side == "buy" else "asks"
                    levels = {str(x.get("price")): (_decimal(x.get("size")) or Decimal(0)) for x in book.get(key, [])}
                    if size <= 0:
                        levels.pop(str(price), None)
                    else:
                        levels[str(price)] = size
                    book[key] = [{"price": p, "size": str(q)} for p, q in levels.items() if q > 0]
                    book[key].sort(key=lambda x: Decimal(x["price"]), reverse=(key == "bids"))
                    book["best_bid"] = book["bids"][0]["price"] if book.get("bids") else None
                    book["best_ask"] = book["asks"][0]["price"] if book.get("asks") else None
                if event.get("best_bid") is not None:
                    book["best_bid"] = str(event["best_bid"])
                if event.get("best_ask") is not None:
                    book["best_ask"] = str(event["best_ask"])
            elif event_type == "tick_size_change":
                book["tick_size"] = event.get("new_tick_size") or event.get("tick_size")
            else:
                continue
            best = _decimal(book.get("best_ask"))
            self._book_versions[asset_id] = self._book_versions.get(asset_id, 0) + 1
            state["book"] = book
            state["over_05_yes_best_ask_cents_exact"] = str(best * 100) if best is not None else None
            state["over_05_yes_best_ask_cents"] = int((best * 100).quantize(Decimal("1"))) if best is not None else None
            state["quote_valid"] = self._ws_connected and best is not None
            state["quote_connection"] = "websocket" if self._ws_connected else "disconnected"
            state["quote_confirmed_at_utc"] = utc_now()
            state["last_market_update_at_utc"] = utc_now()
            state["updated_at_utc"] = utc_now()
            self._books[asset_id] = book
            self.store.save(source_id, state)
            self._emit_update()

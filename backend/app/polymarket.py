from __future__ import annotations

import asyncio
import json
import logging
import re
import sqlite3
import unicodedata
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import httpx
import websockets

LOGGER = logging.getLogger(__name__)
GAMMA_BASE = "https://gamma-api.polymarket.com"
CLOB_BASE = "https://clob.polymarket.com"
DATA_BASE = "https://data-api.polymarket.com"
MARKET_WS = "wss://ws-subscriptions-clob.polymarket.com/ws/market"
DISCOVERY_RETRY_SECONDS = 60
POLL_SECONDS = 10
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
            if state.get("status") == "matched" and state.get("protocol_version") == "v1" and state.get("yes_asset_id"):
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

    def initialize(self) -> None:
        self.store.initialize()
        if self.client.is_closed:
            self.client = httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=5.0), headers={
                "User-Agent": "Aloha-Bot/1.0 read-only market-data",
                "Accept": "application/json",
            })
        self._stop = asyncio.Event()
        self._ws_task = None

    async def close(self) -> None:
        self._stop.set()
        if self._ws_task:
            self._ws_task.cancel()
            try:
                await self._ws_task
            except asyncio.CancelledError:
                pass
        await self.client.aclose()

    def _set_connectivity(self, status: str, detail: str | None = None) -> None:
        try:
            with self.database.connection() as conn:
                conn.execute(
                    """INSERT INTO service_checks(service,status,checked_at_utc,detail)
                       VALUES('polymarket',?,?,?) ON CONFLICT(service) DO UPDATE SET
                       status=excluded.status, checked_at_utc=excluded.checked_at_utc,
                       detail=excluded.detail""",
                    (status, utc_now(), (detail or "")[:240]),
                )
        except Exception:
            LOGGER.exception("Could not update Polymarket connectivity state")

    async def _get_json(self, url: str, params: dict[str, Any] | None = None) -> Any:
        response = await self.client.get(url, params=params)
        response.raise_for_status()
        return response.json()

    async def discover(self, match: dict[str, Any]) -> dict[str, Any]:
        home = ((match.get("home_team") or match.get("home") or {}).get("name") or "")
        away = ((match.get("away_team") or match.get("away") or {}).get("name") or "")
        if not home or not away:
            return {"status": "unmatched", "reason": "Aloha match is missing a home or away team name."}

        events = []
        for query in (f"{home} {away}", f"{away} {home}"):
            search = await self._get_json(f"{GAMMA_BASE}/public-search", {"q": query})
            if isinstance(search, dict):
                events.extend(search.get("events", []))
        candidate_events = []
        seen = set()
        for event_stub in events:
            event_id = str(event_stub.get("id") or "")
            if not event_id or event_id in seen:
                continue
            seen.add(event_id)
            event = await self._get_json(f"{GAMMA_BASE}/events/{event_id}")
            title = event.get("title") or event_stub.get("title") or ""
            event_slug = event.get("slug") or event_stub.get("slug") or ""
            if event.get("closed") is True or event.get("active") is False:
                continue
            if not _event_matches_kickoff(match, event):
                continue
            searchable = f"{title} {event_slug}"
            if not (_contains_team(searchable, home) and _contains_team(searchable, away)):
                continue
            markets = event.get("markets") or []
            for market in markets:
                question = market.get("question") or market.get("groupItemTitle") or ""
                if not _is_over_half_goals(question):
                    continue
                # A single-team goals line is not the match total-goals market.
                home_in_question = _contains_team(question, home)
                away_in_question = _contains_team(question, away)
                if home_in_question != away_in_question:
                    continue
                if market.get("closed") is True or market.get("active") is False:
                    continue
                candidate_events.append((event, market))

        if not candidate_events:
            return {"status": "not_found", "reason": "No active event with both Aloha teams and an explicit Over 0.5 Goals market was found."}
        unique = {}
        for event, market in candidate_events:
            unique[str(market.get("id") or market.get("conditionId") or market.get("slug"))] = (event, market)
        candidates = list(unique.values())
        if len(candidates) != 1:
            return {
                "status": "ambiguous",
                "reason": "More than one active Over 0.5 Goals market matches this fixture; manual verification is required.",
                "candidate_count": len(candidates),
                "candidates": [
                    {"event_id": str(event.get("id")), "event_title": event.get("title"),
                     "market_id": str(market.get("id")), "question": market.get("question"),
                     "slug": market.get("slug")}
                    for event, market in candidates[:10]
                ],
            }

        event, market = candidates[0]
        version = str(market.get("version") or "v1").lower()
        outcomes = _json_array(market.get("outcomes"))
        yes_index = _yes_outcome_index(outcomes)
        if yes_index is None:
            return {"status": "unmatched", "reason": "The market does not expose an unambiguous YES outcome."}

        if version == "v2" or market.get("positionIds"):
            assets = _json_array(market.get("positionIds"))
            if len(assets) <= yes_index:
                return {"status": "unmatched", "reason": "Protocol V2 market is missing its YES position ID."}
            protocol_version = "v2"
            yes_asset_id = str(assets[yes_index])
        else:
            tokens = _json_array(market.get("clobTokenIds"))
            if len(tokens) <= yes_index:
                return {"status": "unmatched", "reason": "The CTF market is missing its YES token ID."}
            protocol_version = "v1"
            yes_asset_id = str(tokens[yes_index])

        # Store only the authorized YES outcome. Never retain the NO asset ID,
        # other market outcomes, or the full Gamma market object.
        return {
            "status": "matched",
            "reason": None,
            "protocol_version": protocol_version,
            "event_id": str(event.get("id")),
            "event_title": event.get("title"),
            "event_slug": event.get("slug"),
            "market_id": str(market.get("id")),
            "condition_id": market.get("conditionId"),
            "question": market.get("question"),
            "market_slug": market.get("slug"),
            "market_scope": ALLOWED_MARKET_SCOPE,
            "yes_asset_id": yes_asset_id,
            "market_active": market.get("active"),
            "market_closed": market.get("closed"),
            "accepting_orders": market.get("acceptingOrders"),
            "liquidity": market.get("liquidityNum", market.get("liquidity")),
        }

    async def fetch_book(self, state: dict[str, Any]) -> dict[str, Any]:
        if state.get("status") != "matched" or state.get("market_scope") != ALLOWED_MARKET_SCOPE or not _is_over_half_goals(state.get("question")):
            raise ValueError("Market access denied: only Over 0.5 Goals YES is authorized.")
        asset_id = state.get("yes_asset_id")
        if not asset_id:
            raise ValueError("Authorized Over 0.5 YES market has no YES asset ID.")
        raw = await self._get_json(f"{CLOB_BASE}/book", {"token_id": asset_id})
        return normalise_book(raw)

    async def fetch_history(self, state: dict[str, Any], interval: str = "1d") -> dict[str, Any]:
        if state.get("status") != "matched" or state.get("market_scope") != ALLOWED_MARKET_SCOPE or not _is_over_half_goals(state.get("question")):
            raise ValueError("Market access denied: only Over 0.5 Goals YES is authorized.")
        if state.get("protocol_version") != "v1":
            raise ValueError("Price history is currently supported only for Protocol V1 Over 0.5 YES markets.")
        if interval not in ("1h", "1d", "1w", "max"):
            raise ValueError("interval must be one of: 1h, 1d, 1w, max.")
        asset_id = state.get("yes_asset_id")
        if not asset_id:
            raise ValueError("Matched market has no YES outcome asset ID.")
        params = {"token_id": asset_id, "interval": interval}
        if interval != "max":
            params["bucket_seconds"] = 3600
        return await self._get_json(f"{DATA_BASE}/v2/prices-history", params)

    async def refresh_match(self, match: dict[str, Any]) -> dict[str, Any]:
        match_id = str(match.get("source_match_id") or "")
        if not match_id:
            return {"status": "unmatched", "reason": "Missing Aloha source_match_id."}
        previous = self.store.get(match_id) or {}
        state = dict(previous)
        # Purge legacy fields from older deployments; only Over 0.5 YES is retained.
        for forbidden_key in ("no_asset_id", "no_token_id", "metadata", "outcomes"):
            state.pop(forbidden_key, None)
        state["source_match_id"] = match_id
        state["aloha_match"] = {
            "home": ((match.get("home_team") or match.get("home") or {}).get("name")),
            "away": ((match.get("away_team") or match.get("away") or {}).get("name")),
            "kickoff_utc": match.get("kickoff_utc"),
            "fixture_id": (match.get("source") or {}).get("fixture_id"),
        }
        should_discover = (
            state.get("status") != "matched"
            or state.get("market_scope") != ALLOWED_MARKET_SCOPE
            or not _is_over_half_goals(state.get("question"))
            or not state.get("last_discovery_at_utc")
            or (datetime.now(timezone.utc) - datetime.fromisoformat(state["last_discovery_at_utc"].replace("Z", "+00:00"))).total_seconds() >= DISCOVERY_RETRY_SECONDS
        )
        if should_discover:
            try:
                discovered = await self.discover(match)
                if (
                    discovered.get("status") not in ("matched", "unsupported_protocol")
                    or discovered.get("market_id") != state.get("market_id")
                    or discovered.get("protocol_version") != state.get("protocol_version")
                ):
                    for key in (
                        "event_id", "event_title", "event_slug", "market_id", "condition_id",
                        "question", "market_slug", "market_scope", "yes_asset_id",
                        "protocol_version", "market_active", "market_closed", "accepting_orders",
                        "over_05_yes_best_ask_cents",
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
                self._set_connectivity("degraded", self._last_error)
                self.store.save(match_id, state)
                return state
        if state.get("status") == "matched":
            try:
                state["book"] = await self.fetch_book(state)
                best_ask = _decimal((state.get("book") or {}).get("best_ask"))
                state["over_05_yes_best_ask_cents"] = (
                    int((best_ask * 100).quantize(Decimal("1"))) if best_ask is not None else None
                )
                state["last_market_update_at_utc"] = utc_now()
                state.pop("market_data_error", None)
                self._set_connectivity("connected", "Public Gamma and CLOB market data responding.")
            except Exception as exc:
                # A failed refresh must never leave a stale executable quote available.
                state.pop("book", None)
                state["over_05_yes_best_ask_cents"] = None
                state["market_data_error"] = f"{type(exc).__name__}: {exc}"[:240]
                self._set_connectivity("degraded", state["market_data_error"])
        else:
            self._set_connectivity("connected", "Gamma discovery responding; no unique supported market match.")
        state["updated_at_utc"] = utc_now()
        self.store.save(match_id, state)
        return state

    def get_match_state(self, source_match_id: str, budget_usdc: str | None = None) -> dict[str, Any] | None:
        state = self.store.get(source_match_id)
        if not state:
            return None
        result = dict(state)
        if result.get("status") == "matched" and (
            result.get("market_scope") != ALLOWED_MARKET_SCOPE
            or not _is_over_half_goals(result.get("question"))
        ):
            result.update({"status": "market_access_blocked", "reason": "Only Over 0.5 Goals YES is authorized."})
            for forbidden_key in ("yes_asset_id", "no_asset_id", "no_token_id", "book", "over_05_yes_best_ask_cents"):
                result.pop(forbidden_key, None)
        if result.get("status") != "matched":
            result.pop("book", None)
            result.pop("over_05_yes_best_ask_cents", None)
            result.pop("yes_asset_id", None)
        result.pop("metadata", None)
        result.pop("no_asset_id", None)
        result.pop("no_token_id", None)
        result.pop("outcomes", None)
        if budget_usdc is not None:
            amount = _decimal(budget_usdc)
            if amount is None or amount <= 0:
                raise ValueError("budget_usdc must be a positive decimal.")
            result["paper_buy_estimate"] = estimate_buy(state.get("book"), amount)
        return result

    async def run(self) -> None:
        self._ws_task = asyncio.create_task(self._websocket_loop(), name="polymarket-market-ws")
        while not self._stop.is_set():
            try:
                selected = self.database.selected_matches()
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
                for source_id in set(self.store.all()) - selected_ids:
                    self.store.save(source_id, {"source_match_id": source_id, "status": "not_selected", "reason": "Fixture is no longer in the Aloha selection queue.", "updated_at_utc": utc_now()})
            except asyncio.CancelledError:
                raise
            except Exception:
                LOGGER.exception("Polymarket polling cycle failed")
                self._set_connectivity("degraded", "Background market-data polling failed.")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=POLL_SECONDS)
            except asyncio.TimeoutError:
                pass

    async def _websocket_loop(self) -> None:
        while not self._stop.is_set():
            asset_ids = sorted(self.store.asset_ids())
            if not asset_ids:
                await asyncio.sleep(5)
                continue
            try:
                async with websockets.connect(MARKET_WS, ping_interval=None, close_timeout=5, max_size=2**20) as ws:
                    await ws.send(json.dumps({"assets_ids": asset_ids, "type": "market", "custom_feature_enabled": True}))
                    while not self._stop.is_set():
                        if sorted(self.store.asset_ids()) != asset_ids:
                            break
                        try:
                            message = await asyncio.wait_for(ws.recv(), timeout=10)
                        except asyncio.TimeoutError:
                            await ws.send("PING")
                            continue
                        if message in ("PONG", "PING"):
                            continue
                        try:
                            events = json.loads(message)
                        except (TypeError, ValueError):
                            continue
                        for event in (events if isinstance(events, list) else [events]):
                            if isinstance(event, dict):
                                self._apply_market_event(event)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                LOGGER.warning("Polymarket market WebSocket disconnected: %s", exc)
                await asyncio.sleep(5)

    def _apply_market_event(self, event: dict[str, Any]) -> None:
        asset_id = str(event.get("asset_id") or "")
        event_type = event.get("event_type") or event.get("type")
        for source_id, state in self.store.all().items():
            if state.get("yes_asset_id") != asset_id or state.get("status") != "matched":
                continue
            if event_type == "book":
                state["book"] = normalise_book(event)
            elif event_type == "best_bid_ask":
                book = state.get("book") or {}
                book.update({
                    "best_bid": event.get("best_bid"),
                    "best_ask": event.get("best_ask"),
                    "spread": event.get("spread"),
                    "received_at_utc": utc_now(),
                })
                state["book"] = book
            elif event_type == "last_trade_price":
                book = state.get("book") or {}
                book["last_trade_price"] = event.get("price")
                book["last_trade_side"] = event.get("side")
                book["received_at_utc"] = utc_now()
                state["book"] = book
            else:
                continue
            best_ask = _decimal((state.get("book") or {}).get("best_ask"))
            state["over_05_yes_best_ask_cents"] = (
                int((best_ask * 100).quantize(Decimal("1"))) if best_ask is not None else None
            )
            state["last_market_update_at_utc"] = utc_now()
            state["updated_at_utc"] = utc_now()
            self.store.save(source_id, state)

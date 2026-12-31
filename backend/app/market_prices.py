"""Read-only Polymarket Over 0.5 quotes for the dashboard queue (launch 1).

This module never trades. It reads through ``PrivateMarketData`` (which exposes no way to place
or change orders or to move funds) and keeps the latest result in memory for the dashboard. It
does not start the LIVE engine and does not touch wallet orders, positions or balances.
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

from . import team_links, telegram_texts
from .market_stream import MarketBookState, MarketStream
from .match_eligibility import within_selection_window
from .private_market_data import default_market_data, parse_order_book

LOGGER = logging.getLogger(__name__)

DEFAULT_INTERVAL_SECONDS = 30
# A quote older than this many intervals is shown as stale instead of as a live price.
STALE_AFTER_INTERVALS = 4

MARKET_PRICES_SNAPSHOT: dict[str, Any] = {
    "status": "starting",
    "message": "Prima citire a cotațiilor private nu a rulat încă.",
    "checked_at_utc": None,
    "interval_seconds": DEFAULT_INTERVAL_SECONDS,
    "items": {},
    "summary": {"matches": 0, "quoted": 0, "unavailable": 0},
}


def market_prices_enabled(environ: dict[str, str] | None = None) -> bool:
    value = (environ if environ is not None else os.environ).get("ALOHABOT_MARKET_PRICES_ENABLED", "1")
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def build_items(matches: list[dict[str, Any]], results: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """One display record per match; a price appears only when the order book is valid."""
    items: dict[str, dict[str, Any]] = {}
    for match in matches:
        source_id = str(match.get("source_match_id") or "")
        if not source_id:
            continue
        result = results.get(source_id) or {}
        book = result.get("book") if isinstance(result.get("book"), dict) else {}
        quoted = result.get("status") == "matched" and result.get("quote_valid") is True \
            and book.get("best_ask") is not None
        items[source_id] = {
            "quoted": quoted,
            "reason": str(result.get("reason") or "market_not_resolved"),
            "best_ask": str(book["best_ask"]) if quoted else None,
            "quote_at_utc": result.get("quote_confirmed_at_utc") if quoted else None,
            "source": "rest" if quoted else None,
            # Why an order book was rejected (no_asks, stale, tick_size, bad_level) and how old it was.
            "detail": None if quoted else book.get("invalid_reason"),
            "book_age_seconds": None if quoted else book.get("book_age_seconds"),
        }
    return items


def _summary(items: dict[str, dict[str, Any]]) -> dict[str, int]:
    quoted = sum(1 for item in items.values() if item["quoted"])
    return {"matches": len(items), "quoted": quoted, "unavailable": len(items) - quoted}


def _notify_names(database: Any, matches: list[dict[str, Any]], results: dict[str, dict[str, Any]], at: str) -> None:
    """One Telegram message per match: a newly learned name, or a match with no Polymarket event."""
    enqueue = getattr(database, "enqueue_telegram_notification", None)
    if enqueue is None:
        return
    for match in matches:
        source_id = str(match.get("source_match_id") or "")
        result = results.get(source_id) or {}
        title = " - ".join(str((match.get(side) or {}).get("name") or "?") for side in ("home_team", "away_team"))
        for learned in result.get("learned_names") or []:
            enqueue(f"live-error:v1:alias:{source_id}:{learned}", telegram_texts.name_learned(title, learned), at)
        if result.get("candidates"):
            try:
                team_links.offer(database, match, list(result["candidates"]))
            except Exception as exc:  # the message matters more than its buttons
                LOGGER.warning("Link buttons unavailable: %s", type(exc).__name__)
            enqueue(f"live-error:v1:nomatch:{source_id}",
                    telegram_texts.no_event(title, list(result["candidates"])), at)


async def refresh_once(
    database: Any,
    sdk: Any,
    *,
    market_data_factory: Callable[[Any], Any] = default_market_data,
    clock: Callable[[], datetime] = _utc_now,
    snapshot: dict[str, Any] | None = None,
    interval_seconds: int = DEFAULT_INTERVAL_SECONDS,
) -> dict[str, Any]:
    """One read-only pass over the selected matches in the 36-hour window."""
    target = MARKET_PRICES_SNAPSHOT if snapshot is None else snapshot
    now = clock()
    all_matches = await asyncio.to_thread(database.selected_matches)
    matches = [item for item in all_matches if within_selection_window(item, now)]
    results = await market_data_factory(sdk).resolve_markets(matches) if matches else {}
    items = build_items(matches, results)
    await asyncio.to_thread(_notify_names, database, matches, results, _iso(now))
    target.update(
        status="ok",
        message="Cotații private read-only.",
        checked_at_utc=_iso(now),
        interval_seconds=interval_seconds,
        items=items,
        summary=_summary(items),
        assets={source_id: str(result["yes_asset_id"]) for source_id, result in results.items()
                if source_id in items and result.get("status") == "matched" and result.get("yes_asset_id")},
    )
    return target


def apply_stream_quotes(target: dict[str, Any], state: MarketBookState, now: datetime) -> bool:
    """Overlay verified stream prices on the snapshot; True when a price shown on screen changed."""
    items = target.get("items") or {}
    changed = False
    for source_id, asset_id in (target.get("assets") or {}).items():
        item = items.get(source_id)
        live = state.snapshot(asset_id, now)
        if item is None or live["quote_valid"] is not True:
            continue
        best_ask = str(live["book"]["best_ask"])
        changed = changed or item["best_ask"] != best_ask
        items[source_id] = {**item, "quoted": True, "reason": "matched", "best_ask": best_ask,
                            "quote_at_utc": live["quote_confirmed_at_utc"], "source": "websocket",
                            "detail": None, "book_age_seconds": None}
    if changed:
        target["summary"] = _summary(items)
    return changed


class _LiveQuotes:
    """One stream for the matched assets; markets join and leave it without a restart."""

    def __init__(self, target: dict[str, Any], clock: Callable[[], datetime],
                 on_change: Callable[[], Awaitable[Any]] | None) -> None:
        self._target, self._clock, self._on_change = target, clock, on_change
        self._assets: set[str] = set()
        self._state = MarketBookState()
        self._stop: asyncio.Event | None = None
        self._stream: MarketStream | None = None
        self._task: asyncio.Task | None = None

    def connected(self) -> bool | None:
        """None when no match needs the stream; otherwise whether the subscription is alive."""
        if not self._assets or self._stream is None:
            return None
        return self._stream.connected and self._task is not None and not self._task.done()

    async def _updated(self) -> None:
        if apply_stream_quotes(self._target, self._state, self._clock()) and self._on_change:
            await self._on_change()

    async def follow(self, sdk: Any) -> None:
        assets = set((self._target.get("assets") or {}).values())
        if assets and self._assets and self._task is not None and not self._task.done():
            # The list changes with every match added or finished: only those markets move.
            for asset in self._assets - assets:
                self._state.untrack(asset)
            for asset in assets - self._assets:
                self._state.track(asset)
            self._assets = assets
        elif assets != self._assets or (self._task is not None and self._task.done()):
            await self.close()
            self._assets = assets
            if assets:
                async def reconcile(asset_id: str) -> dict[str, Any]:
                    return parse_order_book(await sdk.get_order_book(asset_id=asset_id), self._clock())

                self._state = MarketBookState(sorted(assets))
                self._stop = asyncio.Event()
                stream = self._stream = MarketStream(sdk, self._state, clock=self._clock,
                                      reconcile_book=reconcile, on_update=self._updated, name="afișare")
                self._task = asyncio.create_task(stream.run(self._stop), name="polymarket-market-stream")
        # The REST pass just rewrote the items; keep the newer stream prices on top.
        apply_stream_quotes(self._target, self._state, self._clock())

    async def close(self) -> None:
        task, self._task, self._stream, self._assets = self._task, None, None, set()
        if task is None:
            return
        self._stop.set()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception:
            LOGGER.debug("Market stream ended with an error", exc_info=True)


_ACTIVE_QUOTES: _LiveQuotes | None = None


def stream_connected() -> bool | None:
    return None if _ACTIVE_QUOTES is None else _ACTIVE_QUOTES.connected()


def _mark_failed(target: dict[str, Any], exc: Exception, clock: Callable[[], datetime]) -> None:
    # Keep the previous items: they age into "stale" instead of vanishing or being invented.
    target.update(status="error", message="Citirea cotațiilor a eșuat: " + type(exc).__name__,
                  failed_at_utc=_iso(clock()))


async def run_market_price_monitor(
    database: Any,
    *,
    sdk_factory: Callable[[], Awaitable[Any]] | None = None,
    market_data_factory: Callable[[Any], Any] = default_market_data,
    interval_seconds: int = DEFAULT_INTERVAL_SECONDS,
    clock: Callable[[], datetime] = _utc_now,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    snapshot: dict[str, Any] | None = None,
    max_cycles: int | None = None,
    on_change: Callable[[], Awaitable[Any]] | None = None,
) -> None:
    """Background loop; a failing cycle is logged and retried, never raised."""
    target = MARKET_PRICES_SNAPSHOT if snapshot is None else snapshot
    if sdk_factory is None:
        from .polymarket_deposit_wallet import PolymarketDepositWalletSDK
        sdk_factory = PolymarketDepositWalletSDK.connect_from_server_credentials
    sdk: Any = None
    cycles = 0
    live = _LiveQuotes(target, clock, on_change)
    if snapshot is None:
        global _ACTIVE_QUOTES
        _ACTIVE_QUOTES = live
    try:
        while max_cycles is None or cycles < max_cycles:
            cycles += 1
            try:
                if sdk is None:
                    sdk = await sdk_factory()
                await refresh_once(
                    database, sdk, market_data_factory=market_data_factory, clock=clock,
                    snapshot=target, interval_seconds=interval_seconds,
                )
                if hasattr(sdk, "subscribe"):
                    await live.follow(sdk)
                if on_change is not None:
                    await on_change()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                LOGGER.warning("Polymarket market price cycle failed: %s", type(exc).__name__)
                _mark_failed(target, exc, clock)
                await live.close()
                stale, sdk = sdk, None
                if stale is not None:
                    try:
                        await stale.close()
                    except Exception:
                        LOGGER.debug("Could not close the market price SDK", exc_info=True)
            if max_cycles is None or cycles < max_cycles:
                await sleep(interval_seconds)
    finally:
        await live.close()
        if sdk is not None:
            try:
                await sdk.close()
            except Exception:
                LOGGER.debug("Could not close the market price SDK", exc_info=True)


def connectivity_status(
    now: datetime | None = None, snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Dashboard connectivity row for the private quote reader."""
    source = MARKET_PRICES_SNAPSHOT if snapshot is None else snapshot
    status = source.get("status")
    checked = _parse(source.get("checked_at_utc"))
    limit = int(source.get("interval_seconds") or DEFAULT_INTERVAL_SECONDS) * STALE_AFTER_INTERVALS
    if status == "error":
        state = "error"
    elif status != "ok" or checked is None:
        state = "degraded"
    elif ((now or _utc_now()) - checked).total_seconds() > limit:
        state = "stale"
    else:
        state = "connected"
    return {"status": state, "checked_at_utc": source.get("checked_at_utc")}


def quote_for_dashboard(
    source_match_id: str, now: datetime | None = None, snapshot: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Display record for one match; ``source`` becomes ``stale`` when the data is too old."""
    source = MARKET_PRICES_SNAPSHOT if snapshot is None else snapshot
    item = (source.get("items") or {}).get(str(source_match_id))
    if item is None:
        return None
    result = dict(item)
    checked = _parse(source.get("checked_at_utc"))
    limit = int(source.get("interval_seconds") or DEFAULT_INTERVAL_SECONDS) * STALE_AFTER_INTERVALS
    current = now or _utc_now()
    if result["quoted"] and (checked is None or (current - checked).total_seconds() > limit):
        result["source"] = "stale"
    return result


def attach_quotes(data: dict[str, Any], now: datetime | None = None, snapshot: dict[str, Any] | None = None) -> None:
    """Add ``market_quote`` to every queued match and a small ``market_prices`` status block."""
    source = MARKET_PRICES_SNAPSHOT if snapshot is None else snapshot
    for match in [*(data.get("selected_matches") or []), data.get("next_match"), *(data.get("bet_matches") or [])]:
        if isinstance(match, dict):
            quote = quote_for_dashboard(str(match.get("source_match_id") or ""), now, source)
            if quote is not None:
                match["market_quote"] = quote
    data["market_prices"] = {
        "status": source.get("status"),
        "message": source.get("message"),
        "checked_at_utc": source.get("checked_at_utc"),
        "summary": dict(source.get("summary") or {}),
    }

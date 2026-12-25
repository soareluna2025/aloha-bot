"""Real-time Over 0.5 YES order book from the private client's market stream.

Read-only. Events arrive from ``client.subscribe(MarketSpec(...))`` (SDK 0.24.0), a
subscription handle that is an async iterator with an idempotent ``close()`` and a
``dropped`` counter (bounded queue, drop-oldest).

``MarketBookState`` holds the books and has no I/O, so every rule is unit-tested:

* a ``book`` event replaces the whole book; ``price_change`` SELL entries update ask
  levels (size 0 removes a level); BUY entries only advance the sequence;
* ``OrderBookSequence(epoch, value)``: value must be exactly previous + 1 inside one
  epoch; a skipped value, a new epoch or a missing sequence on a book that has one
  marks the book invalid and asks for a resubscribe (fresh snapshot);
* a ``best_bid_ask`` may arrive just before the ``price_change`` it belongs to: until the
  two agree there is no quote, and if they still disagree after a moment the market is
  resubscribed;
* a ``market_resolved`` event, dropped events or a lost connection invalidate the book;
* a quote is valid only while it was confirmed by an event or by a REST reconciliation
  no longer than ``max_age_seconds`` ago (default 15 s, the planner's own limit). A
  quiet market therefore needs periodic reconciliation, never a silent assumption.

Nothing here estimates a price: an invalid book yields no quote.
"""
from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Awaitable, Callable

from .private_market_data import _iso, to_plain

MAX_QUOTE_AGE_SECONDS = 15
DEFAULT_RECONNECT_DELAYS = (1.0, 2.0, 5.0, 10.0, 30.0)
SNAPSHOT_TIMEOUT_SECONDS = 10.0
# A market that worked at least this long is resubscribed almost at once.
STEADY_SECONDS = 10.0
QUICK_RESYNC_SECONDS = 0.2
FOLLOW_SECONDS = 0.1
RECONCILE_PARALLEL = 5
REPORT_SECONDS = 60.0
# How long a best ask may wait for the price change that explains it.
SETTLE_SECONDS = 0.5

LOGGER = logging.getLogger("uvicorn.error")  # the only logger whose INFO lines reach the journal


def _dec(value: Any) -> Decimal | None:
    if isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
        return number if number.is_finite() else None
    except (InvalidOperation, TypeError, ValueError):
        return None


def _levels(raw: Any) -> dict[Decimal, Decimal] | None:
    """Ask levels as price -> size, or None when any level is malformed."""
    if not isinstance(raw, (list, tuple)):
        return None
    levels: dict[Decimal, Decimal] = {}
    for level in raw:
        level = to_plain(level)
        price = _dec(level.get("price")) if isinstance(level, dict) else None
        size = _dec(level.get("size")) if isinstance(level, dict) else None
        if price is None or size is None or not Decimal("0") < price <= Decimal("1") or size < 0:
            return None
        if size > 0:
            levels[price] = size
    return levels


def _sequence(raw: Any) -> tuple[str, int] | None:
    raw = to_plain(raw)
    if not isinstance(raw, dict):
        return None
    value = raw.get("value")
    if isinstance(value, bool) or not isinstance(value, int) or raw.get("epoch") in (None, ""):
        return None
    return str(raw["epoch"]), value


class _Book:
    def __init__(self) -> None:
        self.asks: dict[Decimal, Decimal] = {}
        self.tick: Decimal | None = None
        self.sequence: tuple[str, int] | None = None
        self.confirmed_at: datetime | None = None
        self.invalid: str | None = "no_snapshot"
        self.expected_ask: Decimal | None = None  # announced, not yet explained by the levels
        self.waits = 0  # how many times a best ask had to wait
        self.settled = 0  # and how many of those were explained


class MarketBookState:
    def __init__(self, asset_ids: list[str] | None = None, *, max_age_seconds: int = MAX_QUOTE_AGE_SECONDS) -> None:
        self.max_age = timedelta(seconds=max_age_seconds)
        self._books: dict[str, _Book] = {}
        for asset_id in asset_ids or []:
            self.track(asset_id)

    # ------------------------------------------------------------------ tracking
    def track(self, asset_id: str) -> None:
        self._books.setdefault(str(asset_id), _Book())

    def untrack(self, asset_id: str) -> None:
        self._books.pop(str(asset_id), None)

    def tracked(self) -> list[str]:
        return sorted(self._books)

    def invalidate_all(self, reason: str) -> None:
        for book in self._books.values():
            book.invalid = reason
            book.sequence = None

    def invalidate(self, asset_id: str, reason: str) -> None:
        book = self._books.get(str(asset_id))
        if book is not None and book.invalid != "market_resolved":
            book.invalid, book.sequence = reason, None

    def book(self, asset_id: str) -> _Book | None:
        return self._books.get(str(asset_id))

    def reason(self, asset_id: str) -> str | None:
        """Why the book cannot be used; None while it can."""
        book = self._books.get(str(asset_id))
        return None if book is None else book.invalid

    def settling(self, asset_id: str) -> int | None:
        """The number of the current wait: a best ask was announced, the levels do not show it yet."""
        book = self._books.get(str(asset_id))
        return book.waits if book is not None and book.invalid is None and book.expected_ask is not None else None

    def settled(self) -> int:
        return sum(book.settled for book in self._books.values())

    def has_book(self, asset_id: str) -> bool:
        book = self._books.get(str(asset_id))
        return book is not None and book.invalid is None

    # ------------------------------------------------------------------ events
    def apply(self, event: Any, now: datetime) -> set[str]:
        """Apply one stream event; returns asset ids that need a fresh snapshot."""
        event = to_plain(event)
        if not isinstance(event, dict) or not isinstance(event.get("payload"), dict):
            return set()
        kind, payload = event.get("type"), event["payload"]
        if kind == "book":
            return self._on_book(payload, now)
        if kind == "price_change":
            return self._on_price_change(payload, now)
        if kind == "tick_size_change":
            book = self._books.get(str(payload.get("asset_id") or ""))
            tick = _dec(payload.get("new_tick_size"))
            if book is not None and tick is not None and Decimal("0") < tick < Decimal("1"):
                book.tick = tick
                book.confirmed_at = now
            return set()
        if kind == "best_bid_ask":
            return self._on_best_bid_ask(payload, now)
        if kind == "market_resolved":
            for asset_id in payload.get("asset_ids") or []:
                book = self._books.get(str(asset_id))
                if book is not None:
                    book.invalid = "market_resolved"
            return set()
        return set()

    def _on_book(self, payload: dict[str, Any], now: datetime) -> set[str]:
        asset_id = str(payload.get("asset_id") or "")
        book = self._books.get(asset_id)
        if book is None:
            return set()
        asks = _levels(payload.get("asks"))
        tick = _dec(payload.get("tick_size")) or book.tick
        if asks is None:
            book.invalid, book.sequence = "book_level_invalid", None
            return {asset_id}
        if tick is None or not Decimal("0") < tick < Decimal("1"):
            book.invalid, book.sequence = "tick_size_missing", None
            return {asset_id}
        book.asks, book.tick = asks, tick
        book.sequence = _sequence(payload.get("sequence"))
        book.confirmed_at, book.invalid, book.expected_ask = now, None, None
        return set()

    def _on_price_change(self, payload: dict[str, Any], now: datetime) -> set[str]:
        resync: set[str] = set()
        for change in payload.get("price_changes") or []:
            change = to_plain(change)
            if not isinstance(change, dict):
                continue
            asset_id = str(change.get("asset_id") or "")
            book = self._books.get(asset_id)
            if book is None:
                continue
            if book.invalid is not None:
                if book.invalid != "market_resolved":
                    resync.add(asset_id)
                continue
            incoming = _sequence(change.get("sequence"))
            if book.sequence is not None:
                if incoming is None or incoming[0] != book.sequence[0] or incoming[1] > book.sequence[1] + 1:
                    book.invalid, book.sequence = "sequence_gap", None
                    resync.add(asset_id)
                    continue
                if incoming[1] <= book.sequence[1]:
                    continue  # duplicate or stale
                book.sequence = incoming
            elif incoming is not None:
                book.sequence = incoming
            if str(change.get("side") or "").upper() == "SELL":
                price, size = _dec(change.get("price")), _dec(change.get("size"))
                if price is None or size is None or not Decimal("0") < price <= Decimal("1") or size < 0:
                    book.invalid, book.sequence = "price_change_invalid", None
                    resync.add(asset_id)
                    continue
                if size == 0:
                    book.asks.pop(price, None)
                else:
                    book.asks[price] = size
            book.confirmed_at = now
            if book.expected_ask is not None and book.asks and min(book.asks) == book.expected_ask:
                book.expected_ask = None
                book.settled += 1
        return resync

    def _on_best_bid_ask(self, payload: dict[str, Any], now: datetime) -> set[str]:
        asset_id = str(payload.get("asset_id") or "")
        book = self._books.get(asset_id)
        ask = _dec(payload.get("best_ask"))
        if book is None or book.invalid is not None or ask is None:
            return set()
        if not book.asks or min(book.asks) != ask:
            if book.expected_ask is None:
                book.waits += 1
            book.expected_ask = ask
            return set()
        if book.expected_ask is not None:
            book.expected_ask = None
            book.settled += 1
        book.confirmed_at = now
        return set()

    # ------------------------------------------------------------------ REST reconciliation
    def reconcile(self, asset_id: str, rest_book: dict[str, Any], now: datetime) -> bool:
        """Confirm a valid book against a REST book parsed by ``parse_order_book``.

        True when in sync (the quote is re-confirmed at ``now``). A mismatch
        invalidates the book. An already invalid book is never repaired from REST.
        """
        book = self._books.get(str(asset_id))
        if book is None or rest_book.get("depth_valid") is not True:
            return False
        asks = _levels(rest_book.get("asks"))
        tick = _dec(rest_book.get("tick_size"))
        if asks is None or tick is None:
            return False
        if book.invalid is not None:
            # An invalid book is only rebuilt from its own fresh stream snapshot: REST
            # data of unknown ordering must not be mixed with later stream updates.
            return False
        if book.expected_ask is not None:
            return False  # the levels are about to change; the next pass judges them
        if not book.asks or min(book.asks) != min(asks) or book.tick != tick:
            book.invalid, book.sequence = "rest_mismatch", None
            return False
        book.confirmed_at = now
        return True

    # ------------------------------------------------------------------ reading
    def snapshot(self, asset_id: str, now: datetime) -> dict[str, Any]:
        book = self._books.get(str(asset_id))
        empty = {"depth_valid": False, "tick_size": None, "best_ask": None, "asks": [],
                 "book_timestamp_utc": None}
        if book is None:
            return {"quote_valid": False, "quote_connection": None, "quote_confirmed_at_utc": None,
                    "reason": "asset_not_tracked", "book": empty}
        reason = book.invalid
        if reason is None and book.expected_ask is not None:
            reason = "best_ask_settling"
        if reason is None and not book.asks:
            reason = "no_asks"
        if reason is None and (book.confirmed_at is None or now - book.confirmed_at > self.max_age):
            reason = "quote_stale"
        levels = [{"price": str(price), "size": str(size)} for price, size in sorted(book.asks.items())]
        stamp = _iso(book.confirmed_at) if book.confirmed_at else None
        if reason is not None:
            return {"quote_valid": False, "quote_connection": None, "quote_confirmed_at_utc": None,
                    "reason": reason, "book": {**empty, "tick_size": str(book.tick) if book.tick else None,
                                               "asks": levels, "book_timestamp_utc": stamp}}
        return {"quote_valid": True, "quote_connection": "websocket", "quote_confirmed_at_utc": stamp,
                "reason": "ok",
                "book": {"depth_valid": True, "tick_size": str(book.tick), "best_ask": levels[0]["price"],
                         "asks": levels, "book_timestamp_utc": stamp}}


def with_stream_quote(market: dict[str, Any], state: MarketBookState, now: datetime) -> dict[str, Any]:
    """Overlay the live stream quote on a market from ``PrivateMarketData``.

    A valid stream quote replaces the REST one; otherwise the market is returned
    unchanged (its REST quote keeps its own timestamp and ages out on its own).
    """
    if not isinstance(market, dict) or market.get("status") != "matched":
        return market
    snap = state.snapshot(str(market.get("yes_asset_id") or ""), now)
    if snap["quote_valid"] is not True:
        return market
    return {**market, "quote_valid": True, "quote_connection": "websocket",
            "quote_confirmed_at_utc": snap["quote_confirmed_at_utc"], "book": snap["book"]}


# ---------------------------------------------------------------------- runner

def _default_spec_factory(asset_ids: list[str]) -> Any:
    """Build a MarketSpec; SDK 0.24.0 does not export it at the package top level."""
    import importlib
    for module_name in ("polymarket", "polymarket.streams", "polymarket.streams._specs"):
        try:
            spec_class = getattr(importlib.import_module(module_name), "MarketSpec", None)
        except ImportError:
            continue
        if spec_class is not None:
            return spec_class(asset_ids=list(asset_ids), custom_feature_enabled=True)
    raise ImportError("MarketSpec not found in the installed polymarket package")


class MarketStream:
    """Keeps one subscription PER MARKET alive, feeds ``MarketBookState`` and reconciles via REST.

    The SDK multiplexes every subscription onto one socket and Polymarket sends a full book
    whenever an outcome is added, so a gap, a mismatch or a lost handle in one market is
    repaired by resubscribing that market alone; the prices of the others never stop.
    Markets tracked or untracked in the state while running are followed without a restart.

    ``reconcile_book`` is an optional async callable ``asset_id -> parsed REST book``
    (same shape as ``parse_order_book``). It runs every ``reconcile_seconds`` for each
    tracked asset and is what confirms quiet markets inside the 15 s freshness limit.
    """

    def __init__(
        self,
        client: Any,
        state: MarketBookState,
        *,
        spec_factory: Callable[[list[str]], Any] | None = None,
        clock: Callable[[], datetime] | None = None,
        reconnect_delays: tuple[float, ...] = DEFAULT_RECONNECT_DELAYS,
        reconcile_book: Callable[[str], Awaitable[dict[str, Any]]] | None = None,
        reconcile_seconds: float = 8.0,
        on_update: Callable[[], Awaitable[Any]] | None = None,
        snapshot_timeout: float = SNAPSHOT_TIMEOUT_SECONDS,
        settle_timeout: float = SETTLE_SECONDS,
        name: str = "",
    ) -> None:
        self._client = client
        self._state = state
        self._spec_factory = spec_factory or _default_spec_factory
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._delays = reconnect_delays or (1.0,)
        self._reconcile_book = reconcile_book
        self._reconcile_seconds = reconcile_seconds
        self._on_update = on_update
        self._snapshot_timeout = snapshot_timeout
        self._settle_timeout = settle_timeout
        self._name = name
        self._open: set[str] = set()
        self._resync: dict[str, asyncio.Event] = {}
        self._reasons: Counter[str] = Counter()
        self.last_error: str | None = None
        self.reconnects = 0

    @property
    def connected(self) -> bool:
        """At least one market has a live subscription."""
        return bool(self._open)

    async def run(self, stop: asyncio.Event) -> None:
        reconciler = (asyncio.create_task(self._reconcile_loop(stop)) if self._reconcile_book else None)
        reporter = asyncio.create_task(self._report_loop(stop))
        markets: dict[str, tuple[object, asyncio.Task]] = {}
        try:
            while not stop.is_set():
                # A market untracked and tracked again has a new, empty book: it needs a new subscription.
                wanted = {asset: self._state.book(asset) for asset in self._state.tracked()}
                await self._end([markets.pop(asset)[1] for asset in list(markets)
                                 if markets[asset][0] is not wanted.get(asset) or markets[asset][1].done()])
                for asset, book in wanted.items():
                    if asset not in markets:
                        markets[asset] = (book, asyncio.create_task(self._follow(asset, stop)))
                await self._sleep(stop, FOLLOW_SECONDS)
        finally:
            await self._end([*(task for _, task in markets.values()), reporter, *([reconciler] if reconciler else [])])
            self._open.clear()
            self._state.invalidate_all(self.last_error or "stream_ended")

    @staticmethod
    async def _end(tasks: list[asyncio.Task]) -> None:
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _follow(self, asset_id: str, stop: asyncio.Event) -> None:
        """Keeps one market subscribed until it is untracked or the stream stops."""
        loop = asyncio.get_running_loop()
        attempt = 0
        while not stop.is_set():
            started = loop.time()
            delivered, reason = await self._session(asset_id)
            self._state.invalidate(asset_id, reason)
            if stop.is_set():
                return
            self.last_error = reason
            self.reconnects += 1
            self._reasons[reason] += 1
            attempt = 0 if delivered else attempt + 1
            delay = self._delays[min(attempt, len(self._delays) - 1)]
            if delivered and loop.time() - started >= STEADY_SECONDS:
                delay = min(delay, QUICK_RESYNC_SECONDS)  # it was working: only a fresh book is needed
            await self._sleep(stop, delay)

    async def _session(self, asset_id: str) -> tuple[bool, str]:
        """One subscription of one market: (delivered at least one event, why it ended)."""
        delivered = has_book = False
        reason = "stream_ended"
        handle = None
        resync = self._resync[asset_id] = asyncio.Event()
        guards: list[asyncio.Task] = []
        try:
            result = self._client.subscribe(self._spec_factory([asset_id]))
            handle = await result if inspect.isawaitable(result) else result
            self._open.add(asset_id)
            booked = asyncio.Event()
            guards = [asyncio.create_task(self._close_when(resync, handle)),
                      asyncio.create_task(self._close_without_book(booked, handle)),
                      asyncio.create_task(self._close_unsettled(asset_id, handle))]
            dropped = int(getattr(handle, "dropped", 0) or 0)
            async for event in handle:
                needs_book = self._state.apply(event, self._clock())
                delivered = True
                if not has_book and self._state.has_book(asset_id):
                    has_book = True
                    booked.set()
                if self._on_update is not None:
                    try:
                        await self._on_update()
                    except Exception as exc:  # a display failure must not drop the stream
                        self.last_error = f"update:{type(exc).__name__}"
                now_dropped = int(getattr(handle, "dropped", 0) or 0)
                if now_dropped > dropped:
                    reason = "events_dropped"
                    break
                # Changes that arrive before this subscription's own snapshot are simply skipped.
                if has_book and asset_id in needs_book:
                    reason = self._state.reason(asset_id) or "resync_requested"
                    break
            else:
                if resync.is_set():
                    reason = "rest_mismatch"
                elif not has_book:
                    reason = "no_snapshot"
                elif self._state.settling(asset_id) is not None:
                    reason = "best_ask_mismatch"
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # connection lost, rejected, timed out ...
            reason = type(exc).__name__
        finally:
            self._open.discard(asset_id)
            for guard in guards:
                guard.cancel()
            if handle is not None:
                with contextlib.suppress(Exception):
                    await handle.close()
        return delivered, reason

    @staticmethod
    async def _close_when(requested: asyncio.Event, handle: Any) -> None:
        await requested.wait()
        with contextlib.suppress(Exception):
            await handle.close()

    async def _close_without_book(self, booked: asyncio.Event, handle: Any) -> None:
        try:
            await asyncio.wait_for(booked.wait(), timeout=self._snapshot_timeout)
        except asyncio.TimeoutError:
            with contextlib.suppress(Exception):
                await handle.close()

    async def _close_unsettled(self, asset_id: str, handle: Any) -> None:
        loop = asyncio.get_running_loop()
        current, since = None, 0.0
        while True:
            await asyncio.sleep(self._settle_timeout / 5)
            wait = self._state.settling(asset_id)
            if wait != current:  # none, or a new one: every wait has its own time
                current, since = wait, loop.time()
            elif wait is None:
                continue
            elif loop.time() - since >= self._settle_timeout:
                with contextlib.suppress(Exception):
                    await handle.close()
                return

    async def _reconcile_loop(self, stop: asyncio.Event) -> None:
        assert self._reconcile_book is not None
        # A few at a time: one by one, a long list takes longer than the 15 s freshness limit.
        limit = asyncio.Semaphore(RECONCILE_PARALLEL)

        async def confirm(asset_id: str) -> None:
            async with limit:
                try:
                    rest_book = await self._reconcile_book(asset_id)
                    synced = self._state.reconcile(asset_id, rest_book, self._clock())
                    if not synced and self._state.reason(asset_id) == "rest_mismatch" and asset_id in self._resync:
                        self._resync[asset_id].set()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self.last_error = f"reconcile:{type(exc).__name__}"

        while not stop.is_set():
            await asyncio.gather(*(confirm(asset_id) for asset_id in self._state.tracked()))
            await self._sleep(stop, self._reconcile_seconds)

    async def _report_loop(self, stop: asyncio.Event) -> None:
        """One log line a minute, only when some market had to be resubscribed."""
        before = 0
        while not stop.is_set():
            await self._sleep(stop, REPORT_SECONDS)
            settled = self._state.settled()
            waited, before = max(0, settled - before), settled
            if not self._reasons:
                continue
            reasons, self._reasons = self._reasons, Counter()
            now, assets = self._clock(), self._state.tracked()
            ready = sum(self._state.snapshot(asset, now)["quote_valid"] is True for asset in assets)
            LOGGER.info("Live prices%s: %d resubscribed in the last minute (%s), %d price moves settled; %d of %d markets have a price",
                        f" [{self._name}]" if self._name else "", sum(reasons.values()),
                        ", ".join(f"{reason} {count}" for reason, count in reasons.most_common()), waited, ready, len(assets))

    @staticmethod
    async def _sleep(stop: asyncio.Event, seconds: float) -> None:
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=seconds)

"""One market's trouble must never stop the live prices of the others."""
import asyncio
import unittest
from datetime import datetime, timezone

from backend.app.market_stream import MarketBookState, MarketStream

T0 = datetime(2026, 12, 25, 15, 0, tzinfo=timezone.utc)


def book(asset, ask="0.95", value=1):
    return {"type": "book", "payload": {"asset_id": asset, "tick_size": "0.01", "bids": [],
                                        "asks": [{"price": ask, "size": "100"}],
                                        "sequence": {"epoch": "e", "value": value}}}


def change(asset, value):
    return {"type": "price_change", "payload": {"price_changes": [
        {"asset_id": asset, "side": "BUY", "price": "0.40", "size": "5", "sequence": {"epoch": "e", "value": value}}]}}


def best_ask(asset, ask):
    return {"type": "best_bid_ask", "payload": {"asset_id": asset, "best_ask": ask}}


class Handle:
    dropped = 0

    def __init__(self, asset):
        self.asset, self.queue, self.closed = asset, asyncio.Queue(), False

    def __aiter__(self):
        return self

    async def __anext__(self):
        event = await self.queue.get()
        if event is None:
            raise StopAsyncIteration
        return event

    async def close(self):
        self.closed = True
        self.queue.put_nowait(None)


class Venue:
    """Sends a full book for every new subscription, like the real one."""
    def __init__(self, silent=()):
        self.handles, self.silent = {}, set(silent)

    def subscribe(self, assets):
        asset, = assets  # one market per subscription
        handle = Handle(asset)
        self.handles.setdefault(asset, []).append(handle)
        if asset not in self.silent:
            handle.queue.put_nowait(book(asset, value=100 * len(self.handles[asset])))
        return handle


class IsolationTests(unittest.IsolatedAsyncioTestCase):
    async def start(self, assets, venue, **kwargs):
        self.state, self.stop = MarketBookState(assets), asyncio.Event()
        self.stream = MarketStream(venue, self.state, spec_factory=lambda ids: ids, clock=lambda: T0,
                                   reconnect_delays=(0.01,), **kwargs)
        self.task = asyncio.create_task(self.stream.run(self.stop))
        await asyncio.sleep(0.05)

    async def asyncTearDown(self):
        self.stop.set()
        await asyncio.wait_for(self.task, 2)
        self.assertFalse(self.stream.connected)

    def priced(self):
        return [asset for asset in self.state.tracked() if self.state.snapshot(asset, T0)["quote_valid"]]

    async def test_thirty_matches_a_gap_in_one_leaves_the_other_29_untouched(self):
        assets = [str(number) for number in range(30)]
        venue = Venue()
        await self.start(assets, venue)
        self.assertEqual(30, len(self.priced()))
        venue.handles["7"][0].queue.put_nowait(change("7", 109))
        await asyncio.sleep(0)
        for _ in range(20):
            await asyncio.sleep(0.005)
            self.assertGreaterEqual(len(self.priced()), 29)
        self.assertEqual(30, len(self.priced()))
        self.assertEqual({"7": 2}, {asset: len(items) for asset, items in venue.handles.items() if len(items) > 1})
        self.assertTrue(venue.handles["7"][0].closed)

    async def test_matches_join_and_leave_without_a_restart(self):
        venue = Venue()
        await self.start(["a", "b"], venue)
        self.state.untrack("a")
        self.state.track("c")
        await asyncio.sleep(0.25)
        self.assertEqual(["b", "c"], self.priced())
        self.assertTrue(venue.handles["a"][0].closed)
        self.assertEqual(1, len(venue.handles["b"]))
        self.assertFalse(venue.handles["b"][0].closed)

    async def test_a_market_that_returns_at_once_gets_a_new_book(self):
        venue = Venue()
        await self.start(["a"], venue)
        self.state.untrack("a")
        self.state.track("a")
        await asyncio.sleep(0.25)
        self.assertEqual(["a"], self.priced())
        self.assertEqual(2, len(venue.handles["a"]))

    async def test_a_price_that_arrives_in_two_messages_needs_no_new_subscription(self):
        venue = Venue()
        await self.start(["a", "b"], venue, settle_timeout=0.05)
        handle, = venue.handles["a"]
        handle.queue.put_nowait(best_ask("a", "0.88"))
        await asyncio.sleep(0.01)
        self.assertEqual(["b"], self.priced())  # never the old price while the new one is on its way
        handle.queue.put_nowait({"type": "price_change", "payload": {"price_changes": [
            {"asset_id": "a", "side": "SELL", "price": "0.88", "size": "5", "sequence": {"epoch": "e", "value": 101}}]}})
        await asyncio.sleep(0.15)
        self.assertEqual("0.88", self.state.snapshot("a", T0)["book"]["best_ask"])
        self.assertEqual(1, len(venue.handles["a"]))

    async def test_a_price_that_is_never_explained_renews_only_that_market(self):
        venue = Venue()
        await self.start(["a", "b"], venue, settle_timeout=0.05)
        venue.handles["a"][0].queue.put_nowait(best_ask("a", "0.88"))
        await asyncio.sleep(0.2)
        self.assertEqual((2, 1), (len(venue.handles["a"]), len(venue.handles["b"])))
        self.assertEqual(["a", "b"], self.priced())

    async def test_changes_before_the_first_book_are_skipped(self):
        venue = Venue(silent=["a"])
        await self.start(["a"], venue)
        handle, = venue.handles["a"]
        handle.queue.put_nowait(change("a", 5))
        await asyncio.sleep(0.02)
        self.assertEqual([], self.priced())
        handle.queue.put_nowait(book("a", value=6))
        await asyncio.sleep(0.02)
        self.assertEqual(["a"], self.priced())
        self.assertEqual(1, len(venue.handles["a"]))

    async def test_a_market_without_a_book_is_asked_again_and_blocks_nobody(self):
        venue = Venue(silent=["a"])
        await self.start(["a", "b"], venue, snapshot_timeout=0.05)
        await asyncio.sleep(0.2)
        self.assertGreater(len(venue.handles["a"]), 1)
        self.assertEqual(1, len(venue.handles["b"]))
        self.assertEqual(["b"], self.priced())

    async def test_a_rest_mismatch_renews_only_that_market(self):
        async def rest(asset):
            wrong = asset == "a" and len(venue.handles["a"]) == 1
            return {"depth_valid": True, "tick_size": "0.01", "asks": [{"price": "0.90" if wrong else "0.95", "size": "1"}]}
        venue = Venue()
        await self.start(["a", "b"], venue, reconcile_book=rest, reconcile_seconds=0.02)
        await asyncio.sleep(0.1)
        self.assertEqual(["a", "b"], self.priced())
        self.assertEqual((2, 1), (len(venue.handles["a"]), len(venue.handles["b"])))

    async def test_a_long_list_is_reconfirmed_well_inside_the_freshness_limit(self):
        running, peak, calls = 0, 0, []

        async def rest(asset):
            nonlocal running, peak
            running, peak = running + 1, max(peak, running + 1)
            await asyncio.sleep(0.01)
            running -= 1
            calls.append(asset)
            return {"depth_valid": True, "tick_size": "0.01", "asks": [{"price": "0.95", "size": "1"}]}
        await self.start([str(number) for number in range(50)], Venue(), reconcile_book=rest, reconcile_seconds=5)
        await asyncio.sleep(0.2)
        self.assertEqual(50, len(set(calls)))
        self.assertEqual(5, peak)


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from backend.app.live_trading import plan_limit_entry
from backend.app.market_stream import MarketBookState, MarketStream, with_stream_quote
from backend.app.paper import evaluate_entry_candidate
from backend.app.private_market_data import PrivateMarketData
from backend.tests.test_private_market_data import FakeClient, event, match, order_book

T0 = datetime(2026, 12, 19, 20, 0, tzinfo=timezone.utc)
ASSET = "tok-over"


def seq(value: int, epoch: str = "ep1") -> dict:
    return {"epoch": epoch, "value": value}


def book_event(asks=None, tick="0.001", sequence=None, asset=ASSET) -> dict:
    return {"type": "book", "payload": {
        "asset_id": asset, "market": "0xcond", "condition_id": "0xcond",
        "bids": [{"price": "0.80", "size": "100"}],
        "asks": asks if asks is not None else [{"price": "0.84", "size": "900"}, {"price": "0.83", "size": "500"}],
        "tick_size": tick, "sequence": sequence}}


def change(price, size, side="SELL", sequence=None, asset=ASSET) -> dict:
    return {"type": "price_change", "payload": {"price_changes": [
        {"asset_id": asset, "price": price, "size": size, "side": side, "sequence": sequence}]}}


def fresh_state(**kwargs) -> MarketBookState:
    state = MarketBookState([ASSET], **kwargs)
    state.apply(book_event(sequence=seq(10)), T0)
    return state


class BookRulesTests(unittest.TestCase):
    def test_book_snapshot_gives_a_websocket_quote_with_min_ask(self):
        snap = fresh_state().snapshot(ASSET, T0)
        self.assertTrue(snap["quote_valid"])
        self.assertEqual(snap["quote_connection"], "websocket")
        self.assertEqual(snap["book"]["best_ask"], "0.83")
        self.assertEqual(snap["book"]["tick_size"], "0.001")
        self.assertEqual(snap["quote_confirmed_at_utc"], "2026-12-19T20:00:00Z")

    def test_no_snapshot_means_no_quote(self):
        snap = MarketBookState([ASSET]).snapshot(ASSET, T0)
        self.assertFalse(snap["quote_valid"])
        self.assertEqual(snap["reason"], "no_snapshot")
        self.assertIsNone(snap["book"]["best_ask"])
        self.assertEqual(MarketBookState().snapshot("x", T0)["reason"], "asset_not_tracked")

    def test_sell_changes_update_levels_and_zero_size_removes_them(self):
        state = fresh_state()
        state.apply(change("0.82", "40", sequence=seq(11)), T0)
        self.assertEqual(state.snapshot(ASSET, T0)["book"]["best_ask"], "0.82")
        state.apply(change("0.82", "0", sequence=seq(12)), T0)
        self.assertEqual(state.snapshot(ASSET, T0)["book"]["best_ask"], "0.83")
        state.apply(change("0.83", "0", sequence=seq(13)), T0)
        self.assertEqual(state.snapshot(ASSET, T0)["book"]["best_ask"], "0.84")

    def test_buy_changes_advance_the_sequence_but_not_the_asks(self):
        state = fresh_state()
        state.apply(change("0.70", "10", side="BUY", sequence=seq(11)), T0)
        self.assertEqual(state.snapshot(ASSET, T0)["book"]["best_ask"], "0.83")
        self.assertEqual(state.apply(change("0.82", "5", sequence=seq(12)), T0), set())

    def test_skipped_sequence_invalidates_and_requests_a_resync(self):
        state = fresh_state()
        self.assertEqual(state.apply(change("0.82", "40", sequence=seq(12)), T0), {ASSET})
        snap = state.snapshot(ASSET, T0)
        self.assertFalse(snap["quote_valid"])
        self.assertEqual(snap["reason"], "sequence_gap")

    def test_new_epoch_or_missing_sequence_is_a_gap(self):
        state = fresh_state()
        self.assertEqual(state.apply(change("0.82", "40", sequence=seq(11, "ep2")), T0), {ASSET})
        state = fresh_state()
        self.assertEqual(state.apply(change("0.82", "40", sequence=None), T0), {ASSET})

    def test_duplicate_or_stale_update_is_ignored(self):
        state = fresh_state()
        state.apply(change("0.82", "40", sequence=seq(11)), T0)
        state.apply(change("0.50", "40", sequence=seq(11)), T0)
        state.apply(change("0.50", "40", sequence=seq(9)), T0)
        self.assertEqual(state.snapshot(ASSET, T0)["book"]["best_ask"], "0.82")

    def test_book_without_sequence_starts_checking_from_the_first_one_that_has_it(self):
        state = MarketBookState([ASSET])
        state.apply(book_event(sequence=None), T0)
        state.apply(change("0.82", "40", sequence=seq(5)), T0)
        self.assertEqual(state.apply(change("0.81", "40", sequence=seq(7)), T0), {ASSET})

    def test_changes_on_an_invalid_book_are_not_applied(self):
        state = MarketBookState([ASSET])
        self.assertEqual(state.apply(change("0.82", "40", sequence=seq(1)), T0), {ASSET})
        self.assertFalse(state.snapshot(ASSET, T0)["quote_valid"])

    def test_stale_quote_after_the_freshness_limit(self):
        state = fresh_state()
        self.assertTrue(state.snapshot(ASSET, T0 + timedelta(seconds=15))["quote_valid"])
        snap = state.snapshot(ASSET, T0 + timedelta(seconds=16))
        self.assertFalse(snap["quote_valid"])
        self.assertEqual(snap["reason"], "quote_stale")

    def test_missing_tick_size_or_bad_levels_block_the_book(self):
        state = MarketBookState([ASSET])
        self.assertEqual(state.apply(book_event(tick=None), T0), {ASSET})
        self.assertEqual(state.snapshot(ASSET, T0)["reason"], "tick_size_missing")
        self.assertEqual(state.apply(book_event(asks=[{"price": "1.5", "size": "5"}]), T0), {ASSET})
        self.assertEqual(state.snapshot(ASSET, T0)["reason"], "book_level_invalid")

    def test_empty_asks_means_no_quote(self):
        state = MarketBookState([ASSET])
        state.apply(book_event(asks=[]), T0)
        self.assertEqual(state.snapshot(ASSET, T0)["reason"], "no_asks")

    def test_tick_size_change_is_applied(self):
        state = fresh_state()
        state.apply({"type": "tick_size_change", "payload": {"asset_id": ASSET, "new_tick_size": "0.01"}}, T0)
        self.assertEqual(state.snapshot(ASSET, T0)["book"]["tick_size"], "0.01")

    def test_best_bid_ask_must_agree_with_the_book(self):
        state = fresh_state()
        ok = {"type": "best_bid_ask", "payload": {"asset_id": ASSET, "best_ask": "0.83"}}
        self.assertEqual(state.apply(ok, T0 + timedelta(seconds=10)), set())
        self.assertTrue(state.snapshot(ASSET, T0 + timedelta(seconds=20))["quote_valid"])
        bad = {"type": "best_bid_ask", "payload": {"asset_id": ASSET, "best_ask": "0.80"}}
        self.assertEqual(state.apply(bad, T0), set())
        # No quote until the levels explain the announced price ...
        self.assertEqual(state.snapshot(ASSET, T0)["reason"], "best_ask_settling")
        state.apply(change("0.82", "5", sequence=seq(11)), T0)
        self.assertFalse(state.snapshot(ASSET, T0)["quote_valid"])
        # ... and the right one as soon as they do.
        state.apply(change("0.80", "5", sequence=seq(12)), T0)
        snap = state.snapshot(ASSET, T0)
        self.assertTrue(snap["quote_valid"])
        self.assertEqual(snap["book"]["best_ask"], "0.80")

    def test_rest_does_not_judge_a_book_that_is_about_to_change(self):
        state = fresh_state()
        state.apply({"type": "best_bid_ask", "payload": {"asset_id": ASSET, "best_ask": "0.80"}}, T0)
        rest = {"depth_valid": True, "tick_size": "0.001", "asks": [{"price": "0.80", "size": "5"}]}
        self.assertFalse(state.reconcile(ASSET, rest, T0))
        self.assertEqual(state.snapshot(ASSET, T0)["reason"], "best_ask_settling")

    def test_resolved_market_is_permanently_invalid(self):
        state = fresh_state()
        state.apply({"type": "market_resolved", "payload": {"asset_ids": [ASSET]}}, T0)
        self.assertEqual(state.snapshot(ASSET, T0)["reason"], "market_resolved")
        self.assertEqual(state.apply(change("0.8", "1", sequence=seq(11)), T0), set())

    def test_untracked_assets_and_unknown_events_are_ignored(self):
        state = fresh_state()
        self.assertEqual(state.apply(book_event(asset="other"), T0), set())
        self.assertEqual(state.apply({"type": "new_market", "payload": {}}, T0), set())
        self.assertEqual(state.apply("junk", T0), set())
        self.assertEqual(state.tracked(), [ASSET])


class ReconcileTests(unittest.TestCase):
    REST = {"depth_valid": True, "tick_size": "0.001",
            "asks": [{"price": "0.83", "size": "500"}, {"price": "0.84", "size": "900"}]}

    def test_matching_rest_book_reconfirms_a_quiet_market(self):
        state = fresh_state()
        later = T0 + timedelta(seconds=10)
        self.assertTrue(state.reconcile(ASSET, self.REST, later))
        self.assertTrue(state.snapshot(ASSET, later + timedelta(seconds=14))["quote_valid"])

    def test_mismatch_invalidates(self):
        state = fresh_state()
        rest = {**self.REST, "asks": [{"price": "0.80", "size": "500"}]}
        self.assertFalse(state.reconcile(ASSET, rest, T0))
        self.assertEqual(state.snapshot(ASSET, T0)["reason"], "rest_mismatch")

    def test_invalid_book_is_never_repaired_from_rest(self):
        state = MarketBookState([ASSET])
        self.assertFalse(state.reconcile(ASSET, self.REST, T0))
        self.assertFalse(state.snapshot(ASSET, T0)["quote_valid"])
        self.assertFalse(state.reconcile(ASSET, {"depth_valid": False}, T0))


class PlannerIntegrationTests(unittest.TestCase):
    def test_stream_quote_replaces_rest_and_feeds_the_existing_rules(self):
        market = asyncio.run(PrivateMarketData(FakeClient(), clock=lambda: T0).resolve_market(match(), [event()]))
        state = MarketBookState([market["yes_asset_id"]])
        state.apply(book_event(asks=[{"price": "0.80", "size": "400"}], sequence=seq(1)), T0)
        merged = with_stream_quote(market, state, T0)
        self.assertEqual(merged["quote_connection"], "websocket")
        self.assertEqual(merged["book"]["best_ask"], "0.80")
        self.assertTrue(evaluate_entry_candidate(match(), merged, T0).eligible)
        merged["book"]["min_order_size"] = "5"   # from the market read in full, as the LIVE worker does
        plan = plan_limit_entry({**match(), "lambda_total": 3.1}, merged,
                               {"stake_mode": "fixed", "stake_amount_usdc": 100, "buy_steps_x100": [8500] * 6, "exclude_minute": 70, "min_minute": 15},
                               Decimal("500"), T0)
        self.assertTrue(plan.decision.eligible)

    def test_invalid_stream_leaves_the_rest_market_unchanged_and_stale_stream_blocks_entry(self):
        market = asyncio.run(PrivateMarketData(FakeClient(), clock=lambda: T0).resolve_market(match(), [event()]))
        state = MarketBookState([market["yes_asset_id"]])
        self.assertIs(with_stream_quote(market, state, T0), market)
        state.apply(book_event(sequence=seq(1)), T0)
        state.apply(change("0.82", "1", sequence=seq(5)), T0)  # gap -> invalid
        self.assertIs(with_stream_quote(market, state, T0), market)
        late = T0 + timedelta(seconds=40)
        self.assertFalse(evaluate_entry_candidate(match(), market, late).eligible)


class FakeHandle:
    def __init__(self, events, *, fail_with=None, hold_open=False, dropped=0):
        self._events, self._fail, self._hold = list(events), fail_with, hold_open
        self.dropped = dropped
        self.closed = asyncio.Event()

    def __aiter__(self):
        return self

    async def __anext__(self):
        while True:
            if self._events:
                return self._events.pop(0)
            if self._fail is not None:
                raise self._fail
            if not self._hold or self.closed.is_set():
                raise StopAsyncIteration
            await asyncio.sleep(0.01)

    async def close(self):
        self.closed.set()


class FakeStreamClient:
    def __init__(self, sessions):
        self.sessions, self.specs = list(sessions), []

    def subscribe(self, spec):
        self.specs.append(spec)
        return self.sessions.pop(0) if self.sessions else FakeHandle([], hold_open=True)

    def __getattr__(self, name):
        if name in {"create_market_order", "post_order", "cancel_wallet_orders", "redeem_positions"}:
            raise AssertionError(f"order method {name} must never be reached")
        raise AttributeError(name)


class RunnerTests(unittest.TestCase):
    def run_stream(self, client, state, *, seconds=0.3, **kwargs):
        """Returns (stream, snapshot taken while running, before stop)."""
        async def go():
            stop = asyncio.Event()
            stream = MarketStream(client, state, spec_factory=lambda ids: {"asset_ids": ids},
                                  clock=lambda: T0, reconnect_delays=(0.0,), **kwargs)
            task = asyncio.create_task(stream.run(stop))
            await asyncio.sleep(seconds)
            live = state.snapshot(ASSET, T0)
            stop.set()
            await asyncio.wait_for(task, timeout=2)
            return stream, live
        return asyncio.run(go())

    def test_events_flow_into_the_state_and_the_subscription_uses_the_tracked_assets(self):
        state = MarketBookState([ASSET])
        client = FakeStreamClient([FakeHandle([book_event(sequence=seq(1))], hold_open=True)])
        stream, live = self.run_stream(client, state)
        self.assertEqual(client.specs[0], {"asset_ids": [ASSET]})
        self.assertTrue(live["quote_valid"])
        self.assertEqual(live["book"]["best_ask"], "0.83")
        self.assertEqual(stream.reconnects, 0)  # a requested stop is not a reconnect

    def test_connection_loss_invalidates_then_resubscribes(self):
        state = MarketBookState([ASSET])
        client = FakeStreamClient([
            FakeHandle([book_event(sequence=seq(1))], fail_with=ConnectionError("lost")),
            FakeHandle([book_event(asks=[{"price": "0.79", "size": "50"}], sequence=seq(1, "ep2"))], hold_open=True),
        ])
        stream, live = self.run_stream(client, state)
        self.assertGreaterEqual(len(client.specs), 2)
        self.assertTrue(live["quote_valid"])
        self.assertEqual(live["book"]["best_ask"], "0.79")
        self.assertGreaterEqual(stream.reconnects, 1)

    def test_a_gap_forces_a_resubscribe_to_get_a_fresh_snapshot(self):
        state = MarketBookState([ASSET])
        client = FakeStreamClient([
            FakeHandle([book_event(sequence=seq(1)), change("0.82", "5", sequence=seq(9))], hold_open=True),
            FakeHandle([book_event(asks=[{"price": "0.78", "size": "10"}], sequence=seq(20))], hold_open=True),
        ])
        _, live = self.run_stream(client, state)
        self.assertGreaterEqual(len(client.specs), 2)
        self.assertTrue(live["quote_valid"])
        self.assertEqual(live["book"]["best_ask"], "0.78")

    def test_dropped_events_force_a_resubscribe(self):
        state = MarketBookState([ASSET])
        first = FakeHandle([book_event(sequence=seq(1))], hold_open=True)
        client = FakeStreamClient([first])

        async def go():
            stop = asyncio.Event()
            stream = MarketStream(client, state, spec_factory=lambda ids: ids, clock=lambda: T0,
                                  reconnect_delays=(0.0,))
            task = asyncio.create_task(stream.run(stop))
            await asyncio.sleep(0.1)
            first.dropped = 3
            first._events.append(change("0.82", "5", sequence=seq(2)))
            await asyncio.sleep(0.3)
            stop.set()
            await asyncio.wait_for(task, timeout=2)
            return stream
        stream = asyncio.run(go())
        self.assertGreaterEqual(len(client.specs), 2)
        self.assertGreaterEqual(stream.reconnects, 1)

    def test_stopping_closes_the_handle_and_never_leaves_a_valid_quote(self):
        state = MarketBookState([ASSET])
        handle = FakeHandle([book_event(sequence=seq(1))], hold_open=True)
        self.run_stream(FakeStreamClient([handle]), state)
        self.assertTrue(handle.closed.is_set())
        self.assertFalse(state.snapshot(ASSET, T0)["quote_valid"])

    def test_reconcile_loop_reconfirms_without_events(self):
        state = MarketBookState([ASSET])
        calls = []

        async def rest(asset_id):
            calls.append(asset_id)
            return {"depth_valid": True, "tick_size": "0.001",
                    "asks": [{"price": "0.83", "size": "500"}, {"price": "0.84", "size": "900"}]}
        client = FakeStreamClient([FakeHandle([book_event(sequence=seq(1))], hold_open=True)])
        self.run_stream(client, state, reconcile_book=rest, reconcile_seconds=0.05, seconds=0.3)
        self.assertGreaterEqual(len(calls), 2)


    def test_rest_mismatch_forces_resubscribe_and_fresh_snapshot(self):
        state = MarketBookState([ASSET])
        mismatch_sent = False

        async def rest(asset_id):
            nonlocal mismatch_sent
            current = state.snapshot(asset_id, T0)
            if current["quote_valid"] and not mismatch_sent:
                mismatch_sent = True
                ask = "0.80"
            else:
                ask = "0.79"
            return {"depth_valid": True, "tick_size": "0.001",
                    "asks": [{"price": ask, "size": "500"}]}

        client = FakeStreamClient([
            FakeHandle([book_event(sequence=seq(1))], hold_open=True),
            FakeHandle([book_event(asks=[{"price": "0.79", "size": "50"}],
                                   sequence=seq(1, "ep2"))], hold_open=True),
        ])
        stream, live = self.run_stream(client, state, reconcile_book=rest,
                                       reconcile_seconds=0.05, seconds=0.3)
        self.assertTrue(mismatch_sent)
        self.assertGreaterEqual(len(client.specs), 2)
        self.assertTrue(live["quote_valid"])
        self.assertEqual(live["book"]["best_ask"], "0.79")


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import asyncio
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from backend.app.paper import evaluate_entry_candidate, match_max_age
from backend.app.score_feed import ScoreFeed, total_goals
from backend.tests import test_live_worker_market_data as base_tests
from backend.tests.test_live_worker_market_data import FakeMarketData, matched_market

SLUG = "enl-wok-yeo-2026-12-28"


def playing(**extra):
    return {"polymarket_slug": SLUG, "status": "live", "status_short": "1H", **extra}


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


class ScoreFeedTests(unittest.IsolatedAsyncioTestCase):
    def feed(self, matches=None, event=None):
        self.clock, self.reads = Clock(), []

        async def read(slug):
            self.reads.append(slug)
            if isinstance(event, Exception):
                raise event
            return event or {}

        feed = ScoreFeed(lambda: matches if matches is not None else [playing()], read_event=read, clock=self.clock)
        feed.refresh_slugs()
        return feed

    def test_score_text(self):
        self.assertEqual([0, 3, None, None, None], [total_goals(x) for x in ("0-0", "2-1", None, "", "000-000|2-0|Bo3")])

    def test_goal_blocks_at_once_and_a_cancelled_goal_frees_the_match(self):
        feed = self.feed()
        self.assertEqual("pong", feed.on_frame("ping"))
        self.assertIsNone(feed.blocker(playing()))
        feed.on_frame(json.dumps({"slug": SLUG, "live": True, "score": "1-0"}))
        self.assertEqual("score_not_0_0", feed.blocker(playing()))
        feed.on_frame(json.dumps({"slug": SLUG, "live": True, "score": "0-0"}))
        self.assertIsNone(feed.blocker(playing()))
        feed.on_frame(json.dumps({"slug": SLUG, "live": False, "ended": True, "score": "0-0"}))
        self.assertEqual("score_not_0_0", feed.blocker(playing()))

    def test_silent_channel_blocks_only_the_temporary_source(self):
        feed = self.feed()
        goal_api = playing(live_source="goal-api")
        self.assertEqual("score_channel_down", feed.blocker(goal_api))
        feed.on_frame("ping")
        self.assertIsNone(feed.blocker(goal_api))
        self.clock.now += 13
        self.assertEqual("score_channel_down", feed.blocker(goal_api))
        self.assertIsNone(feed.blocker(playing()))

    def test_other_events_and_bad_frames_are_ignored(self):
        feed = self.feed()
        for frame in ("{", "[]", b"\xff", json.dumps({"slug": "nfl-a-b-2026-12-28", "score": "7-0"})):
            self.assertIsNone(feed.on_frame(frame))
        self.assertIsNone(feed.blocker(playing()))

    async def test_public_event_covers_a_missed_goal_once_a_minute(self):
        feed = self.feed(event={"slug": SLUG, "live": True, "score": "0-1"})
        await feed.read_events()
        await feed.read_events()
        self.assertEqual([SLUG], self.reads)
        self.assertEqual("score_not_0_0", feed.blocker(playing()))
        self.clock.now += 61
        await feed.read_events()
        self.assertEqual(2, len(self.reads))

    async def test_no_score_at_polymarket_leaves_the_decision_to_alohascan(self):
        feed = self.feed(event={"slug": SLUG, "score": None})
        await feed.read_events()
        feed.on_frame("ping")
        self.assertIsNone(feed.blocker(playing(live_source="goal-api")))
        broken = self.feed(event=RuntimeError("down"))
        await broken.read_events()
        self.assertIsNone(broken.blocker(playing()))

    async def test_connects_answers_pings_and_reconnects(self):
        feed, sent, opened = self.feed(), [], []

        class Socket:
            async def __aenter__(self):
                opened.append(1)
                self.frames = ["ping", json.dumps({"slug": SLUG, "score": "1-0"})]
                return self

            async def __aexit__(self, *_):
                return False

            async def ping(self):
                answered = asyncio.get_running_loop().create_future()
                answered.set_result(0.01)
                return answered

            async def recv(self):
                if self.frames:
                    return self.frames.pop(0)
                if len(opened) == 1:
                    raise ConnectionError("closed")
                await asyncio.sleep(60)

            async def send(self, text):
                sent.append(text)

        feed._connect = Socket
        task = asyncio.create_task(feed.run())
        await asyncio.sleep(1.4)
        self.assertEqual((2, ["pong", "pong"]), (len(opened), sent))
        self.assertTrue(feed.alive())
        self.assertEqual("score_not_0_0", feed.blocker(playing()))
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

    async def run_quiet(self, answers):
        """A connection that says nothing by itself; the first ``answers`` questions are answered."""
        opened, asked = [], []

        class Quiet:
            async def __aenter__(self):
                opened.append(1)
                return self

            async def __aexit__(self, *_):
                return False

            async def ping(self):
                asked.append(1)
                answered = asyncio.get_running_loop().create_future()
                if len(asked) <= answers:
                    answered.set_result(0.01)
                return answered

            async def recv(self):
                await asyncio.sleep(60)

        feed = ScoreFeed(lambda: [playing()], connect=Quiet, read_event=self.no_event)
        feed.refresh_slugs()
        with patch("backend.app.score_feed.ALIVE_SECONDS", 0.12), patch("backend.app.score_feed.ASK_SECONDS", 0.05):
            task = asyncio.create_task(feed._listen())
            await asyncio.sleep(0.6)
            result = len(opened), feed.alive()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        return (*result, len(asked))

    async def no_event(self, _slug):
        return {}

    async def test_a_quiet_connection_that_answers_stays_open(self):
        opened, alive, asked = await self.run_quiet(1000)
        self.assertEqual((1, True), (opened, alive))
        self.assertGreater(asked, 5)

    async def test_a_connection_that_stops_answering_counts_as_down(self):
        opened, alive, _asked = await self.run_quiet(2)
        self.assertEqual((1, False), (opened, alive))  # reconnects after a second

    def test_a_goal_is_told_once_at_once(self):
        told, feed = [], self.feed()
        feed.on_goal = lambda: told.append(1)
        for score, count in (("0-0", 0), ("1-0", 1), ("2-0", 1), ("0-0", 1), ("0-1", 2)):
            feed.on_frame(json.dumps({"slug": SLUG, "live": True, "score": score}))
            self.assertEqual(count, len(told), score)

    def test_match_that_stopped_playing_is_forgotten(self):
        matches = [playing()]
        feed = self.feed(matches)
        feed.on_frame(json.dumps({"slug": SLUG, "score": "1-0"}))
        matches[0] = {**matches[0], "status": "finished", "status_short": "FT"}
        feed.refresh_slugs()
        self.assertEqual({}, feed._state)


class AgeTests(unittest.TestCase):
    def reason(self, age, **extra):
        now = datetime.now(timezone.utc)
        match = {"source_match_id": "7", "source": {"fixture_id": 7}, "kickoff_utc": now.isoformat(),
                 "status": "live", "status_short": "1H", "minute": 10, "score": {"home": 0, "away": 0},
                 "cards": {"home_red": 0, "away_red": 0},
                 "updated_at_utc": (now - timedelta(seconds=age)).isoformat(), **extra}
        return evaluate_entry_candidate(match, None, now).reason

    def test_usual_source_keeps_ten_seconds(self):
        self.assertEqual("market_data_missing", self.reason(9))
        self.assertEqual("match_data_stale_or_unsynchronized", self.reason(12))

    def test_temporary_source_is_allowed_a_minute(self):
        goal = {"live_source": "goal-api"}
        self.assertEqual("market_data_missing", self.reason(80, **goal))
        self.assertEqual("match_data_stale_or_unsynchronized", self.reason(95, **goal))
        self.assertEqual("market_data_missing", self.reason(140, status="half_time", status_short="HT", **goal))
        self.assertEqual("red_card_present", self.reason(5, cards={"home_red": 1, "away_red": 0}, **goal))
        self.assertEqual(10, match_max_age({}))

    def test_unknown_red_cards_are_not_zero(self):
        self.assertEqual("red_card_data_missing", self.reason(5, live_source="goal-api-no-cards"))


class WorkerScoreTests(base_tests.WorkerMarketDataTests):
    async def test_goal_on_polymarket_stops_the_buy_before_and_during_the_price_read(self):
        answers = iter([None, "score_not_0_0"])
        engine = self.engine(FakeMarketData({"1001": matched_market(self.stamp, ask="0.86")}),
                             market_stream_factory=self.stream_factory("0.86"), execution_enabled=True,
                             score_blocker=lambda match: next(answers))
        await engine._maybe_buy(self.sdk, self.now, self.stamp)
        self.assertEqual("score_not_0_0", engine.last_entry_decisions["1001"]["reason"])
        self.assertEqual([], self.sdk.post_calls)
        data = FakeMarketData()
        first = self.engine(data, score_blocker=lambda match: "score_channel_down")
        await first._maybe_buy(self.sdk, self.now, self.stamp)
        self.assertEqual("score_channel_down", first.last_entry_decisions["1001"]["reason"])
        self.assertEqual([], data.calls)

    async def test_goal_on_polymarket_pulls_a_waiting_buy(self):
        engine = self.engine(FakeMarketData(), score_blocker=lambda match: "score_not_0_0")
        self.assertEqual("goal", engine._buy_cancel_reason({"match_id": "1001"}, self.now))
        quiet = self.engine(FakeMarketData(), score_blocker=lambda match: "score_channel_down")
        self.assertIsNone(quiet._buy_cancel_reason({"match_id": "1001"}, self.now))


if __name__ == "__main__":
    unittest.main()

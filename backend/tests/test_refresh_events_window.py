from __future__ import annotations

import asyncio
import unittest
from datetime import datetime, timedelta, timezone

from backend.app.private_market_data import DEFAULT_EVENT_FILTERS, PrivateMarketData

NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)


def refresh(filters, clock):
    seen = {}

    class Client:
        async def list_events(self, **kw):
            seen.clear()
            seen.update(kw)
            return []

    asyncio.run(PrivateMarketData(Client(), event_filters=filters, clock=clock).refresh_events())
    return seen


class RefreshEventsWindowTests(unittest.TestCase):
    def test_default_filters_get_window_and_page_size(self):
        seen = refresh(dict(DEFAULT_EVENT_FILTERS), lambda: NOW)
        self.assertEqual(seen, {"tag_ids": 100350, "closed": False, "page_size": 100, "start_time_min": "2026-12-20T09:00:00+00:00", "start_time_max": "2026-12-23T12:00:00+00:00"})

    def test_explicit_filters_win_over_window(self):
        seen = refresh({"tag_ids": 1, "page_size": 10, "start_time_min": "2026-01-01T00:00:00+00:00"}, lambda: NOW)
        self.assertEqual(seen["page_size"], 10)
        self.assertEqual(seen["start_time_min"], "2026-01-01T00:00:00+00:00")
        self.assertEqual(seen["start_time_max"], "2026-12-23T12:00:00+00:00")

    def test_window_follows_the_clock_on_every_refresh(self):
        later = NOW + timedelta(hours=6)
        seen = refresh(dict(DEFAULT_EVENT_FILTERS), lambda: later)
        self.assertEqual(seen["start_time_min"], "2026-12-20T15:00:00+00:00")
        self.assertEqual(seen["start_time_max"], "2026-12-23T18:00:00+00:00")


if __name__ == "__main__":
    unittest.main()

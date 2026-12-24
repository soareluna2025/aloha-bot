import unittest
from datetime import datetime, timezone

from backend.app.private_market_data import DEFAULT_EVENT_FILTERS, _with_event_window

NOW = datetime(2026, 12, 20, 3, 0, tzinfo=timezone.utc)


class EventWindow(unittest.TestCase):
    def test_window_added_to_default_filters(self):
        out = _with_event_window(DEFAULT_EVENT_FILTERS, NOW)
        self.assertEqual(out["start_time_min"], "2026-12-20T00:00:00+00:00")
        self.assertEqual(out["start_time_max"], "2026-12-23T03:00:00+00:00")
        self.assertEqual(out["page_size"], 100)
        self.assertEqual(out["tag_ids"], 100350)
        self.assertIs(out["closed"], False)

    def test_explicit_filters_win(self):
        out = _with_event_window({"start_time_min": "X", "page_size": 50}, NOW)
        self.assertEqual(out["start_time_min"], "X")
        self.assertEqual(out["page_size"], 50)
        self.assertEqual(out["start_time_max"], "2026-12-23T03:00:00+00:00")

    def test_input_filters_not_mutated(self):
        filters = dict(DEFAULT_EVENT_FILTERS)
        _with_event_window(filters, NOW)
        self.assertEqual(filters, {"tag_ids": 100350, "closed": False})

    def test_default_filters_unchanged(self):
        self.assertEqual(DEFAULT_EVENT_FILTERS, {"tag_ids": 100350, "closed": False})


if __name__ == "__main__":
    unittest.main()

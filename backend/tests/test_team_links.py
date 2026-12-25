"""English spellings of Azerbaijani/Turkish names, and linking names from a Telegram message."""
import asyncio
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from backend.app import market_prices, team_links
from backend.app.db import Database
from backend.app.private_market_data import find_event_for_match, same_time_candidates, spellings
from backend.app.team_aliases import AliasStore
from backend.app.telegram import TelegramRequestError, TelegramService

KICKOFF = "2026-12-25T10:00:00Z"
NOW = datetime(2026, 12, 25, 2, 0, tzinfo=timezone.utc)


def match(home, away, source_id="7"):
    return {"source_match_id": source_id, "kickoff_utc": KICKOFF,
            "home_team": {"name": home}, "away_team": {"name": away}}


def event(title):
    return {"id": title, "title": title, "startTime": KICKOFF, "markets": []}


def found(home, away, *titles, aliases=None):
    result, reason = find_event_for_match(match(home, away), [event(title) for title in titles], aliases)
    return result["title"] if result else reason


class SpellingTests(unittest.TestCase):
    def test_the_english_spelling_is_found_without_a_link(self):
        for home, away, title in (
                ("Zaqatala", "Şahdağ", "Zaqatala FK vs. Shahdag Qusar FK"),
                ("Baku Sportinq", "Cəbrayıl", "Baku Sportinq vs. Jabrayil FK"),
                ("Şimal", "Xankəndi FK", "FK Khankendi vs. Shimal FK"),
                ("Beşiktaş", "Fenerbahçe", "Besiktas vs. Fenerbahce")):
            self.assertEqual(found(home, away, title, "Karvan vs. MOIK"), title)

    def test_names_without_those_letters_keep_one_spelling(self):
        self.assertEqual(len(spellings("Aston Villa")), 1)
        self.assertEqual(found("Aston", "Woking", "Ashton vs. Woking"), "event_not_found")
        self.assertEqual(found("Shabab", "Dover", "Sabab vs. Dover"), "event_not_found")

    def test_the_other_team_must_still_match(self):
        self.assertEqual(found("Karvan", "Şahdağ", "Zaqatala FK vs. Shahdag Qusar FK"), "event_not_found")

    def test_a_long_name_does_not_explode(self):
        self.assertLessEqual(len(spellings("Şəçğx " * 5)), 17)

    def test_the_likely_event_is_offered_first(self):
        titles = ["Alpha vs. Beta", "Omega FK vs. Shahdag Qusar FK"]
        self.assertEqual(same_time_candidates(match("Nowhere", "Şahdağ"), [event(t) for t in titles])[0], titles[1])


class LinkTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Database(Path(directory.name) / "t.sqlite3")
        self.db.initialize()
        self.title = "Borneo Samarinda vs. Arema FC"
        team_links.offer(self.db, match("Pusamania", "Arema"), [self.title, "Alpha vs. Beta"])
        self.event_id = team_links.EVENT_PREFIX + "7"

    def aliases(self):
        return AliasStore(self.db.path).load()

    def tap(self, keyboard, row=0, column=0):
        return team_links.handle(self.db, keyboard[row][column]["callback_data"])

    def test_link_needs_two_taps_and_can_be_undone(self):
        keyboard = team_links.keyboard_for(self.db, self.event_id)
        self.assertEqual([row[0]["text"] for row in keyboard], ["🔗 " + self.title, "🔗 Alpha vs. Beta"])
        text, buttons = self.tap(keyboard)
        self.assertIn("Pusamania = <b>Borneo Samarinda</b>", text)
        self.assertEqual(self.aliases(), {})
        text, undo = self.tap(buttons)
        self.assertIn("ECHIPE LEGATE", text)
        self.assertEqual(self.aliases(), {"pusamania": {frozenset({"borneo", "samarinda"})}})
        self.assertEqual(found("Pusamania", "Arema", self.title, aliases=self.aliases()), self.title)
        self.assertIn("ECHIPE LEGATE", self.tap(buttons)[0])  # a second tap changes nothing
        text, _ = self.tap(undo)
        self.assertIn("ANULATĂ", text)
        self.assertEqual(self.aliases(), {})

    def test_no_goes_back_and_saves_nothing(self):
        _, buttons = self.tap(team_links.keyboard_for(self.db, self.event_id))
        _, again = self.tap(buttons, column=1)
        self.assertEqual(again, team_links.keyboard_for(self.db, self.event_id))
        self.assertEqual(self.aliases(), {})

    def test_undo_keeps_a_link_made_before(self):
        AliasStore(self.db.path).remember(frozenset({"pusamania"}), frozenset({"borneo", "samarinda"}))
        _, buttons = self.tap(team_links.keyboard_for(self.db, self.event_id))
        _, undo = self.tap(buttons)
        self.tap(undo)
        self.assertIn("pusamania", self.aliases())

    def test_teams_listed_the_other_way_round(self):
        team_links.offer(self.db, match("Pusamania", "Arema", "8"), ["Arema FC vs. Borneo Samarinda"])
        text, _ = self.tap(team_links.keyboard_for(self.db, team_links.EVENT_PREFIX + "8"))
        self.assertIn("Pusamania = <b>Borneo Samarinda</b>", text)
        self.assertIn("Arema = <b>Arema FC</b>", text)

    def test_strange_input_is_harmless(self):
        for data in ("", "link:yes:999", "link:boom:1", "link:yes:1:2", "link:yes:x", "start"):
            self.assertIsNone(team_links.handle(self.db, data)[1])
        self.assertEqual(self.aliases(), {})
        self.assertIsNone(team_links.keyboard_for(self.db, "live-sell:v1:1"))
        for row in team_links.keyboard_for(self.db, self.event_id):
            self.assertLessEqual(len(row[0]["callback_data"].encode()), 64)

    def test_the_price_reader_prepares_the_buttons(self):
        market_prices._notify_names(self.db, [match("One", "Two", "9")], {"9": {"candidates": ["Uno vs. Dos"]}}, "2026-12-25T02:00:00Z")
        self.assertEqual(len(team_links.keyboard_for(self.db, team_links.EVENT_PREFIX + "9")), 1)


class TelegramButtonTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Database(Path(directory.name) / "t.sqlite3")
        self.db.initialize()
        environment = mock.patch.dict(os.environ, {
            "TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "55", "TELEGRAM_AUTHORIZED_USER_ID": "77"})
        environment.start()
        self.addCleanup(environment.stop)
        self.service = TelegramService(self.db)
        self.service.command_handler = mock.AsyncMock()
        self.taps, self.requests = [], []
        self.service.button_handler = lambda data: (self.taps.append(data), ("<b>ok</b>", None))[1]

    def poll(self, user="77", chat="55", edit_error=None):
        async def request(method, payload=None):
            self.requests.append((method, payload))
            if method == "getUpdates":
                return {"result": [{"update_id": 4, "callback_query": {
                    "id": "q", "from": {"id": int(user)}, "data": "link:ask:1",
                    "message": {"message_id": 9, "chat": {"id": int(chat)}}}}]}
            if method == "editMessageText" and edit_error:
                raise TelegramRequestError(edit_error, 400)
            return {"result": {"message_id": 1}}

        self.service._request = request
        self.assertEqual(asyncio.run(self.service.poll_commands()), 1)
        self.assertEqual(self.db.get_telegram_update_offset(), 5)
        return [method for method, _ in self.requests]

    def test_a_tap_updates_the_same_message(self):
        self.assertEqual(self.poll(), ["getUpdates", "answerCallbackQuery", "editMessageText"])
        self.assertIn("callback_query", self.requests[0][1]["allowed_updates"])
        self.assertEqual(self.requests[-1][1]["message_id"], 9)
        self.assertEqual(self.taps, ["link:ask:1"])

    def test_other_people_and_chats_are_refused(self):
        self.poll(user="78")
        self.poll(chat="56")
        self.assertEqual(self.taps, [])

    def test_a_failed_edit_sends_a_new_message(self):
        self.assertEqual(self.poll(edit_error="message can't be edited")[-1], "sendMessage")
        self.assertEqual(self.poll(edit_error="message is not modified")[-1], "editMessageText")

    def test_buttons_never_block_a_message(self):
        self.service.keyboard_reader = mock.Mock(side_effect=RuntimeError)
        self.assertEqual(self.service._keyboard("x"), {})
        self.service.keyboard_reader = lambda event_id: [[{"text": "a", "callback_data": "b"}]]
        self.assertIn("keyboard", self.service._keyboard("x"))


if __name__ == "__main__":
    unittest.main()

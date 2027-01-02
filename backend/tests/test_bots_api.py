"""What the page sends and receives for the bots."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app import bots, main
from backend.app.db import Database
from backend.tests.boti import books


class BotsApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Database(Path(self.tmp.name) / "api.sqlite3")
        self.db.initialize()
        self.account = {
            "connection": {"status": "connected", "authenticated": True, "checked_at_utc": "2026-12-31T10:00:00Z"},
            "safety": {}, "account_data": {"balance": {"total": 60}, "positions": {"items": [
                {"asset_id": "by-hand", "current_size": "10", "current_value": "8"}]}}}
        for change in (patch.object(main, "DB", self.db), patch.object(main.LIVE_ENGINE, "database", self.db),
                       patch.object(main, "BOTS_MONEY", bots.Account()),
                       patch.object(main, "polymarket_account_status", side_effect=lambda: self.account),
                       patch.dict(os.environ, {"ALOHABOT_API_TOKEN": "test-only-api-token"})):
            change.start()
            self.addCleanup(change.stop)
        self.client = TestClient(main.app, headers={"Authorization": "Bearer test-only-api-token"})

    def test_the_first_screen_has_everything_unallocated(self):
        data = main.dashboard_snapshot()
        self.assertEqual([(item["name"], item["state"], item["balance_usdc"]) for item in data["bots"]],
                         [("Bot A", "off", 0), ("Bot B", "off", 0), ("Bot C", "off", 0)])
        self.assertEqual((data["split"]["unallocated_usdc"], data["split"]["outside_usdc"], data["split"]["short"]), (60, 8, False))
        self.assertNotIn("next_buy_at_utc", data["split"])   # no pause between two bots

    def test_money_the_switch_and_the_stake(self):
        given = self.client.post("/api/v1/bots/B/money", json={"direction": "give", "amount": "20,50"})
        self.assertEqual(given.status_code, 200, given.text)
        self.assertEqual((given.json()["bots"][1]["balance_usdc"], given.json()["split"]["unallocated_usdc"]), (20.5, 39.5))
        self.client.post("/api/v1/bots/B/money", json={"direction": "take", "amount": "0.50"})
        self.assertEqual(books(self.db)["B"], "20.00")
        shown = self.client.put("/api/v1/bots/B", json={"enabled": True}).json()["bots"][1]
        self.assertEqual((shown["enabled"], shown["state"], shown["note"]), (True, "waiting", "Așteaptă START"))
        shown = self.client.put("/api/v1/bots/B", json={"stake_mode": "fixed", "stake_amount_usdc": 5}).json()["bots"][1]
        self.assertEqual((shown["stake_mode"], shown["stake_amount_usdc"]), ("fixed", 5))
        self.db.initialize()   # a restart keeps the switch
        self.assertEqual([item["enabled"] for item in bots.overview(self.db)], [False, True, False])

    def test_a_sale_not_booked_yet_cannot_be_given_to_a_bot(self):
        """1 January 2027: 8.68 $ of an unrecorded sale were given to the bot that had sold."""
        self.client.post("/api/v1/bots/B/money", json={"direction": "give", "amount": "52"})
        with self.db.connection() as conn:
            conn.execute("""INSERT INTO positions(id,source_match_id,match_name,market,status,filled_shares,created_at_utc,updated_at_utc,bot_id)
                            VALUES ('p','2001','m','m','open','8.69','t','t','B')""")
            conn.execute("""INSERT INTO live_position_metadata(position_id,source_match_id,market_id,condition_id,asset_id,updated_at_utc)
                            VALUES ('p','2001','x','x','sold','t')""")
        main.BOTS_MONEY.__init__()   # a restart: the sale is already in the first reading
        refused = self.client.post("/api/v1/bots/C/money", json={"direction": "give", "amount": "1"})
        self.assertEqual(refused.status_code, 422, refused.text)
        self.assertIn("pariul lui Bot B", refused.json()["detail"])
        self.assertEqual(books(self.db)["C"], "0.00")
        with self.db.connection() as conn:
            conn.execute("UPDATE positions SET status='closed'")
        self.assertEqual(self.client.post("/api/v1/bots/C/money", json={"direction": "give", "amount": "1"}).status_code, 200)

    def test_the_program(self):
        plan = {"from": "16:00", "to": "19:00", "stop_wins": 3, "start": False}
        shown = self.client.put("/api/v1/bots/A/program", json=plan).json()["bots"][0]
        self.assertEqual((shown["enabled"], shown["program"]),
                         (False, {"from": "16:00", "to": "19:00", "stop_wins": 3, "wins": 0, "stopped": None}))
        shown = self.client.put("/api/v1/bots/A/program", json={**plan, "from": None, "to": None, "start": True}).json()["bots"][0]
        self.assertEqual((shown["enabled"], shown["program"]["from"], shown["program"]["stop_wins"]), (True, None, 3))
        self.db.initialize()   # a restart keeps the program
        self.assertEqual(bots.overview(self.db)[0]["stop_wins"], 3)
        for change in ({"from": "x"}, {"to": None}, {"to": "16:00"}, {"stop_wins": 0}, {"start": 1}):
            self.assertEqual(self.client.put("/api/v1/bots/A/program", json={**plan, **change}).status_code, 422, change)
        self.assertEqual(self.client.put("/api/v1/bots/A/program", json={"stop_wins": 3}).status_code, 422)
        self.assertEqual(TestClient(main.app).put("/api/v1/bots/A/program", json=plan).status_code, 401)

    def test_a_match_that_has_left_is_not_waited_for(self):
        self.client.post("/api/v1/bots/A/money", json={"direction": "give", "amount": "20"})
        self.client.put("/api/v1/bots/A", json={"enabled": True})
        with self.db.connection() as conn:
            conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
        with patch.object(main.LIVE_ENGINE, "last_entry_decisions", {"gone": {"reason": "waiting_for_second_match"}}):
            self.assertEqual(main.dashboard_snapshot()["bots"][0]["note"], "Caută cel mai bun meci")

    def test_refusals_say_why(self):
        for path, body, text in (("A/money", {"direction": "give", "amount": "60.01"}, "60,00"),
                                 ("A/money", {"direction": "take", "amount": "1"}, "banii liberi"),
                                 ("A/money", {"direction": "x", "amount": "1"}, "Adaugă"),
                                 ("Z/money", {"direction": "give", "amount": "1"}, "nu există")):
            answer = self.client.post(f"/api/v1/bots/{path}", json=body)
            self.assertEqual(answer.status_code, 422)
            self.assertIn(text, answer.json()["detail"])
        for body in ({}, {"enabled": 1}, {"enabled": True, "stake_mode": "fixed"}, {"stake_mode": "fixed", "stake_amount_usdc": 0}):
            self.assertEqual(self.client.put("/api/v1/bots/A", json=body).status_code, 422, body)
        self.assertEqual(books(self.db), {"A": "0.00", "B": "0.00", "C": "0.00"})

    def test_nothing_is_given_during_a_withdrawal_and_nothing_without_a_login(self):
        with patch.object(main.withdrawal, "in_progress", return_value=True):
            answer = self.client.post("/api/v1/bots/A/money", json={"direction": "give", "amount": "1"})
        self.assertIn("retragere", answer.json()["detail"])
        stranger = TestClient(main.app)
        self.assertEqual(stranger.put("/api/v1/bots/A", json={"enabled": True}).status_code, 401)
        self.assertEqual(stranger.post("/api/v1/bots/A/money", json={}).status_code, 401)


if __name__ == "__main__":
    unittest.main()

import asyncio
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import AsyncMock, patch
import sqlite3

TEST_HOME = tempfile.TemporaryDirectory()
os.environ["ALOHABOT_DB_PATH"] = os.path.join(TEST_HOME.name, "aloha-test.sqlite3")
os.environ["ALOHABOT_ALOHA_INGEST_TOKEN"] = "test-only-secret"
os.environ["ALOHABOT_API_TOKEN"] = "test-only-api-token"

from fastapi.testclient import TestClient
from backend.app.main import DB, PAPER, app, mark_aloha_api_stale


PAYLOAD = {
    "schema_version": "1.0",
    "generated_at_utc": "2026-12-14T23:33:00Z",
    "matches": [{
        "source_match_id": "12345",
        "source": {"provider": "api-football", "fixture_id": 12345},
        "competition": {"id": 345, "name": "Czech First League", "country": "Czech Republic"},
        "home_team": {"id": 1001, "name": "Slavia Prague", "logo": "https://example.test/slavia.png", "country": "Czech Republic", "country_code": "CZ"},
        "away_team": {"id": 1002, "name": "Sparta Prague", "logo": "https://example.test/sparta.png", "country": "Czech Republic", "country_code": "CZ"},
        "kickoff_utc": "2026-12-14T23:00:00Z",
        "pick": {"market": "over_0_5", "probability": 0.91},
        "lambda_total": 2.37,
        "lambda_v2_total": 3.42,
        "lambda_home": 1.1,
        "lambda_away": 1.2,
        "status": "live",
        "status_short": "1H",
        "score": {"home": 0, "away": 0},
        "minute": 32,
        "added_time": 2,
        "cards": {"home_yellow": 1, "away_yellow": 2, "home_red": 0, "away_red": 0},
        "goals": [],
        "updated_at_utc": "2026-12-14T23:32:10Z"
    }]
}


class AlohaIngestionApiTests(unittest.TestCase):
    def setUp(self):
        self.client_context = TestClient(app, headers={"Authorization": "Bearer test-only-api-token"})
        self.client = self.client_context.__enter__()
        with DB.connection() as conn:
            conn.execute("DELETE FROM selected_matches")
            conn.execute("DELETE FROM match_feed_snapshots")
            conn.execute("DELETE FROM match_eligibility")
            conn.execute("DELETE FROM audit_log")

    def tearDown(self):
        self.client_context.__exit__(None, None, None)

    def test_what_comes_next_is_only_shown(self):
        headers = {"Authorization": "Bearer test-only-secret"}
        kickoff = (datetime.now(timezone.utc) + timedelta(hours=5)).isoformat()
        body = {"schema_version": "1.0", "generated_at_utc": "2026-12-31T05:00:00Z", "matches": [], "upcoming": [
            {"id": "77", "home": {"name": "Al Kholood", "logo": None}, "away": {"name": "Al-Hazm", "logo": None}, "kickoff_utc": kickoff}]}
        self.assertEqual(self.client.post("/api/v1/integration/aloha/matches", json=body, headers=headers).status_code, 200)
        shown = self.client.get("/api/v1/dashboard").json()
        self.assertEqual([item["id"] for item in shown["upcoming"]], ["77"])
        self.assertEqual(shown["selected_matches"], [])
        with DB.connection() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM selected_matches").fetchone()[0], 0)

    def test_only_lambda_is_needed_statistics_never_stop_a_match(self):
        from backend.app.main import LIVE_ENGINE
        headers, now = {"Authorization": "Bearer test-only-secret"}, datetime.now(timezone.utc)
        full = {"average": 0.44, "points": 14, "shots_on_target": 3, "other_shots": 3, "corners": 2}
        for number, (action, value, reason) in enumerate((
                (full, 2.9, None), ({**full, "last10": 0, "played": 32}, 2.9, None), (None, 2.9, None), (full, None, "lambda_missing"))):
            stamp = (now + timedelta(seconds=number)).isoformat()
            match = {**PAYLOAD["matches"][0], "kickoff_utc": now.isoformat(), "updated_at_utc": stamp, "action": action,
                     "lambda_total": value}
            answer = self.client.post("/api/v1/integration/aloha/matches", headers=headers,
                                      json={**PAYLOAD, "sent_at_utc": stamp, "matches": [match]})
            self.assertEqual(answer.status_code, 200, answer.text)
            saved = DB.eligible_selected_matches()[0]
            self.assertEqual(LIVE_ENGINE._match_blocker(saved, now + timedelta(seconds=number)), reason)

    def test_requires_bearer_token(self):
        response = self.client.post("/api/v1/integration/aloha/matches", json=PAYLOAD)
        self.assertEqual(response.status_code, 401)

    def test_ingests_and_deduplicates_actual_aloha_scan_payload(self):
        headers = {"Authorization": "Bearer test-only-secret"}
        first = self.client.post("/api/v1/integration/aloha/matches", json=PAYLOAD, headers=headers)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()["inserted"], 1)
        self.assertIsNone(first.json()["batch_id"])
        with DB.connection() as conn:
            aloha_check = conn.execute(
                "SELECT status, checked_at_utc FROM service_checks WHERE service='aloha_api'"
            ).fetchone()
        self.assertEqual(aloha_check["status"], "connected")
        self.assertIsNotNone(aloha_check["checked_at_utc"])

        repeated = self.client.post("/api/v1/integration/aloha/matches", json=PAYLOAD, headers=headers)
        self.assertEqual(repeated.status_code, 200, repeated.text)
        self.assertEqual(repeated.json()["duplicates"], 1)

        dashboard = self.client.get("/api/v1/dashboard").json()
        self.assertEqual(len(dashboard["selected_matches"]), 1)
        match = dashboard["next_match"]
        self.assertEqual(match["source_match_id"], "12345")
        self.assertEqual(match["home"]["name"], "Slavia Prague")
        self.assertEqual(match["away"]["name"], "Sparta Prague")
        self.assertEqual(match["competition"], "Czech First League")
        self.assertEqual(match["lambda_total"], 2.37)
        stored = DB.selected_matches()[0]
        for forbidden in ("lambda_v2_total", "lambda_home", "lambda_away"):
            self.assertNotIn(forbidden, match)
            self.assertNotIn(forbidden, stored)
        self.assertEqual(match["home"]["country_code"], "CZ")
        self.assertEqual(match["away"]["country_code"], "CZ")
        self.assertEqual(match["elapsed_minute"], 32)
        self.assertEqual(match["red_cards"], {"home": 0, "away": 0})
        self.assertEqual(match["yellow_cards"], {"home": 1, "away": 2})
        self.assertEqual(match["goals"], [])

        newer = json.loads(json.dumps(PAYLOAD))
        newer["matches"][0]["updated_at_utc"] = "2026-12-14T23:34:10Z"
        newer["matches"][0]["minute"] = 34
        newer["matches"][0]["lambda_total"] = 9.99
        newer["matches"][0]["lambda_v2_total"] = 8.88
        newer["matches"][0]["lambda_home"] = 9.1
        newer["matches"][0]["lambda_away"] = 9.2
        newer["matches"][0]["cards"]["away_red"] = 0
        updated = self.client.post("/api/v1/integration/aloha/matches", json=newer, headers=headers)
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["updated"], 1)
        dashboard = self.client.get("/api/v1/dashboard").json()
        self.assertEqual(dashboard["next_match"]["elapsed_minute"], 34)
        self.assertEqual(dashboard["next_match"]["lambda_total"], 2.37)
        for forbidden in ("lambda_v2_total", "lambda_home", "lambda_away"):
            self.assertNotIn(forbidden, dashboard["next_match"])
        self.assertEqual(dashboard["next_match"]["red_cards"], {"home": 0, "away": 0})

        older = json.loads(json.dumps(PAYLOAD))
        older["matches"][0]["home_team"]["name"] = "Outdated Team Name"
        older["matches"][0]["updated_at_utc"] = "2026-12-14T23:31:00Z"
        stale = self.client.post("/api/v1/integration/aloha/matches", json=older, headers=headers)
        self.assertEqual(stale.status_code, 200, stale.text)
        self.assertEqual(stale.json()["stale"], 1)
        self.assertEqual(self.client.get("/api/v1/dashboard").json()["next_match"]["home"]["name"], "Slavia Prague")

        removed = self.client.delete("/api/v1/integration/aloha/matches/12345", headers=headers)
        self.assertEqual(removed.status_code, 200)
        self.assertEqual(self.client.get("/api/v1/dashboard").json()["selected_matches"], [])

    def test_empty_authenticated_batch_refreshes_heartbeat_without_removing_selection(self):
        headers = {"Authorization": "Bearer test-only-secret"}
        first = self.client.post("/api/v1/integration/aloha/matches", json=PAYLOAD, headers=headers)
        self.assertEqual(first.status_code, 200, first.text)
        with DB.connection() as conn:
            before = conn.execute(
                "SELECT checked_at_utc FROM service_checks WHERE service='aloha_api'"
            ).fetchone()["checked_at_utc"]
            selected_before = conn.execute("SELECT COUNT(*) FROM selected_matches").fetchone()[0]

        heartbeat = {
            "schema_version": "1.0",
            "generated_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "matches": [],
        }
        response = self.client.post(
            "/api/v1/integration/aloha/matches", json=heartbeat, headers=headers,
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["matches_received"], 0)
        rules = response.json()
        self.assertIsInstance(rules["exclude_minute"], int)
        self.assertEqual([step["from_lambda"] for step in rules["buy_steps"]], [0, 2, 2.5, 3, 3.3, 3.7])
        prices = [step["cents"] for step in rules["buy_steps"]]
        self.assertEqual(prices, [price / 100 for price in DB.get_bot_settings()["buy_steps_x100"]])
        # An older AlohaScan keeps nothing back by price.
        self.assertEqual((rules["buy_cents"], rules["max_entry_cents"], rules["sends_all"]), (max(prices), max(prices), True))
        self.assertEqual(rules["sell_cents"], DB.get_bot_settings()["min_sell_price_cents_x100"] / 100)
        self.assertEqual(rules["held_match_ids"], [])
        # AlohaAdmin shows whether the bot runs and which of the three may buy; no money goes out.
        self.assertIn(rules["bot"]["engine"], ("stopped", "stopping", "running", "error"))
        self.assertEqual([set(bot) for bot in rules["bot"]["bots"]], [{"name", "enabled", "bet"}] * 3)
        with patch("backend.app.main.bots.overview", side_effect=RuntimeError("test")):
            self.assertEqual(self.client.post("/api/v1/integration/aloha/matches", json=heartbeat, headers=headers).status_code, 200)
        with DB.connection() as conn:
            after = conn.execute(
                "SELECT status,checked_at_utc FROM service_checks WHERE service='aloha_api'"
            ).fetchone()
            selected_after = conn.execute("SELECT COUNT(*) FROM selected_matches").fetchone()[0]
        self.assertEqual(after["status"], "connected")
        self.assertGreater(datetime.fromisoformat(after["checked_at_utc"].replace("Z", "+00:00")),
                           datetime.fromisoformat(before.replace("Z", "+00:00")))
        self.assertEqual(selected_after, selected_before)

    def test_domestic_competition_country_fallback_is_exposed_for_both_teams(self):
        headers = {"Authorization": "Bearer test-only-secret"}
        domestic = json.loads(json.dumps(PAYLOAD))
        domestic["matches"][0]["home_team"].pop("country", None)
        domestic["matches"][0]["home_team"].pop("country_code", None)
        domestic["matches"][0]["away_team"].pop("country", None)
        domestic["matches"][0]["away_team"].pop("country_code", None)
        response = self.client.post("/api/v1/integration/aloha/matches", json=domestic, headers=headers)
        self.assertEqual(response.status_code, 200, response.text)
        match = self.client.get("/api/v1/dashboard").json()["next_match"]
        self.assertEqual(match["home"]["country"], "Czech Republic")
        self.assertEqual(match["away"]["country"], "Czech Republic")

    def test_late_lambda_is_filled_once_when_initial_snapshot_is_null(self):
        headers = {"Authorization": "Bearer test-only-secret"}
        initial = json.loads(json.dumps(PAYLOAD))
        initial["matches"][0]["lambda_total"] = None
        initial["matches"][0]["lambda_v2_total"] = None
        initial["matches"][0]["lambda_home"] = None
        initial["matches"][0]["lambda_away"] = None
        first = self.client.post("/api/v1/integration/aloha/matches", json=initial, headers=headers)
        self.assertEqual(first.status_code, 200, first.text)
        first_dashboard = self.client.get("/api/v1/dashboard").json()["next_match"]
        self.assertIsNone(first_dashboard["lambda_total"])
        for forbidden in ("lambda_v2_total", "lambda_home", "lambda_away"):
            self.assertNotIn(forbidden, first_dashboard)

        later = json.loads(json.dumps(initial))
        later["matches"][0]["updated_at_utc"] = "2026-12-14T23:35:10Z"
        later["matches"][0]["lambda_total"] = 1.84
        later["matches"][0]["lambda_v2_total"] = 2.76
        later["matches"][0]["lambda_home"] = 0.9
        later["matches"][0]["lambda_away"] = 0.95
        accepted = self.client.post("/api/v1/integration/aloha/matches", json=later, headers=headers)
        self.assertEqual(accepted.status_code, 200, accepted.text)
        late_dashboard = self.client.get("/api/v1/dashboard").json()["next_match"]
        self.assertEqual(late_dashboard["lambda_total"], 1.84)
        for forbidden in ("lambda_v2_total", "lambda_home", "lambda_away"):
            self.assertNotIn(forbidden, late_dashboard)

        newest = json.loads(json.dumps(later))
        newest["matches"][0]["updated_at_utc"] = "2026-12-14T23:36:10Z"
        newest["matches"][0]["lambda_total"] = 3.91
        newest["matches"][0]["lambda_v2_total"] = 7.82
        newest["matches"][0]["lambda_home"] = 1.5
        newest["matches"][0]["lambda_away"] = 1.6
        self.client.post("/api/v1/integration/aloha/matches", json=newest, headers=headers)
        final_dashboard = self.client.get("/api/v1/dashboard").json()["next_match"]
        self.assertEqual(final_dashboard["lambda_total"], 1.84)
        for forbidden in ("lambda_v2_total", "lambda_home", "lambda_away"):
            self.assertNotIn(forbidden, final_dashboard)

    def test_aloha_api_heartbeat_expires_to_disconnected(self):
        with DB.connection() as conn:
            conn.execute(
                """INSERT INTO service_checks(service,status,checked_at_utc,detail)
                   VALUES('aloha_api','connected','2020-01-01T00:00:00Z','test heartbeat')
                   ON CONFLICT(service) DO UPDATE SET
                   status=excluded.status, checked_at_utc=excluded.checked_at_utc,
                   detail=excluded.detail"""
            )
        mark_aloha_api_stale(now=datetime.now(timezone.utc))
        with DB.connection() as conn:
            row = conn.execute(
                "SELECT status FROM service_checks WHERE service='aloha_api'"
            ).fetchone()
        self.assertEqual(row["status"], "disconnected")


    def test_rejects_mismatched_match_identifier(self):
        headers = {"Authorization": "Bearer test-only-secret"}
        invalid = json.loads(json.dumps(PAYLOAD))
        invalid["matches"][0]["source_match_id"] = "different-id"
        response = self.client.post("/api/v1/integration/aloha/matches", json=invalid, headers=headers)
        self.assertEqual(response.status_code, 422)



    def test_telegram_status_reports_optional_configuration_and_outbox(self):
        response = self.client.get("/api/v1/telegram/status")
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertFalse(payload["configured"])
        self.assertIn("pending", payload["outbox"])
        self.assertIn("sent", payload["outbox"])

    def test_goal_pending_remains_visible_but_purchase_is_suspended(self):
        headers = {"Authorization": "Bearer test-only-secret"}
        payload = json.loads(json.dumps(PAYLOAD))
        payload["matches"][0]["score"] = {"home": 1, "away": 0}
        payload["matches"][0]["goals"] = [
            {"team": "home", "player": "Jan Kuchta", "minute": 18, "type": "Normal Goal"}
        ]
        response = self.client.post("/api/v1/integration/aloha/matches", json=payload, headers=headers)
        self.assertEqual(response.status_code, 200, response.text)
        dashboard = self.client.get("/api/v1/dashboard").json()
        self.assertEqual(len(dashboard["selected_matches"]), 1)
        self.assertEqual(dashboard["next_match"]["eligibility_state"], "goal_pending")
        self.assertTrue(dashboard["next_match"]["purchase_suspended"])

    def test_red_card_removes_fixture_from_next_match_queue(self):
        headers = {"Authorization": "Bearer test-only-secret"}
        payload = json.loads(json.dumps(PAYLOAD))
        payload["matches"][0]["cards"]["away_red"] = 1
        response = self.client.post("/api/v1/integration/aloha/matches", json=payload, headers=headers)
        self.assertEqual(response.status_code, 200, response.text)
        stored = DB.selected_matches()
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]["eligibility_state"], "disqualified")
        self.assertEqual(stored[0]["eligibility_reason"], "red_card")
        dashboard = self.client.get("/api/v1/dashboard").json()
        self.assertIsNone(dashboard["next_match"])
        self.assertEqual(dashboard["selected_matches"], [])
    def test_queue_alert_is_suppressed_when_visible_queue_falls_to_ten(self):
        headers = {"Authorization": "Bearer test-only-secret"}
        batch = json.loads(json.dumps(PAYLOAD))
        batch["batch_id"] = "queue-ten-initial"
        batch["matches"] = []
        for index in range(11):
            item = json.loads(json.dumps(PAYLOAD["matches"][0]))
            fixture_id = 20000 + index
            item["source_match_id"] = str(fixture_id)
            item["source"]["fixture_id"] = fixture_id
            item["updated_at_utc"] = "2026-12-14T23:33:00Z"
            batch["matches"].append(item)
        first = self.client.post("/api/v1/integration/aloha/matches", json=batch, headers=headers)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(len(self.client.get("/api/v1/dashboard").json()["selected_matches"]), 11)

        batch["batch_id"] = "queue-ten-crossing"
        removed = json.loads(json.dumps(batch["matches"][0]))
        removed["updated_at_utc"] = "2026-12-14T23:34:00Z"
        removed["cards"]["home_red"] = 1
        batch["matches"] = [removed]
        second = self.client.post("/api/v1/integration/aloha/matches", json=batch, headers=headers)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(len(self.client.get("/api/v1/dashboard").json()["selected_matches"]), 10)
        with DB.connection() as conn:
            alert = conn.execute(
                "SELECT message FROM telegram_outbox WHERE event_id=?",
                ("aloha-queue-10:queue-ten-crossing",),
            ).fetchone()
        self.assertIsNone(alert)
if __name__ == "__main__":
    unittest.main()

import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock
import sqlite3

TEST_HOME = tempfile.TemporaryDirectory()
os.environ["ALOHABOT_DB_PATH"] = os.path.join(TEST_HOME.name, "aloha-test.sqlite3")
os.environ["ALOHABOT_ALOHA_INGEST_TOKEN"] = "test-only-secret"
os.environ["ALOHABOT_API_TOKEN"] = "test-only-api-token"

from fastapi.testclient import TestClient
from backend.app.main import DB, app, mark_aloha_api_stale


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
        "goals": [
            {"team": "home", "player": "Jan Kuchta", "minute": 18, "extra_minute": None, "type": "Normal Goal"}
        ],
        "goal_confirmation_status": "annulled",
        "updated_at_utc": "2026-12-14T23:32:10Z"
    }]
}


class AlohaIngestionApiTests(unittest.TestCase):
    def setUp(self):
        self.client_context = TestClient(app, headers={"Authorization": "Bearer test-only-api-token"})
        self.client = self.client_context.__enter__()
        with DB.connection() as conn:
            conn.execute("DELETE FROM selected_matches")
            conn.execute("DELETE FROM match_eligibility")
            conn.execute("DELETE FROM match_feed_snapshots")
            conn.execute("DELETE FROM audit_log")
            conn.execute("DELETE FROM paper_ledger")
            conn.execute("DELETE FROM paper_positions")
            conn.execute("DELETE FROM paper_decisions")
            conn.execute("""UPDATE paper_account SET state='unconfigured',initial_balance=NULL,
                available_balance=NULL,locked_balance='0',withdrawn_balance='0',
                closed_trade_count=0,closed_since_checkpoint=0,loss_latch=0,
                stop_reason=NULL WHERE id=1""")

    def tearDown(self):
        self.client_context.__exit__(None, None, None)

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
        self.assertEqual(match["goals"][0]["player"], "Jan Kuchta")

        newer = json.loads(json.dumps(PAYLOAD))
        newer["matches"][0]["updated_at_utc"] = "2026-12-14T23:34:10Z"
        newer["matches"][0]["minute"] = 34
        newer["matches"][0]["lambda_total"] = 9.99
        newer["matches"][0]["lambda_live"] = 1.603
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
        self.assertEqual(dashboard["next_match"]["lambda_live"], 1.603)   # the live one does follow the minute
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

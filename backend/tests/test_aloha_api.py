import json
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

TEST_HOME = tempfile.TemporaryDirectory()
os.environ["ALOHABOT_DB_PATH"] = os.path.join(TEST_HOME.name, "aloha-test.sqlite3")
os.environ["ALOHABOT_ALOHA_INGEST_TOKEN"] = "test-only-secret"

from fastapi.testclient import TestClient
from backend.app.main import DB, app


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
        "lambda_home": 1.31,
        "lambda_away": 1.06,
        "lambda_total": 2.37,
        "lambda_v2_total": 3.42,
        "status": "live",
        "status_short": "1H",
        "score": {"home": 1, "away": 0},
        "minute": 32,
        "added_time": 2,
        "cards": {"home_yellow": 1, "away_yellow": 2, "home_red": 0, "away_red": 0},
        "goals": [
            {"team": "home", "player": "Jan Kuchta", "minute": 18, "extra_minute": None, "type": "Normal Goal"}
        ],
        "updated_at_utc": "2026-12-14T23:32:10Z"
    }]
}


class AlohaIngestionApiTests(unittest.TestCase):
    def setUp(self):
        self.client_context = TestClient(app)
        self.client = self.client_context.__enter__()
        with DB.connection() as conn:
            conn.execute("DELETE FROM selected_matches")
            conn.execute("DELETE FROM match_eligibility")
            conn.execute("DELETE FROM match_feed_snapshots")
            conn.execute("DELETE FROM audit_log")
            conn.execute("DELETE FROM service_checks")
            conn.execute("UPDATE bot_state SET state='stopped',message='test reset' WHERE id=1")

    def tearDown(self):
        self.client_context.__exit__(None, None, None)

    def test_start_stop_controls_only_the_paper_bot(self):
        with patch.dict(os.environ, {"PAPER_TRADING_ENABLED": "true"}):
            started = self.client.post("/api/v1/bot/start")
            self.assertEqual(started.status_code, 200, started.text)
            self.assertEqual(started.json()["mode"], "paper")
            dashboard = self.client.get("/api/v1/dashboard").json()
            self.assertEqual(dashboard["bot"]["state"], "running")
            self.assertTrue(dashboard["bot"]["can_stop"])
            stopped = self.client.post("/api/v1/bot/stop")
            self.assertEqual(stopped.status_code, 200, stopped.text)
            self.assertTrue(stopped.json()["active_position_management"])
            dashboard = self.client.get("/api/v1/dashboard").json()
            self.assertEqual(dashboard["bot"]["state"], "stopped")
            self.assertTrue(dashboard["bot"]["can_start"])

    def test_aloha_feed_heartbeat_is_marked_stale_after_ninety_seconds(self):
        with DB.connection() as conn:
            conn.execute(
                """INSERT INTO service_checks(service,status,checked_at_utc,detail)
                   VALUES('aloha_api','connected','2020-01-01T00:00:00Z','old heartbeat')
                   ON CONFLICT(service) DO UPDATE SET status=excluded.status,
                   checked_at_utc=excluded.checked_at_utc,detail=excluded.detail"""
            )
        dashboard = self.client.get("/api/v1/dashboard").json()
        self.assertEqual(dashboard["connectivity"]["aloha_api"]["status"], "stale")

    def test_rejects_aloha_selection_batch_over_twenty_fixtures(self):
        payload = json.loads(json.dumps(PAYLOAD))
        payload["matches"] = []
        for index in range(21):
            match = json.loads(json.dumps(PAYLOAD["matches"][0]))
            match["source_match_id"] = f"fixture-{index}"
            match["source"]["fixture_id"] = 20000 + index
            payload["matches"].append(match)
        response = self.client.post(
            "/api/v1/integration/aloha/matches",
            json=payload,
            headers={"Authorization": "Bearer test-only-secret"},
        )
        self.assertEqual(response.status_code, 422)

    def test_requires_bearer_token(self):
        response = self.client.post("/api/v1/integration/aloha/matches", json=PAYLOAD)
        self.assertEqual(response.status_code, 401)

    def test_ingests_and_deduplicates_actual_aloha_scan_payload(self):
        headers = {"Authorization": "Bearer test-only-secret"}
        first = self.client.post("/api/v1/integration/aloha/matches", json=PAYLOAD, headers=headers)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()["inserted"], 1)
        self.assertIsNone(first.json()["batch_id"])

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
        self.assertEqual(match["lambda_home"], 1.31)
        self.assertEqual(match["lambda_away"], 1.06)
        self.assertEqual(match["lambda_total"], 2.37)
        self.assertEqual(match["lambda_v2_total"], 3.42)
        stored = DB.selected_matches()[0]
        self.assertEqual(stored["lambda_v2_total"], 3.42)
        self.assertEqual(match["home"]["country_code"], "CZ")
        self.assertEqual(match["away"]["country_code"], "CZ")
        self.assertEqual(match["elapsed_minute"], 32)
        self.assertEqual(match["red_cards"], {"home": 0, "away": 0})
        self.assertEqual(match["yellow_cards"], {"home": 1, "away": 2})
        self.assertEqual(match["goals"][0]["player"], "Jan Kuchta")
        self.assertTrue(match["purchase_suspended"])
        self.assertEqual(match["eligibility_state"], "goal_pending")
        self.assertEqual(dashboard["connectivity"]["aloha_api"]["status"], "connected")

        newer = json.loads(json.dumps(PAYLOAD))
        newer["matches"][0]["updated_at_utc"] = "2026-12-14T23:34:10Z"
        newer["matches"][0]["minute"] = 34
        newer["matches"][0]["lambda_home"] = 9.91
        newer["matches"][0]["lambda_away"] = 9.92
        newer["matches"][0]["lambda_total"] = 9.99
        newer["matches"][0]["lambda_v2_total"] = 8.88
        newer["matches"][0]["cards"]["away_red"] = 0
        updated = self.client.post("/api/v1/integration/aloha/matches", json=newer, headers=headers)
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["updated"], 1)
        dashboard = self.client.get("/api/v1/dashboard").json()
        self.assertEqual(dashboard["next_match"]["elapsed_minute"], 34)
        self.assertEqual(dashboard["next_match"]["lambda_home"], 1.31)
        self.assertEqual(dashboard["next_match"]["lambda_away"], 1.06)
        self.assertEqual(dashboard["next_match"]["lambda_total"], 2.37)
        self.assertEqual(dashboard["next_match"]["lambda_v2_total"], 3.42)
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

    def test_supplementary_aloha_lambda_fetch_fills_missing_home_away_once(self):
        headers = {"Authorization": "Bearer test-only-secret"}
        payload = json.loads(json.dumps(PAYLOAD))
        payload["matches"][0]["lambda_home"] = None
        payload["matches"][0]["lambda_away"] = None
        with patch.dict(os.environ, {"ALOHASCAN_API_BASE_URL": "https://scan.example"}):
            with patch("backend.app.main.fetch_lambda_components", new=AsyncMock(return_value={
                "12345": (1.31, 1.06)
            })):
                response = self.client.post(
                    "/api/v1/integration/aloha/matches", json=payload, headers=headers
                )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["lambda_enrichment"]["matches_updated"], 1)
        match = self.client.get("/api/v1/dashboard").json()["next_match"]
        self.assertEqual(match["lambda_home"], 1.31)
        self.assertEqual(match["lambda_away"], 1.06)

        with patch.dict(os.environ, {"ALOHASCAN_API_BASE_URL": "https://scan.example"}):
            with patch("backend.app.main.fetch_lambda_components", new=AsyncMock(return_value={
                "12345": (9.91, 9.92)
            })):
                payload["matches"][0]["updated_at_utc"] = "2026-12-14T23:35:10Z"
                self.client.post("/api/v1/integration/aloha/matches", json=payload, headers=headers)
        match = self.client.get("/api/v1/dashboard").json()["next_match"]
        self.assertEqual(match["lambda_home"], 1.31)
        self.assertEqual(match["lambda_away"], 1.06)

    def test_goal_confirmation_window_keeps_match_then_removes_it_after_five_minutes(self):
        match = json.loads(json.dumps(PAYLOAD["matches"][0]))
        DB.ingest_aloha_matches([match], "2026-12-15T10:00:00Z")
        pending = DB.dashboard()["next_match"]
        self.assertIsNotNone(pending)
        self.assertTrue(pending["purchase_suspended"])

        later = json.loads(json.dumps(match))
        later["updated_at_utc"] = "2026-12-15T10:05:00Z"
        DB.ingest_aloha_matches([later], "2026-12-15T10:05:00Z")
        dashboard = DB.dashboard()
        self.assertIsNone(dashboard["next_match"])
        self.assertEqual(dashboard["selected_matches"], [])
        self.assertEqual(DB.selected_matches()[0]["eligibility_state"], "disqualified")

    def test_annulled_goal_restores_match_to_eligible_queue(self):
        match = json.loads(json.dumps(PAYLOAD["matches"][0]))
        DB.ingest_aloha_matches([match], "2026-12-15T10:00:00Z")
        annulled = json.loads(json.dumps(match))
        annulled["updated_at_utc"] = "2026-12-15T10:02:00Z"
        annulled["score"] = {"home": 0, "away": 0}
        annulled["goal_confirmation_status"] = "annulled"
        DB.ingest_aloha_matches([annulled], "2026-12-15T10:02:00Z")
        dashboard = DB.dashboard()
        self.assertIsNotNone(dashboard["next_match"])
        self.assertFalse(dashboard["next_match"]["purchase_suspended"])
        self.assertEqual(DB.selected_matches()[0]["eligibility_state"], "eligible")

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
        first = self.client.post("/api/v1/integration/aloha/matches", json=initial, headers=headers)
        self.assertEqual(first.status_code, 200, first.text)
        first_dashboard = self.client.get("/api/v1/dashboard").json()["next_match"]
        self.assertIsNone(first_dashboard["lambda_total"])
        self.assertIsNone(first_dashboard["lambda_v2_total"])

        later = json.loads(json.dumps(initial))
        later["matches"][0]["updated_at_utc"] = "2026-12-14T23:35:10Z"
        later["matches"][0]["lambda_total"] = 1.84
        later["matches"][0]["lambda_v2_total"] = 2.76
        accepted = self.client.post("/api/v1/integration/aloha/matches", json=later, headers=headers)
        self.assertEqual(accepted.status_code, 200, accepted.text)
        late_dashboard = self.client.get("/api/v1/dashboard").json()["next_match"]
        self.assertEqual(late_dashboard["lambda_total"], 1.84)
        self.assertEqual(late_dashboard["lambda_v2_total"], 2.76)

        newest = json.loads(json.dumps(later))
        newest["matches"][0]["updated_at_utc"] = "2026-12-14T23:36:10Z"
        newest["matches"][0]["lambda_total"] = 3.91
        newest["matches"][0]["lambda_v2_total"] = 7.82
        self.client.post("/api/v1/integration/aloha/matches", json=newest, headers=headers)
        final_dashboard = self.client.get("/api/v1/dashboard").json()["next_match"]
        self.assertEqual(final_dashboard["lambda_total"], 1.84)
        self.assertEqual(final_dashboard["lambda_v2_total"], 2.76)

    def test_rejects_mismatched_match_identifier(self):
        headers = {"Authorization": "Bearer test-only-secret"}
        invalid = json.loads(json.dumps(PAYLOAD))
        invalid["matches"][0]["source_match_id"] = "different-id"
        response = self.client.post("/api/v1/integration/aloha/matches", json=invalid, headers=headers)
        self.assertEqual(response.status_code, 422)


if __name__ == "__main__":
    unittest.main()

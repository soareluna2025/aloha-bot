import json
import os
import tempfile
import unittest

TEST_HOME = tempfile.TemporaryDirectory()
os.environ["ALOHABOT_DB_PATH"] = os.path.join(TEST_HOME.name, "aloha-test.sqlite3")
os.environ["ALOHABOT_ALOHA_INGEST_TOKEN"] = "test-only-secret"

from fastapi.testclient import TestClient
from backend.app.main import app


PAYLOAD = {
    "schema_version": "1.0",
    "batch_id": "batch-test-001",
    "generated_at_utc": "2026-12-14T23:33:00Z",
    "matches": [{
        "source_match_id": "match-123",
        "selection_order": 1,
        "competition": "MLS",
        "competition_id": "253",
        "home": {"name": "Inter Miami", "source_team_id": "home-1"},
        "away": {"name": "Orlando City", "source_team_id": "away-1"},
        "kickoff_utc": "2026-12-14T23:00:00Z",
        "status": "live",
        "elapsed_minute": 32,
        "score": {"home": 0, "away": 0},
        "red_cards": {"home": 0, "away": 0},
        "updated_at_utc": "2026-12-14T23:32:10Z"
    }]
}


class AlohaIngestionApiTests(unittest.TestCase):
    def setUp(self):
        self.client_context = TestClient(app)
        self.client = self.client_context.__enter__()

    def tearDown(self):
        self.client_context.__exit__(None, None, None)

    def test_requires_bearer_token(self):
        response = self.client.post("/api/v1/integration/aloha/matches", json=PAYLOAD)
        self.assertEqual(response.status_code, 401)

    def test_ingests_and_deduplicates_selected_matches(self):
        headers = {"Authorization": "Bearer test-only-secret"}
        first = self.client.post("/api/v1/integration/aloha/matches", json=PAYLOAD, headers=headers)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()["inserted"], 1)
        repeated = self.client.post("/api/v1/integration/aloha/matches", json=PAYLOAD, headers=headers)
        self.assertEqual(repeated.status_code, 200, repeated.text)
        self.assertEqual(repeated.json()["duplicates"], 1)
        dashboard = self.client.get("/api/v1/dashboard").json()
        self.assertEqual(len(dashboard["selected_matches"]), 1)
        self.assertEqual(dashboard["next_match"]["source_match_id"], "match-123")
        self.assertEqual(dashboard["next_match"]["home"], "Inter Miami")
        older = json.loads(json.dumps(PAYLOAD))
        older["matches"][0]["home"]["name"] = "Outdated Team Name"
        older["matches"][0]["updated_at_utc"] = "2026-12-14T23:31:00Z"
        stale = self.client.post("/api/v1/integration/aloha/matches", json=older, headers=headers)
        self.assertEqual(stale.status_code, 200, stale.text)
        self.assertEqual(stale.json()["stale"], 1)
        self.assertEqual(self.client.get("/api/v1/dashboard").json()["next_match"]["home"], "Inter Miami")
        removed = self.client.delete("/api/v1/integration/aloha/matches/match-123", headers=headers)
        self.assertEqual(removed.status_code, 200)
        self.assertEqual(self.client.get("/api/v1/dashboard").json()["selected_matches"], [])


if __name__ == "__main__":
    unittest.main()

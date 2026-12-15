import json
import os
import tempfile
import unittest

TEST_HOME = tempfile.TemporaryDirectory()
os.environ["ALOHABOT_DB_PATH"] = os.path.join(TEST_HOME.name, "aloha-schema-test.sqlite3")
os.environ["ALOHABOT_ALOHA_INGEST_TOKEN"] = "test-only-secret"

from fastapi.testclient import TestClient
from backend.app.main import ALOHA_SCHEMA, app


VALID_PAYLOAD = {
    "schema_version": "1.0",
    "generated_at_utc": "2026-12-15T10:00:00Z",
    "matches": [{
        "source_match_id": "12345",
        "source": {"provider": "api-football", "fixture_id": 12345},
        "competition": {"id": 345, "name": "Test League", "country": "Testland"},
        "home_team": {"id": 1, "name": "Home FC"},
        "away_team": {"id": 2, "name": "Away FC"},
        "kickoff_utc": "2026-12-15T12:00:00Z",
        "status": "NS",
        "updated_at_utc": "2026-12-15T10:00:00Z"
    }]
}


class AlohaJsonSchemaContractTests(unittest.TestCase):
    def setUp(self):
        self.context = TestClient(app)
        self.client = self.context.__enter__()

    def tearDown(self):
        self.context.__exit__(None, None, None)

    def test_committed_schema_declares_version_one_point_zero(self):
        self.assertEqual(ALOHA_SCHEMA["properties"]["schema_version"]["const"], "1.0")
        self.assertEqual(ALOHA_SCHEMA["properties"]["matches"]["maxItems"], 50)

    def test_accepts_valid_version_one_point_zero_payload(self):
        response = self.client.post(
            "/api/v1/integration/aloha/matches",
            json=VALID_PAYLOAD,
            headers={"Authorization": "Bearer test-only-secret"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["matches_received"], 1)

    def test_rejects_wrong_schema_version_before_ingestion(self):
        payload = json.loads(json.dumps(VALID_PAYLOAD))
        payload["schema_version"] = "2.0"
        response = self.client.post(
            "/api/v1/integration/aloha/matches",
            json=payload,
            headers={"Authorization": "Bearer test-only-secret"},
        )
        self.assertEqual(response.status_code, 422)
        self.assertIn("JSON Schema 1.0", response.text)

    def test_rejects_missing_required_field(self):
        payload = json.loads(json.dumps(VALID_PAYLOAD))
        del payload["matches"][0]["home_team"]
        response = self.client.post(
            "/api/v1/integration/aloha/matches",
            json=payload,
            headers={"Authorization": "Bearer test-only-secret"},
        )
        self.assertEqual(response.status_code, 422)
        self.assertIn("home_team", response.text)

    def test_rejects_timestamp_without_timezone(self):
        payload = json.loads(json.dumps(VALID_PAYLOAD))
        payload["generated_at_utc"] = "2026-12-15T10:00:00"
        response = self.client.post(
            "/api/v1/integration/aloha/matches",
            json=payload,
            headers={"Authorization": "Bearer test-only-secret"},
        )
        self.assertEqual(response.status_code, 422)



    def test_updates_existing_match_with_newer_full_snapshot(self):
        payload = json.loads(json.dumps(VALID_PAYLOAD))
        payload["matches"][0]["source_match_id"] = "12346"
        payload["matches"][0]["source"]["fixture_id"] = 12346
        first = self.client.post(
            "/api/v1/integration/aloha/matches",
            json=payload,
            headers={"Authorization": "Bearer test-only-secret"},
        )
        self.assertEqual(first.status_code, 200, first.text)

        updated = json.loads(json.dumps(payload))
        updated["generated_at_utc"] = "2026-12-15T10:05:00Z"
        updated["matches"][0]["updated_at_utc"] = "2026-12-15T10:05:00Z"
        updated["matches"][0]["status"] = "1H"
        updated["matches"][0]["minute"] = 5
        second = self.client.post(
            "/api/v1/integration/aloha/matches",
            json=updated,
            headers={"Authorization": "Bearer test-only-secret"},
        )
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()["updated"], 1)

    def test_deletes_selected_match_and_rejects_second_delete(self):
        payload = json.loads(json.dumps(VALID_PAYLOAD))
        payload["matches"][0]["source_match_id"] = "12347"
        payload["matches"][0]["source"]["fixture_id"] = 12347
        created = self.client.post(
            "/api/v1/integration/aloha/matches",
            json=payload,
            headers={"Authorization": "Bearer test-only-secret"},
        )
        self.assertEqual(created.status_code, 200, created.text)

        deleted = self.client.delete(
            "/api/v1/integration/aloha/matches/12347",
            headers={"Authorization": "Bearer test-only-secret"},
        )
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertEqual(deleted.json()["status"], "removed")

        deleted_again = self.client.delete(
            "/api/v1/integration/aloha/matches/12347",
            headers={"Authorization": "Bearer test-only-secret"},
        )
        self.assertEqual(deleted_again.status_code, 404)

if __name__ == "__main__":
    unittest.main()

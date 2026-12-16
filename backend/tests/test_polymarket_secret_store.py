import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.app.polymarket_secret_store import CREDENTIAL_NAMES, credential_status, read_credential


class PolymarketSecretStoreTests(unittest.TestCase):
    def test_reads_only_owner_private_key_systemd_credential(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "polymarket-owner-private-key").write_text("owner-private-secret\n")
            Path(directory, "polymarket-relayer-api-key").write_text("owner-only-secret")
            with patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": directory}, clear=True):
                self.assertEqual(read_credential("polymarket-owner-private-key"), "owner-private-secret")
                self.assertEqual(CREDENTIAL_NAMES, ("polymarket-owner-private-key",))
                self.assertIsNone(read_credential("polymarket-session-key"))
                self.assertIsNone(read_credential("polymarket-relayer-api-key"))
                self.assertIsNone(read_credential("polymarket-clob-api-secret"))
                self.assertIsNone(read_credential("../../etc/passwd"))

    def test_status_reports_presence_without_exposing_values(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "polymarket-owner-private-key").write_text("owner-private-secret-do-not-return")
            with patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": directory}, clear=True):
                status = credential_status()
        self.assertTrue(status["available"])
        self.assertEqual(status["configured_count"], 1)
        self.assertEqual(status["required_count"], 1)
        self.assertTrue(status["credentials"]["polymarket-owner-private-key"])
        self.assertNotIn("owner-private-secret-do-not-return", repr(status))

    def test_missing_directory_fails_closed_and_ignores_environment_secrets(self):
        with patch.dict(
            os.environ,
            {
                "CREDENTIALS_DIRECTORY": "",
                "ALOHABOT_POLYMARKET_OWNER_PRIVATE_KEY": "environment-secret",
            },
            clear=True,
        ):
            self.assertIsNone(read_credential("polymarket-owner-private-key"))
            self.assertFalse(credential_status()["available"])

    def test_symlink_credential_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as outside:
            target = Path(outside, "secret")
            target.write_text("external-secret")
            Path(directory, "polymarket-owner-private-key").symlink_to(target)
            with patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": directory}, clear=True):
                self.assertIsNone(read_credential("polymarket-owner-private-key"))


if __name__ == "__main__":
    unittest.main()

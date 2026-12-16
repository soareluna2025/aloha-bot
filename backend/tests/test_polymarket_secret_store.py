import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.app.polymarket_secret_store import CREDENTIAL_NAMES, credential_status, read_credential


class PolymarketSecretStoreTests(unittest.TestCase):
    def test_reads_only_allowlisted_systemd_credentials(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "polymarket-relayer-api-key").write_text("relayer-secret\n")
            with patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": directory}, clear=True):
                self.assertEqual(read_credential("polymarket-relayer-api-key"), "relayer-secret")
                self.assertIsNone(read_credential("../../etc/passwd"))
                self.assertIsNone(read_credential("unknown-secret"))

    def test_status_reports_presence_without_exposing_values(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "polymarket-relayer-api-key").write_text("do-not-return-this")
            with patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": directory}, clear=True):
                status = credential_status()
        self.assertTrue(status["available"])
        self.assertEqual(status["configured_count"], 1)
        self.assertEqual(status["required_count"], len(CREDENTIAL_NAMES))
        self.assertTrue(status["credentials"]["polymarket-relayer-api-key"])
        self.assertNotIn("do-not-return-this", repr(status))

    def test_missing_directory_fails_closed_and_ignores_environment_secrets(self):
        with patch.dict(
            os.environ,
            {
                "CREDENTIALS_DIRECTORY": "",
                "ALOHABOT_POLYMARKET_RELAYER_API_KEY": "environment-secret",
            },
            clear=True,
        ):
            self.assertIsNone(read_credential("polymarket-relayer-api-key"))
            self.assertFalse(credential_status()["available"])

    def test_symlink_credential_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as outside:
            target = Path(outside, "secret")
            target.write_text("external-secret")
            Path(directory, "polymarket-relayer-api-key").symlink_to(target)
            with patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": directory}, clear=True):
                self.assertIsNone(read_credential("polymarket-relayer-api-key"))


if __name__ == "__main__":
    unittest.main()

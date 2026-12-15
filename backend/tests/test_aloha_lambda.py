import os
import unittest
from unittest.mock import patch

from backend.app.aloha_lambda import fetch_lambda_components


class FakeResponse:
    def raise_for_status(self):
        return None

    @staticmethod
    def json():
        return {
            "ok": True,
            "lam": {
                "101": [1.31, 1.06],
                "102": [0.98, 1.22],
                "103": ["invalid", 1.0],
                "104": [float("nan"), 1.0],
            },
        }


class FakeAsyncClient:
    last_headers = None
    last_request = None

    def __init__(self, *args, **kwargs):
        FakeAsyncClient.last_headers = kwargs.get("headers")
        self.response = FakeResponse()

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def get(self, url, params=None):
        FakeAsyncClient.last_request = (url, params)
        return self.response


class AlohaLambdaClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_fetches_only_valid_home_away_pairs_over_https(self):
        with patch.dict(os.environ, {
            "ALOHASCAN_API_BASE_URL": "https://scan.example",
            "ALOHASCAN_API_TOKEN": "test-token",
        }):
            with patch("backend.app.aloha_lambda.httpx.AsyncClient", FakeAsyncClient):
                result = await fetch_lambda_components([101, 102, 103, 104, 105])
        self.assertEqual(result, {"101": (1.31, 1.06), "102": (0.98, 1.22)})
        self.assertEqual(
            FakeAsyncClient.last_request,
            ("https://scan.example/api/pre-lambda", {"ids": "101,102,103,104,105"}),
        )
        self.assertEqual(FakeAsyncClient.last_headers["Authorization"], "Bearer test-token")

    async def test_refuses_plain_http_and_embedded_credentials(self):
        with patch.dict(os.environ, {"ALOHASCAN_API_BASE_URL": "http://scan.example"}):
            with self.assertRaises(ValueError):
                await fetch_lambda_components([101])
        with patch.dict(os.environ, {"ALOHASCAN_API_BASE_URL": "https://user:pass@scan.example"}):
            with self.assertRaises(ValueError):
                await fetch_lambda_components([101])

    async def test_missing_source_configuration_is_a_safe_noop(self):
        with patch.dict(os.environ, {}, clear=True):
            result = await fetch_lambda_components([101])
        self.assertEqual(result, {})


if __name__ == "__main__":
    unittest.main()

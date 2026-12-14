from __future__ import annotations

import math
import os
from urllib.parse import urlsplit

import httpx


def _valid_lambda_pair(value: object) -> tuple[float, float] | None:
    if not isinstance(value, (list, tuple)) or len(value) < 2:
        return None
    try:
        home, away = float(value[0]), float(value[1])
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(home) and math.isfinite(away) and 0 <= home <= 20 and 0 <= away <= 20):
        return None
    return home, away


async def fetch_lambda_components(fixture_ids: list[int]) -> dict[str, tuple[float, float]]:
    """Fetch immutable pre-match home/away Lambda values from AlohaScan.

    The integration is opt-in. It requires a public HTTPS AlohaScan base URL;
    no private Tailscale address or production credential is assumed.
    """
    base_url = os.getenv("ALOHASCAN_API_BASE_URL", "").strip().rstrip("/")
    if not base_url or not fixture_ids:
        return {}

    parsed = urlsplit(base_url)
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
        raise ValueError("ALOHASCAN_API_BASE_URL must be a public HTTPS base URL without embedded credentials.")

    headers = {"Accept": "application/json"}
    token = os.getenv("ALOHASCAN_API_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"

    ids = ",".join(str(int(value)) for value in dict.fromkeys(fixture_ids))
    async with httpx.AsyncClient(timeout=httpx.Timeout(8.0, connect=3.0), headers=headers) as client:
        response = await client.get(f"{base_url}/api/pre-lambda", params={"ids": ids})
        response.raise_for_status()
        payload = response.json()

    if not isinstance(payload, dict) or payload.get("ok") is False:
        raise ValueError("AlohaScan returned an invalid pre-match Lambda response.")

    raw = payload.get("lam")
    if not isinstance(raw, dict):
        raise ValueError("AlohaScan response does not contain the expected 'lam' mapping.")

    result: dict[str, tuple[float, float]] = {}
    for fixture_id in dict.fromkeys(fixture_ids):
        pair = _valid_lambda_pair(raw.get(str(fixture_id)))
        if pair is not None:
            result[str(fixture_id)] = pair
    return result

from __future__ import annotations

import hmac
import os

from fastapi import Header, HTTPException


def configured_api_token() -> str:
    return os.getenv("ALOHABOT_API_TOKEN", "").strip()


def api_token_configured() -> bool:
    return bool(configured_api_token())


def api_token_is_valid(supplied: str | None) -> bool:
    expected = configured_api_token()
    return bool(expected and isinstance(supplied, str) and supplied and hmac.compare_digest(supplied, expected))


def require_api_token(authorization: str | None = Header(default=None)) -> None:
    expected = configured_api_token()
    if not expected:
        raise HTTPException(status_code=503, detail="Dashboard API authentication is not configured.")
    scheme, separator, supplied = (authorization or "").partition(" ")
    if not separator or scheme.casefold() != "bearer" or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="Invalid API authentication token.")

from __future__ import annotations

import hashlib
import hmac
import os
import sqlite3
from pathlib import Path
from typing import Optional

from fastapi import Header, HTTPException, Request

SESSION_COOKIE_NAME = "aloha_dashboard_session"
DEFAULT_DB_PATH = Path(os.getenv("ALOHABOT_DB_PATH", "/var/lib/aloha-bot/aloha-bot.sqlite3"))


def configured_api_token() -> str:
    return os.getenv("ALOHABOT_API_TOKEN", "").strip()


def api_token_configured() -> bool:
    return bool(configured_api_token())


def api_token_is_valid(supplied: str | None) -> bool:
    expected = configured_api_token()
    return bool(expected and isinstance(supplied, str) and supplied and hmac.compare_digest(supplied, expected))


def _session_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _connect_session_db() -> sqlite3.Connection:
    return sqlite3.connect(f"file:{DEFAULT_DB_PATH}?mode=ro", uri=True, timeout=2)


def dashboard_session_is_valid(token: str | None) -> bool:
    if not isinstance(token, str) or len(token) < 32 or len(token) > 256:
        return False
    try:
        conn = _connect_session_db()
        try:
            row = conn.execute(
                "SELECT 1 FROM dashboard_sessions WHERE token_hash=? AND revoked_at_utc IS NULL AND expires_at_utc > strftime('%Y-%m-%dT%H:%M:%fZ','now')",
                (_session_digest(token),),
            ).fetchone()
            return row is not None
        finally:
            conn.close()
    except sqlite3.Error as exc:
        # A storage failure is an availability problem, not an invalid credential.
        raise HTTPException(status_code=503, detail="Dashboard session store unavailable.") from exc


def create_dashboard_session(token: str, created_at_utc: str, expires_at_utc: str) -> None:
    conn = sqlite3.connect(DEFAULT_DB_PATH, timeout=5)
    try:
        conn.execute(
            "INSERT INTO dashboard_sessions(token_hash,created_at_utc,expires_at_utc) VALUES(?,?,?)",
            (_session_digest(token), created_at_utc, expires_at_utc),
        )
        conn.commit()
    finally:
        conn.close()


def revoke_dashboard_session(token: str | None, revoked_at_utc: str) -> None:
    if not isinstance(token, str) or len(token) < 32 or len(token) > 256:
        return
    conn = sqlite3.connect(DEFAULT_DB_PATH, timeout=5)
    try:
        conn.execute(
            "UPDATE dashboard_sessions SET revoked_at_utc=? WHERE token_hash=? AND revoked_at_utc IS NULL",
            (revoked_at_utc, _session_digest(token)),
        )
        conn.commit()
    finally:
        conn.close()


def dashboard_password_is_valid(password: str) -> bool:
    encoded = os.getenv("ALOHABOT_DASHBOARD_PASSWORD_HASH", "").strip()
    try:
        algorithm, rounds, salt_hex, digest_hex = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        iterations = int(rounds)
        if iterations < 200_000 or iterations > 2_000_000:
            return False
        expected = bytes.fromhex(digest_hex)
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), iterations)
        return len(expected) == 32 and hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def require_api_token(
    request: Request,
    authorization: str | None = Header(default=None),
) -> None:
    if dashboard_session_is_valid(request.cookies.get(SESSION_COOKIE_NAME)):
        return
    expected = configured_api_token()
    if not expected:
        raise HTTPException(status_code=503, detail="Dashboard API authentication is not configured.")
    scheme, separator, supplied = (authorization or "").partition(" ")
    if not separator or scheme.casefold() != "bearer" or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="Authentication required.")

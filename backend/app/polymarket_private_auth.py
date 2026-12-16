from __future__ import annotations

import base64
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any

import httpx
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from eth_account import Account
from eth_account.messages import encode_typed_data

CLOB_BASE = "https://clob.polymarket.com"
CHAIN_ID = 137
AUTH_MESSAGE = "This message attests that I control the given wallet"
SIGNER_ADDRESS = os.getenv(
    "ALOHABOT_POLYMARKET_SIGNER_ADDRESS",
    "0xC9a322421D9107986A6Da226214D4e541ED9741C",
).strip()
STORE_PATH = Path(os.getenv(
    "ALOHABOT_POLYMARKET_AUTH_FILE",
    "/var/lib/aloha-bot/polymarket-auth.enc",
))
KEY_CREDENTIAL_NAME = "polymarket-auth-encryption-key"
CHALLENGE_TTL_SECONDS = 300
_challenges: dict[str, dict[str, Any]] = {}


def _encryption_key() -> bytes | None:
    raw_dir = os.getenv("CREDENTIALS_DIRECTORY", "").strip()
    if not raw_dir:
        return None
    directory = Path(raw_dir)
    try:
        target = directory / KEY_CREDENTIAL_NAME
        if target.is_symlink() or target.parent.resolve(strict=True) != directory.resolve(strict=True):
            return None
        raw = target.read_text(encoding="ascii").strip()
        try:
            key = bytes.fromhex(raw) if len(raw) == 64 else base64.b64decode(raw, validate=True)
        except (ValueError, TypeError):
            return None
        return key if len(key) == 32 else None
    except (OSError, UnicodeError, RuntimeError):
        return None


def encryption_ready() -> bool:
    return _encryption_key() is not None


def save_credentials(credentials: dict[str, str]) -> None:
    key = _encryption_key()
    if key is None:
        raise RuntimeError("Polymarket credential encryption key is not configured.")
    payload = json.dumps(credentials, separators=(",", ":"), sort_keys=True).encode()
    nonce = secrets.token_bytes(12)
    ciphertext = AESGCM(key).encrypt(nonce, payload, b"aloha-bot:polymarket-clob:v1")
    STORE_PATH.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = STORE_PATH.with_suffix(STORE_PATH.suffix + ".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(b"ALOHAPM1" + nonce + ciphertext)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, STORE_PATH)
        os.chmod(STORE_PATH, 0o600)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def load_credentials() -> dict[str, str] | None:
    key = _encryption_key()
    if key is None or not STORE_PATH.is_file():
        return None
    try:
        raw = STORE_PATH.read_bytes()
        if len(raw) < 8 + 12 + 16 or raw[:8] != b"ALOHAPM1":
            return None
        plaintext = AESGCM(key).decrypt(raw[8:20], raw[20:], b"aloha-bot:polymarket-clob:v1")
        payload = json.loads(plaintext)
        if not isinstance(payload, dict) or not all(
            isinstance(payload.get(name), str) and payload[name]
            for name in ("apiKey", "secret", "passphrase")
        ):
            return None
        return {name: payload[name] for name in ("apiKey", "secret", "passphrase")}
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None


def credentials_configured() -> bool:
    return load_credentials() is not None


def create_challenge() -> dict[str, Any]:
    if not encryption_ready():
        raise RuntimeError("Server-side encryption key is not configured.")
    now = int(time.time())
    challenge_id = secrets.token_urlsafe(32)
    typed_data = {
        "domain": {"name": "ClobAuthDomain", "version": "1", "chainId": CHAIN_ID},
        "types": {
            "EIP712Domain": [
                {"name": "name", "type": "string"},
                {"name": "version", "type": "string"},
                {"name": "chainId", "type": "uint256"},
            ],
            "ClobAuth": [
                {"name": "address", "type": "address"},
                {"name": "timestamp", "type": "string"},
                {"name": "nonce", "type": "uint256"},
                {"name": "message", "type": "string"},
            ],
        },
        "primaryType": "ClobAuth",
        "message": {
            "address": SIGNER_ADDRESS,
            "timestamp": str(now),
            "nonce": 0,
            "message": AUTH_MESSAGE,
        },
    }
    _challenges[challenge_id] = {"typed_data": typed_data, "created_at": now}
    for key, value in list(_challenges.items()):
        if now - int(value["created_at"]) > CHALLENGE_TTL_SECONDS:
            _challenges.pop(key, None)
    return {"challenge_id": challenge_id, "typed_data": typed_data, "expires_in_seconds": CHALLENGE_TTL_SECONDS}


async def authorize(signature: str, challenge_id: str) -> dict[str, Any]:
    challenge = _challenges.pop(challenge_id, None)
    if not challenge:
        raise ValueError("Authorization challenge is missing, expired, or already used.")
    typed_data = challenge["typed_data"]
    if int(time.time()) - int(challenge["created_at"]) > CHALLENGE_TTL_SECONDS:
        raise ValueError("Authorization challenge expired.")
    try:
        signable = encode_typed_data(full_message=typed_data)
        recovered = Account.recover_message(signable, signature=signature)
    except Exception as exc:
        raise ValueError("MetaMask signature could not be verified.") from exc
    if recovered.casefold() != SIGNER_ADDRESS.casefold():
        raise ValueError("The signature was produced by a different wallet address.")

    headers = {
        "POLY_ADDRESS": SIGNER_ADDRESS,
        "POLY_SIGNATURE": signature,
        "POLY_TIMESTAMP": typed_data["message"]["timestamp"],
        "POLY_NONCE": "0",
    }
    async with httpx.AsyncClient(timeout=20.0) as client:
        response = await client.post(f"{CLOB_BASE}/auth/api-key", headers=headers)
        if response.status_code in (400, 409):
            response = await client.get(f"{CLOB_BASE}/auth/derive-api-key", headers=headers)
        response.raise_for_status()
        body = response.json()

    credentials = {
        "apiKey": body.get("apiKey") or body.get("api_key") or body.get("key"),
        "secret": body.get("secret"),
        "passphrase": body.get("passphrase"),
    }
    if not all(isinstance(value, str) and value for value in credentials.values()):
        raise RuntimeError("Polymarket returned an incomplete API credential response.")
    save_credentials(credentials)
    return {
        "authenticated": True,
        "signer_address": recovered,
        "credential_storage": "encrypted_systemd_credential_key",
    }

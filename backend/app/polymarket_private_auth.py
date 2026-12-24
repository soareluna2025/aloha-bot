from __future__ import annotations

import asyncio
import base64
import json
import os
import hmac
import hashlib
import secrets
import time
from pathlib import Path
from typing import Any
from decimal import Decimal, InvalidOperation

import httpx
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from eth_account import Account
from eth_account.messages import encode_typed_data

CLOB_BASE = "https://clob.polymarket.com"
TRADES_ATTEMPTS = 3
TRADES_WINDOW_SECONDS = 86400
TRADES_RETRY_SECONDS = 2
CHAIN_ID = 137
DEPOSIT_WALLET_SIGNATURE_TYPE = 3
PROFILE_USERNAME = "Laganenze"
PROFILE_WALLET_ADDRESS = "0xe3de7d713fac453f61ff4cd6a82292d17ff33aca"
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
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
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
    except (OSError, ValueError, TypeError, json.JSONDecodeError, InvalidTag):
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


PRIVATE_ACCOUNT_SNAPSHOT: dict[str, Any] = {
    "status": "not_synced",
    "balance": None,
    "open_orders": None,
    "trades": None,
    "reserved_usdc": None,
    "available_usdc": None,
    "errors": [],
    "checked_at_utc": None,
    "message": "Datele private nu au fost sincronizate.",
}


def _l2_signature(secret: str, timestamp: str, method: str, request_path: str, body: str = "") -> str:
    try:
        secret_bytes = base64.urlsafe_b64decode(secret + "=" * (-len(secret) % 4))
    except Exception as exc:
        raise RuntimeError("Stored Polymarket API secret is invalid.") from exc
    message = f"{timestamp}{method.upper()}{request_path}{body}".encode("utf-8")
    digest = hmac.new(secret_bytes, message, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii")


def _l2_headers(credentials: dict[str, str], method: str, request_path: str, timestamp: str) -> dict[str, str]:
    return {
        "POLY_ADDRESS": SIGNER_ADDRESS,
        "POLY_SIGNATURE": _l2_signature(credentials["secret"], timestamp, method, request_path),
        "POLY_TIMESTAMP": timestamp,
        "POLY_API_KEY": credentials["apiKey"],
        "POLY_PASSPHRASE": credentials["passphrase"],
    }


async def _fetch_private_pages(
    client: httpx.AsyncClient,
    credentials: dict[str, str],
    endpoint: str,
    filters: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Read every cursor page using the SDK's endpoint-path HMAC contract."""
    rows: list[dict[str, Any]] = []
    cursor = "MA=="
    for _ in range(100):
        timestamp = str(int(time.time()))
        headers = _l2_headers(credentials, "GET", endpoint, timestamp)
        response = await client.get(
            f"{CLOB_BASE}{endpoint}",
            params={**(filters or {}), "next_cursor": cursor},
            headers=headers,
        )
        response.raise_for_status()
        payload = response.json()
        if isinstance(payload, list):
            rows.extend(item for item in payload if isinstance(item, dict))
            return rows
        if not isinstance(payload, dict):
            raise RuntimeError("Unexpected Polymarket private page response.")
        page = payload.get("data")
        if isinstance(page, list):
            rows.extend(item for item in page if isinstance(item, dict))
        next_cursor = payload.get("next_cursor")
        if not isinstance(next_cursor, str) or not next_cursor or next_cursor in {"LTE=", cursor}:
            return rows
        cursor = next_cursor
    raise RuntimeError("Polymarket private pagination exceeded the safety limit.")


def _reserved_buy_collateral(orders: list[dict[str, Any]]) -> Decimal | None:
    """Calculate USDC reserved by the unfilled remainder of BUY orders only."""
    reserved = Decimal("0")
    try:
        for order in orders:
            if str(order.get("side") or "").upper() != "BUY":
                continue
            price = Decimal(str(order.get("price")))
            original = Decimal(str(order.get("original_size", order.get("size"))))
            matched = Decimal(str(order.get("size_matched") or "0"))
            if not all(value.is_finite() and value >= 0 for value in (price, original, matched)):
                return None
            if matched > original:
                return None
            reserved += price * (original - matched)
    except (InvalidOperation, TypeError, ValueError):
        return None
    return reserved


async def read_wallet_total() -> Decimal | None:
    """The wallet total alone, in one read-only request; the full sync is too slow for a message."""
    credentials = load_credentials()
    if credentials is None:
        return None
    request_path = "/balance-allowance"
    async with httpx.AsyncClient(timeout=4.0) as client:
        response = await client.get(
            f"{CLOB_BASE}{request_path}",
            params={"asset_type": "COLLATERAL", "signature_type": DEPOSIT_WALLET_SIGNATURE_TYPE},
            headers=_l2_headers(credentials, "GET", request_path, str(int(time.time()))),
        )
        response.raise_for_status()
        raw = response.json().get("balance")
    return Decimal(str(raw)) / Decimal("1000000") if raw is not None else None


async def sync_private_account() -> dict[str, Any]:
    """Read-only CLOB account sync. This function never submits, cancels, or signs orders."""
    global PRIVATE_ACCOUNT_SNAPSHOT
    credentials = load_credentials()
    if credentials is None:
        return dict(PRIVATE_ACCOUNT_SNAPSHOT)
    import datetime

    values: dict[str, Any] = {}
    errors: list[str] = []
    async with httpx.AsyncClient(timeout=20.0) as client:
        try:
            request_path = "/balance-allowance"
            timestamp = str(int(time.time()))
            headers = _l2_headers(credentials, "GET", request_path, timestamp)
            response = await client.get(
                f"{CLOB_BASE}{request_path}",
                params={"asset_type": "COLLATERAL", "signature_type": DEPOSIT_WALLET_SIGNATURE_TYPE},
                headers=headers,
            )
            response.raise_for_status()
            values["balance"] = response.json()
        except (httpx.HTTPError, ValueError, RuntimeError) as exc:
            errors.append("balance")
            import logging
            logging.getLogger(__name__).warning(
                "Polymarket private balance sync failed: %s", type(exc).__name__
            )

        for name, endpoint in (("open_orders", "/data/orders"), ("trades", "/data/trades")):
            # The trade list is display only and Polymarket answers it with sporadic 500s.
            attempts = TRADES_ATTEMPTS if name == "trades" else 1
            for attempt in range(1, attempts + 1):
                try:
                    # Unfiltered /data/trades answers 500 for this account; the last day works.
                    filters = ({"after": str(int(time.time()) - TRADES_WINDOW_SECONDS)}
                               if name == "trades" else None)
                    values[name] = await _fetch_private_pages(
                        client, credentials, endpoint, filters
                    )
                    break
                except (httpx.HTTPError, RuntimeError, ValueError) as exc:
                    if attempt < attempts:
                        await asyncio.sleep(TRADES_RETRY_SECONDS)
                        continue
                    errors.append(name)
                    import logging
                    logging.getLogger(__name__).warning(
                        "Polymarket private %s sync failed: %s status=%s", name, type(exc).__name__,
                        getattr(getattr(exc, "response", None), "status_code", None),
                    )

    balance = values.get("balance")
    orders = values.get("open_orders")
    reserved = _reserved_buy_collateral(orders) if isinstance(orders, list) else None
    try:
        total_usdc = (
            Decimal(str(balance.get("balance"))) / Decimal("1000000")
            if isinstance(balance, dict) and balance.get("balance") is not None
            else None
        )
        available_usdc = (
            max(Decimal("0"), total_usdc - reserved)
            if total_usdc is not None and reserved is not None
            else None
        )
    except (InvalidOperation, TypeError, ValueError):
        total_usdc = None
        available_usdc = None

    snapshot = {
        "status": "connected" if {"balance", "open_orders"} <= values.keys() else ("partial" if values else "error"),
        "balance": balance if isinstance(balance, dict) else None,
        "open_orders": orders if isinstance(orders, list) else None,
        "trades": values["trades"] if isinstance(values.get("trades"), list) else PRIVATE_ACCOUNT_SNAPSHOT.get("trades"),
        "reserved_usdc": str(reserved) if reserved is not None else None,
        "available_usdc": str(available_usdc) if available_usdc is not None else None,
        "checked_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z"),
        "errors": errors,
        "message": (
            "Sincronizare privată CLOB read-only."
            if not errors else "Sincronizare privată parțială: " + ", ".join(errors)
        ),
    }
    PRIVATE_ACCOUNT_SNAPSHOT.clear()
    PRIVATE_ACCOUNT_SNAPSHOT.update(snapshot)
    return dict(PRIVATE_ACCOUNT_SNAPSHOT)

async def run_private_account_sync() -> None:
    import asyncio
    import logging
    logger = logging.getLogger(__name__)
    while True:
        try:
            if credentials_configured():
                await sync_private_account()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Polymarket private account sync cycle failed: %s", type(exc).__name__)
        await asyncio.sleep(60)

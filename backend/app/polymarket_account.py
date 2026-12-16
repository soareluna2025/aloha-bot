from __future__ import annotations

import httpx
from fastapi import APIRouter, HTTPException

from .polymarket_private_auth import (
    SIGNER_ADDRESS, PROFILE_WALLET_ADDRESS, PROFILE_USERNAME,
    PRIVATE_ACCOUNT_SNAPSHOT, authorize as authorize_private_account,
    create_challenge, credentials_configured, encryption_ready,
    sync_private_account,
)

router = APIRouter(tags=["Polymarket account"])


def account_status() -> dict:
    private = PRIVATE_ACCOUNT_SNAPSHOT
    balance = private.get("balance") if isinstance(private.get("balance"), dict) else {}
    orders = private.get("open_orders") if isinstance(private.get("open_orders"), list) else None
    trades = private.get("trades") if isinstance(private.get("trades"), list) else None
    total = None
    if balance.get("balance") is not None:
        try:
            total = float(balance["balance"]) / 1_000_000
        except (TypeError, ValueError):
            total = None
    return {
        "profile": {"username": PROFILE_USERNAME, "profile_wallet_address": PROFILE_WALLET_ADDRESS},
        "identity": {"signer_address": SIGNER_ADDRESS, "wallet_type": "POLY_PROXY"},
        "connection": {
            "authenticated": credentials_configured(),
            "status": private.get("status", "not_synced"),
            "checked_at_utc": private.get("checked_at_utc"),
        },
        "encryption_ready": encryption_ready(),
        "balance": {"total_usdc": total, "reserved_usdc": private.get("reserved_usdc"), "available_usdc": private.get("available_usdc")},
        "open_orders": {"count": len(orders) if orders is not None else None, "items": (orders or [])[:25]},
        "trades": {"count": len(trades) if trades is not None else None, "items": (trades or [])[:25]},
        "errors": private.get("errors", []),
    }


@router.get("/api/v1/polymarket/account/status")
async def get_account_status() -> dict:
    if credentials_configured():
        await sync_private_account()
    return account_status()


@router.post("/api/v1/polymarket/account/auth-challenge")
def get_auth_challenge() -> dict:
    try:
        return create_challenge()
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/api/v1/polymarket/account/authorize")
async def authorize_account(payload: dict) -> dict:
    signature = str(payload.get("signature") or "").strip() if isinstance(payload, dict) else ""
    challenge_id = str(payload.get("challenge_id") or "").strip() if isinstance(payload, dict) else ""
    if not signature or not challenge_id:
        raise HTTPException(status_code=422, detail="signature and challenge_id are required.")
    try:
        result = await authorize_private_account(signature, challenge_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except httpx.HTTPStatusError as exc:
        raise HTTPException(status_code=502, detail=f"Polymarket CLOB authorization failed (HTTP {exc.response.status_code}).") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="Polymarket CLOB could not be reached.") from exc
    await sync_private_account()
    return result

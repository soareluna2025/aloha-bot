from __future__ import annotations

import os

import httpx
from fastapi import APIRouter, HTTPException

from .polymarket_private_auth import (
    SIGNER_ADDRESS,
    authorize as authorize_private_account,
    create_challenge,
    credentials_configured,
    encryption_ready,
)
from .polymarket_secret_store import credential_status
from .polymarket_public_account import PolymarketPublicAccountSync

router = APIRouter(tags=["Polymarket account"])

DEFAULT_PROFILE_USERNAME = "Laganenze"
DEFAULT_PROFILE_WALLET_ADDRESS = "0xe3de7d713fac453f61ff4cd6a82292d17ff33aca"
PUBLIC_ACCOUNT_SYNC = PolymarketPublicAccountSync()


def account_status(public_snapshot: dict | None = None) -> dict:
    """Expose public account data and the independently verified private-auth state."""
    username = os.getenv("ALOHABOT_POLYMARKET_PROFILE_USERNAME", DEFAULT_PROFILE_USERNAME).strip() or DEFAULT_PROFILE_USERNAME
    profile_wallet_address = os.getenv(
        "ALOHABOT_POLYMARKET_PROFILE_WALLET_ADDRESS", DEFAULT_PROFILE_WALLET_ADDRESS
    ).strip() or DEFAULT_PROFILE_WALLET_ADDRESS

    public = public_snapshot or {}
    public_status = str(public.get("status") or "not_synced")
    public_connected = public_status == "connected"
    private_authenticated = credentials_configured()
    positions = public.get("positions") if isinstance(public.get("positions"), list) else None
    activity = public.get("activity") if isinstance(public.get("activity"), list) else None
    trades = public.get("trades") if isinstance(public.get("trades"), list) else None
    pnl = public.get("pnl") if isinstance(public.get("pnl"), dict) else {}
    portfolio_value = public.get("portfolio_value") if isinstance(public.get("portfolio_value"), dict) else {}
    profile_stats = public.get("profile_stats") if isinstance(public.get("profile_stats"), dict) else None

    return {
        "schema_version": 3,
        "integration_stage": "private_clob_authenticated" if private_authenticated else "public_data_sync",
        "connector_enabled": private_authenticated,
        "profile": {
            "username": username,
            "profile_wallet_address": profile_wallet_address,
            "profile_wallet_address_kind": "profile_proxy_wallet_unverified",
            "profile_wallet_warning": "Adresă asociată profilului Polymarket; nu o folosi ca adresă de depunere.",
        },
        "identity": {
            "signer_address": SIGNER_ADDRESS,
            "wallet_type": "unverified",
            "identity_status": "signer_configured_not_wallet_type_verified",
        },
        "connection": {
            "status": "connected" if private_authenticated else (
                "partial" if public_status == "partial" or public_connected else (
                    "error" if public_status == "error" else "not_connected"
                )
            ),
            "authenticated": private_authenticated,
            "checked_at_utc": public.get("checked_at_utc"),
        },
        "credential_storage": {
            **credential_status(),
            "private_auth_encryption_ready": encryption_ready(),
            "private_auth_credentials_present": private_authenticated,
        },
        "authentication": {
            "clob_credentials": "configured" if private_authenticated else "not_configured",
            "relayer_credentials": "not_configured",
            "session_key": "not_configured",
            "method": "metamask_eip712" if private_authenticated else "not_authenticated",
        },
        "account_data": {
            "balance": {
                "status": "not_synced",
                "asset": "USDC",
                "total": None,
                "available": None,
                "allowance": None,
                "message": "Autentificarea CLOB este separată de sincronizarea soldului privat.",
            },
            "portfolio_value": {
                "status": "synced" if public.get("portfolio_value") is not None else "not_synced",
                "total": portfolio_value.get("value"),
                "asset": "USD",
            },
            "positions": {
                "status": "synced" if positions is not None else "not_synced",
                "count": len(positions) if positions is not None else None,
                "items": (positions or [])[:20],
            },
            "open_orders": {"status": "not_synced", "count": None, "items": []},
            "activity": {
                "status": "synced" if activity is not None else "not_synced",
                "count": len(activity) if activity is not None else None,
                "items": (activity or [])[:20],
            },
            "trades": {
                "status": "synced" if trades is not None else "not_synced",
                "count": len(trades) if trades is not None else None,
                "items": (trades or [])[:20],
            },
            "pnl_history": {
                "status": "synced" if pnl.get("points") is not None else "not_synced",
                "interval": pnl.get("interval"),
                "fidelity": pnl.get("fidelity"),
                "points": (pnl.get("points") or [])[-365:],
            },
            "profile_stats": profile_stats,
        },
        "permissions": {
            "read_account": private_authenticated,
            "read_public_account": public_connected,
            "read_balance": False,
            "read_positions": positions is not None,
            "read_orders": False,
            "read_activity": activity is not None,
            "place_orders": False,
            "cancel_orders": False,
        },
        "safety": {
            "real_order_execution_enabled": False,
            "fund_transfers_enabled": False,
        },
        "message": (
            "Autorizarea privată CLOB este activă. Sincronizarea soldului și ordinelor private trebuie verificată separat."
            if private_authenticated else
            public.get("message") or "Datele publice sunt disponibile; autorizarea privată Polymarket nu a fost încă efectuată."
        ),
    }


@router.get("/api/v1/polymarket/account/status")
def get_polymarket_account_status() -> dict:
    return account_status(PUBLIC_ACCOUNT_SYNC.snapshot())


@router.post("/api/v1/polymarket/account/auth-challenge")
def get_private_auth_challenge() -> dict:
    try:
        return create_challenge()
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/api/v1/polymarket/account/authorize")
async def authorize_private_account(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="Invalid authorization payload.")
    signature = str(payload.get("signature") or "").strip()
    challenge_id = str(payload.get("challenge_id") or "").strip()
    if not signature or not challenge_id:
        raise HTTPException(status_code=422, detail="signature and challenge_id are required.")
    try:
        result = await authorize_private_account(signature, challenge_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except httpx.HTTPStatusError as exc:
        # Never expose response bodies: they may contain credential or account details.
        raise HTTPException(status_code=502, detail=f"Polymarket CLOB authorization failed (HTTP {exc.response.status_code}).") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="Polymarket CLOB could not be reached.") from exc
    return result

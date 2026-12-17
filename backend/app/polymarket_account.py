from __future__ import annotations

import os
import httpx
from decimal import Decimal, InvalidOperation
from fastapi import APIRouter, Depends, HTTPException

from .api_auth import require_api_token
from .polymarket_secret_store import credential_status
from .polymarket_public_account import PolymarketPublicAccountSync
from .polymarket_private_auth import (
    SIGNER_ADDRESS,
    PRIVATE_ACCOUNT_SNAPSHOT, authorize as authorize_private_account,
    create_challenge, credentials_configured, encryption_ready,
    sync_private_account,
)

router = APIRouter(tags=["Polymarket account"], dependencies=[Depends(require_api_token)])

DEFAULT_PROFILE_USERNAME = "Laganenze"
DEFAULT_PROFILE_WALLET_ADDRESS = "0xe3de7d713fac453f61ff4cd6a82292d17ff33aca"
DEFAULT_SIGNER_ADDRESS = "0xC9a322421D9107986A6Da226214D4e541ED9741C"


def _real_order_execution_configured() -> bool:
    value = os.getenv("ALOHABOT_REAL_ORDER_EXECUTION_ENABLED", "1").strip().lower()
    return value in {"1", "true", "yes", "on"}
PUBLIC_ACCOUNT_SYNC = PolymarketPublicAccountSync()


def _public_account_status(public_snapshot: dict | None = None) -> dict:
    """Expose public wallet data without implying private CLOB authentication."""
    username = os.getenv(
        "ALOHABOT_POLYMARKET_PROFILE_USERNAME", DEFAULT_PROFILE_USERNAME
    ).strip() or DEFAULT_PROFILE_USERNAME
    profile_wallet_address = os.getenv(
        "ALOHABOT_POLYMARKET_PROFILE_WALLET_ADDRESS",
        DEFAULT_PROFILE_WALLET_ADDRESS,
    ).strip() or DEFAULT_PROFILE_WALLET_ADDRESS

    public = public_snapshot or {}
    public_status = str(public.get("status") or "not_synced")
    public_connected = public_status == "connected"
    positions = public.get("positions") if isinstance(public.get("positions"), list) else None
    activity = public.get("activity") if isinstance(public.get("activity"), list) else None
    trades = public.get("trades") if isinstance(public.get("trades"), list) else None
    pnl = public.get("pnl") if isinstance(public.get("pnl"), dict) else {}
    portfolio_value = public.get("portfolio_value") if isinstance(public.get("portfolio_value"), dict) else {}
    profile_stats = public.get("profile_stats") if isinstance(public.get("profile_stats"), dict) else None

    return {
        "schema_version": 2,
        "integration_stage": "public_data_sync",
        "connector_enabled": False,
        "profile": {
            "username": username,
            "profile_wallet_address": profile_wallet_address,
            "profile_wallet_address_kind": "deposit_wallet",
            "profile_wallet_warning": (
                "Adresa portofelului asociat contului. Nu o folosi ca adresă de depunere; "
                "depunerile se inițiază din fluxul Deposit al Polymarket."
            ),
        },
        "identity": {
            "signer_address": DEFAULT_SIGNER_ADDRESS,
            "wallet_type": "DEPOSIT_WALLET",
            "identity_status": "known_from_profile_not_authenticated",
        },
        "connection": {
            "status": "connected" if public_connected else (
                "partial" if public_status == "partial" else (
                    "error" if public_status == "error" else "not_connected"
                )
            ),
            "authenticated": False,
            "checked_at_utc": public.get("checked_at_utc"),
        },
        "credential_storage": credential_status(),
        "authentication": {
            "clob_credentials": "not_configured",
            "relayer_credentials": "not_configured",
            "session_key": "not_configured",
        },
        "account_data": {
            "balance": {
                "status": "not_synced",
                "asset": "USDC",
                "total": None,
                "available": None,
                "allowance": None,
                "message": "Soldul cash disponibil necesită autentificare CLOB; nu este dedus din valoarea pozițiilor.",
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
            "read_account": False,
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
            public.get("message")
            or "Sincronizarea publică nu a început încă. Soldul cash și ordinele private necesită autentificare separată."
        ),
    }


def _micro_units(value: object) -> float | None:
    try:
        number = Decimal(str(value)) / Decimal("1000000")
        return float(number) if number.is_finite() else None
    except (InvalidOperation, TypeError, ValueError):
        return None


def account_status(public_snapshot: dict | None = None) -> dict:
    """Combine public profile data with authenticated, read-only CLOB account data."""
    result = _public_account_status(public_snapshot)
    private = PRIVATE_ACCOUNT_SNAPSHOT
    authenticated = credentials_configured()
    private_status = str(private.get("status") or "not_synced")
    owner_key = (result.get("credential_storage") or {}).get("credentials") or {}
    owner_key_configured = owner_key.get("polymarket-owner-private-key") is True
    connector_ready = authenticated and owner_key_configured and private_status == "connected"

    result["integration_stage"] = "private_auth" if authenticated else "private_auth_available"
    result["profile"]["profile_wallet_address_kind"] = "deposit_wallet"
    result["identity"]["signer_address"] = SIGNER_ADDRESS
    result["identity"]["wallet_type"] = "DEPOSIT_WALLET"
    result["identity"]["signature_type"] = 3
    # The configured Owner Signer + Deposit Wallet identity is re-verified by the SDK
    # during the read-only START preflight; this architecture does not use a Session Key.
    result["identity"]["identity_status"] = "configured" if connector_ready else "known_from_profile_not_authenticated"

    connection = result["connection"]
    connection["authenticated"] = authenticated
    connection["checked_at_utc"] = private.get("checked_at_utc") or connection.get("checked_at_utc")
    if authenticated:
        connection["status"] = (
            private_status if private_status in {"connected", "partial", "error"}
            else "authenticated"
        )

    authentication = result["authentication"]
    authentication["clob_credentials"] = "configured" if authenticated else "not_configured"
    authentication["relayer_credentials"] = authentication.get("relayer_credentials", "not_configured")
    authentication["session_key"] = "not_required" if connector_ready else "not_configured"
    authentication["relayer_credentials"] = "not_required" if connector_ready else "not_configured"

    data = result["account_data"]
    raw_balance = private.get("balance") if isinstance(private.get("balance"), dict) else None
    raw_orders = private.get("open_orders") if isinstance(private.get("open_orders"), list) else None
    raw_trades = private.get("trades") if isinstance(private.get("trades"), list) else None
    total = _micro_units(raw_balance.get("balance")) if raw_balance else None
    allowance_values = raw_balance.get("allowances") if raw_balance else None
    allowance = None
    if isinstance(allowance_values, dict):
        parsed = [value for value in (_micro_units(v) for v in allowance_values.values()) if value is not None]
        allowance = max(parsed) if parsed else None

    data["balance"] = {
        "status": "synced" if total is not None else "not_synced",
        "asset": "USDC",
        "total": total,
        "available": float(private["available_usdc"]) if private.get("available_usdc") is not None else None,
        "reserved": float(private["reserved_usdc"]) if private.get("reserved_usdc") is not None else None,
        "allowance": allowance,
        "message": private.get("message") or "Soldul privat CLOB nu este sincronizat.",
    }
    data["open_orders"] = {
        "status": "synced" if raw_orders is not None else "not_synced",
        "count": len(raw_orders) if raw_orders is not None else None,
        "items": (raw_orders or [])[:25],
    }
    if raw_trades is not None:
        data["trades"] = {
            "status": "synced",
            "count": len(raw_trades),
            "items": raw_trades[:25],
        }

    permissions = result["permissions"]
    permissions["read_account"] = authenticated
    permissions["read_balance"] = total is not None
    permissions["read_orders"] = raw_orders is not None
    permissions["read_trades"] = raw_trades is not None
    permissions["read_positions"] = data["positions"]["status"] == "synced"
    permissions["read_activity"] = data["activity"]["status"] == "synced"
    # These are connector capabilities; START still runs the live SDK safety preflight.
    permissions["place_orders"] = connector_ready
    permissions["cancel_orders"] = connector_ready
    result["connector_enabled"] = connector_ready
    result["safety"]["real_order_execution_enabled"] = connector_ready and _real_order_execution_configured()
    result["private_sync"] = {
        "status": private_status,
        "checked_at_utc": private.get("checked_at_utc"),
        "errors": private.get("errors", []),
    }
    if authenticated:
        result["message"] = private.get("message") or "Autentificare CLOB configurată; sincronizarea privată este în așteptare."
    return result


@router.get("/api/v1/polymarket/account/sdk-identity")
async def verify_polymarket_sdk_identity() -> dict:
    """Perform an explicitly requested, read-only SDK identity and balance check."""
    from .polymarket_deposit_wallet import PolymarketDepositWalletSDK

    sdk = None
    try:
        sdk = await PolymarketDepositWalletSDK.connect_from_server_credentials()
        balance = await sdk.get_collateral_balance_allowance()
        balance_data = (
            balance.model_dump(mode="json", by_alias=True)
            if hasattr(balance, "model_dump") else balance
        )
        return {
            "identity_verified": True,
            "signer_address": sdk.signer_address,
            "wallet_address": sdk.wallet_address,
            "wallet_type": sdk.wallet_type,
            "balance_base_units": balance_data,
            "read_only": True,
        }
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="Deposit Wallet SDK verification failed or is not configured.",
        ) from exc
    finally:
        if sdk is not None:
            await sdk.close()


@router.get("/api/v1/polymarket/account/status")
def get_polymarket_account_status() -> dict:
    return account_status(PUBLIC_ACCOUNT_SYNC.snapshot())


@router.post("/api/v1/polymarket/account/auth-challenge")
def get_polymarket_auth_challenge() -> dict:
    try:
        return create_challenge()
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/api/v1/polymarket/account/authorize")
async def authorize_polymarket_account(payload: dict) -> dict:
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
        raise HTTPException(
            status_code=502,
            detail=f"Polymarket CLOB authorization failed (HTTP {exc.response.status_code}).",
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="Polymarket CLOB could not be reached.") from exc
    await sync_private_account()
    return result

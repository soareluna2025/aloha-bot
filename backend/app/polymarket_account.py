from __future__ import annotations

import os
import httpx
from decimal import Decimal, InvalidOperation
from fastapi import APIRouter, Depends, HTTPException

from .account_positions import fresh_pnl_points, fresh_positions_and_activity
from .api_auth import require_api_token
from .polymarket_secret_store import credential_status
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
def connectivity_status(account: dict) -> dict:
    """Dashboard connectivity row for the private Polymarket account (CLOB sync)."""
    connection = account.get("connection") or {}
    status = str(connection.get("status") or "")
    if connection.get("authenticated") is not True:
        state = "disconnected"
    elif status == "connected":
        state = "connected"
    elif status == "partial":
        state = "degraded"
    else:
        state = "error"
    return {"status": state, "checked_at_utc": connection.get("checked_at_utc")}


def _micro_units(value: object) -> float | None:
    try:
        number = Decimal(str(value)) / Decimal("1000000")
        return float(number) if number.is_finite() else None
    except (InvalidOperation, TypeError, ValueError):
        return None


def _total_pnl(points: list | None) -> float | None:
    """All-time PnL from the newest point: economic PnL, else realized plus unrealized."""
    if points is None:
        return None
    if not points:
        return 0.0  # a wallet that never traded has no points
    last = points[-1]
    try:
        value = last.get("economic_pnl")
        if value is None:
            value = Decimal(str(last["realized_pnl"])) + Decimal(str(last.get("unrealized_pnl") or 0))
        number = Decimal(str(value))
        return float(number) if number.is_finite() else None
    except (InvalidOperation, KeyError, TypeError, ValueError, AttributeError):
        return None


def for_screen(status: dict) -> dict:
    """The same account with short lists: inside the server every position and order counts, a page shows a few."""
    data = dict(status.get("account_data") or {})
    for name, most in (("positions", 20), ("open_orders", 25)):
        if data.get(name):
            data[name] = {**data[name], "items": (data[name].get("items") or [])[:most]}
    return {**status, "account_data": data}


def account_status() -> dict:
    """Return only authenticated private Deposit Wallet account data."""
    private = PRIVATE_ACCOUNT_SNAPSHOT
    authenticated = credentials_configured()
    private_status = str(private.get("status") or "not_synced")
    stored = credential_status()
    owner_key = (stored.get("credentials") or {}) if isinstance(stored, dict) else {}
    owner_key_configured = owner_key.get("polymarket-owner-private-key") is True
    connector_ready = authenticated and owner_key_configured and private_status == "connected"
    raw_balance = private.get("balance") if isinstance(private.get("balance"), dict) else None
    raw_orders = private.get("open_orders") if isinstance(private.get("open_orders"), list) else None
    raw_trades = private.get("trades") if isinstance(private.get("trades"), list) else None
    fresh_positions, fresh_activity = fresh_positions_and_activity()
    positions = private.get("positions") if isinstance(private.get("positions"), list) else fresh_positions
    activity = private.get("activity") if isinstance(private.get("activity"), list) else fresh_activity
    pnl_points = fresh_pnl_points()
    total_pnl = _total_pnl(pnl_points)
    total = _micro_units(raw_balance.get("balance")) if raw_balance else None
    allowance_values = raw_balance.get("allowances") if raw_balance else None
    allowance = None
    if isinstance(allowance_values, dict):
        parsed = [value for value in (_micro_units(v) for v in allowance_values.values()) if value is not None]
        allowance = max(parsed) if parsed else None
    return {
        "schema_version": 2,
        "integration_stage": "private_deposit_wallet",
        "connector_enabled": connector_ready,
        "profile": {
            "username": os.getenv("ALOHABOT_POLYMARKET_PROFILE_USERNAME", DEFAULT_PROFILE_USERNAME).strip() or DEFAULT_PROFILE_USERNAME,
            "profile_wallet_address": os.getenv("ALOHABOT_POLYMARKET_PROFILE_WALLET_ADDRESS", DEFAULT_PROFILE_WALLET_ADDRESS).strip() or DEFAULT_PROFILE_WALLET_ADDRESS,
            "profile_wallet_address_kind": "deposit_wallet",
            "profile_wallet_warning": None,
        },
        "identity": {
            "signer_address": SIGNER_ADDRESS or DEFAULT_SIGNER_ADDRESS,
            "wallet_type": "DEPOSIT_WALLET",
            "signature_type": 3,
            "identity_status": "configured" if connector_ready else "known_from_profile_not_authenticated",
        },
        "connection": {
            "status": private_status if private_status in {"connected", "partial", "error"} else ("authenticated" if authenticated else "not_connected"),
            "authenticated": authenticated,
            "checked_at_utc": private.get("checked_at_utc"),
        },
        "credential_storage": stored,
        "authentication": {
            "clob_credentials": "configured" if authenticated else "not_configured",
            "relayer_credentials": "not_required",
            "session_key": "not_required",
        },
        "account_data": {
            "balance": {
                "status": "synced" if total is not None else "not_synced",
                "asset": "USDC",
                "total": total,
                "available": float(private["available_usdc"]) if private.get("available_usdc") is not None else None,
                "reserved": float(private["reserved_usdc"]) if private.get("reserved_usdc") is not None else None,
                "allowance": allowance,
                "message": private.get("message") or "Soldul privat nu este sincronizat.",
            },
            "portfolio_value": {"status": "not_synced", "total": None, "asset": "USD"},
            "positions": {"status": "synced" if positions is not None else "not_synced", "count": len(positions) if positions is not None else None, "items": positions or []},
            "open_orders": {"status": "synced" if raw_orders is not None else "not_synced", "count": len(raw_orders) if raw_orders is not None else None, "items": raw_orders or []},
            "activity": {"status": "synced" if activity is not None else "not_synced", "count": len(activity) if activity is not None else None, "items": (activity or [])[:20]},
            "trades": {"status": "synced" if raw_trades is not None else "not_synced", "count": len(raw_trades) if raw_trades is not None else None, "items": (raw_trades or [])[:25]},
            "pnl_history": {
                "status": "synced" if pnl_points is not None else "not_synced",
                "interval": "all", "fidelity": "1d", "points": pnl_points or [],
            },
            "total_pnl": {"status": "synced" if total_pnl is not None else "not_synced", "value": total_pnl},
            "profile_stats": None,
        },
        "permissions": {
            "read_account": authenticated,
            "read_balance": total is not None,
            "read_positions": positions is not None,
            "read_orders": raw_orders is not None,
            "read_activity": activity is not None,
            "read_trades": raw_trades is not None,
            "place_orders": connector_ready,
            "cancel_orders": connector_ready,
        },
        "safety": {
            "real_order_execution_enabled": connector_ready and _real_order_execution_configured(),
            "fund_transfers_enabled": False,
        },
        "private_sync": {
            "status": private_status,
            "checked_at_utc": private.get("checked_at_utc"),
            "errors": private.get("errors", []),
        },
        "message": private.get("message") or "Sincronizarea contului privat Deposit Wallet este în așteptare.",
    }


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
    return for_screen(account_status())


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

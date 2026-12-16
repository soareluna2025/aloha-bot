from __future__ import annotations

import os
from fastapi import APIRouter

from .polymarket_secret_store import credential_status
from .polymarket_public_account import PolymarketPublicAccountSync

router = APIRouter(tags=["Polymarket account"])

DEFAULT_PROFILE_USERNAME = "Laganenze"
DEFAULT_PROFILE_WALLET_ADDRESS = "0xe3de7d713fac453f61ff4cd6a82292d17ff33aca"
DEFAULT_SIGNER_ADDRESS = "0xC9a322421D9107986A6Da226214D4e541ED9741C"
PUBLIC_ACCOUNT_SYNC = PolymarketPublicAccountSync()


def account_status(public_snapshot: dict | None = None) -> dict:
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


@router.get("/api/v1/polymarket/account/status")
def get_polymarket_account_status() -> dict:
    return account_status(PUBLIC_ACCOUNT_SYNC.snapshot())

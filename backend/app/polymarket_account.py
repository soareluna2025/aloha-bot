from __future__ import annotations

import os
from fastapi import APIRouter

router = APIRouter(tags=["Polymarket account"])

DEFAULT_PROFILE_USERNAME = "Laganenze"
DEFAULT_PROFILE_WALLET_ADDRESS = "0xe3de7d713fac453f61ff4cd6a82292d17ff33aca"


def account_status() -> dict:
    """
    Return the stable dashboard contract for the future authenticated account adapter.

    This scaffold deliberately performs no network requests, wallet inspection,
    signing, credential derivation, balance reads, or order operations.
    """
    username = os.getenv(
        "ALOHABOT_POLYMARKET_PROFILE_USERNAME", DEFAULT_PROFILE_USERNAME
    ).strip() or DEFAULT_PROFILE_USERNAME
    profile_wallet_address = os.getenv(
        "ALOHABOT_POLYMARKET_PROFILE_WALLET_ADDRESS",
        DEFAULT_PROFILE_WALLET_ADDRESS,
    ).strip() or DEFAULT_PROFILE_WALLET_ADDRESS

    return {
        "schema_version": 1,
        "integration_stage": "scaffold_only",
        "connector_enabled": False,
        "profile": {
            "username": username,
            "profile_wallet_address": profile_wallet_address,
            "profile_wallet_address_kind": "profile_api_only",
            "profile_wallet_warning": (
                "Adresă asociată profilului pentru utilizare API; nu este adresă de depunere. "
                "Nu trimite fonduri la această adresă."
            ),
        },
        "identity": {
            "signer_address": None,
            "wallet_type": "unverified",
            "identity_status": "pending",
        },
        "connection": {
            "status": "not_connected",
            "authenticated": False,
            "checked_at_utc": None,
        },
        "credential_storage": credential_status(),\n        "authentication": {
            "clob_credentials": "not_configured",
            "relayer_credentials": "not_configured",
            "session_key": "not_configured",
        },
        "account_data": {
            "balance": {
                "status": "not_synced",
                "asset": None,
                "total": None,
                "available": None,
                "allowance": None,
            },
            "positions": {"status": "not_synced", "count": None, "items": []},
            "open_orders": {"status": "not_synced", "count": None, "items": []},
            "activity": {"status": "not_synced", "count": None, "items": []},
        },
        "permissions": {
            "read_account": False,
            "read_balance": False,
            "read_positions": False,
            "read_orders": False,
            "read_activity": False,
            "place_orders": False,
            "cancel_orders": False,
        },
        "safety": {
            "real_order_execution_enabled": False,
            "fund_transfers_enabled": False,
        },
        "message": (
            "Mediul de integrare este pregătit structural. Conectarea contului și "
            "sincronizarea datelor nu au fost încă implementate."
        ),
    }


@router.get("/api/v1/polymarket/account/status")
def get_polymarket_account_status() -> dict:
    return account_status()

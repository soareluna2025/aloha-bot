from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

READY_CREDENTIAL_STATES = {"configured", "ready", "active"}
READY_SESSION_STATES = {"active", "authorized", "ready"}
REQUIRED_PERMISSIONS = (
    "read_account",
    "read_balance",
    "read_positions",
    "read_orders",
    "read_activity",
    "place_orders",
    "cancel_orders",
)


def polymarket_account_readiness(
    account: dict[str, Any], *, allow_zero_collateral: bool = False,
) -> tuple[bool, list[str]]:
    """Fail-closed readiness gate; existing LIVE positions may resume without free USDC."""
    blockers: list[str] = []
    if account.get("connector_enabled") is not True:
        blockers.append("polymarket_connector_disabled")

    identity = account.get("identity") or {}
    signer = str(identity.get("signer_address") or "")
    if (
        len(signer) != 42
        or not signer.startswith("0x")
        or any(char not in "0123456789abcdefABCDEF" for char in signer[2:])
        or identity.get("wallet_type") in (None, "", "unverified")
    ):
        blockers.append("polymarket_identity_unverified")
    if identity.get("identity_status") not in {"verified", "ready"}:
        blockers.append("polymarket_identity_not_verified")

    connection = account.get("connection") or {}
    if connection.get("status") != "connected" or connection.get("authenticated") is not True:
        blockers.append("polymarket_not_authenticated")

    authentication = account.get("authentication") or {}
    if authentication.get("clob_credentials") not in READY_CREDENTIAL_STATES:
        blockers.append("polymarket_clob_credentials_missing")
    if authentication.get("session_key") not in READY_SESSION_STATES:
        blockers.append("polymarket_session_key_not_active")

    account_data = account.get("account_data") or {}
    balance = account_data.get("balance") or {}
    if balance.get("status") != "synced":
        blockers.append("polymarket_balance_not_synced")
    if not balance.get("asset") or balance.get("total") is None or balance.get("available") is None:
        blockers.append("polymarket_balance_incomplete")
    if balance.get("allowance") is None and not allow_zero_collateral:
        blockers.append("polymarket_allowance_unverified")
    try:
        total = Decimal(str(balance.get("total")))
        available = Decimal(str(balance.get("available")))
        allowance = Decimal(str(balance.get("allowance"))) if balance.get("allowance") is not None else Decimal("0")
        if not all(value.is_finite() for value in (total, available, allowance)):
            raise InvalidOperation
    except (InvalidOperation, TypeError, ValueError):
        blockers.append("polymarket_balance_values_invalid")
    else:
        if not allow_zero_collateral and (total <= 0 or available <= 0):
            blockers.append("polymarket_available_balance_empty")
        if not allow_zero_collateral and balance.get("allowance") is not None and allowance <= 0:
            blockers.append("polymarket_allowance_zero")

    for key, code in (
        ("positions", "polymarket_positions_not_synced"),
        ("open_orders", "polymarket_orders_not_synced"),
        ("activity", "polymarket_activity_not_synced"),
    ):
        if (account_data.get(key) or {}).get("status") != "synced":
            blockers.append(code)

    permissions = account.get("permissions") or {}
    for permission in REQUIRED_PERMISSIONS:
        if permissions.get(permission) is not True:
            blockers.append("polymarket_permission_missing:" + permission)

    safety = account.get("safety") or {}
    if safety.get("real_order_execution_enabled") is not True:
        blockers.append("real_order_execution_not_enabled")
    if safety.get("fund_transfers_enabled") is not False:
        blockers.append("fund_transfers_must_remain_disabled")

    return not blockers, blockers


def bot_dashboard_status(
    database: Any, account: dict[str, Any], engine_available: bool = False,
    start_in_progress: bool = False,
) -> dict[str, Any]:
    with database.connection() as conn:
        bot = conn.execute("SELECT state, message FROM live_engine_control WHERE id=1").fetchone()
        position = conn.execute(
            """SELECT 1 FROM positions p
               JOIN live_position_metadata pm ON pm.position_id=p.id
               WHERE p.status IN ('pending_entry','open','partially_filled','closing')
               LIMIT 1"""
        ).fetchone()
    account_ready, blockers = polymarket_account_readiness(
        account, allow_zero_collateral=position is not None,
    )
    if not engine_available:
        blockers.append("trading_engine_not_implemented")

    state = str(bot["state"]) if bot else "stopped"
    if bot is None:
        blockers.append("live_engine_control_missing")
    return {
        "state": state,
        "message": str(bot["message"]) if bot else "Motorul de tranzacționare nu este activ.",
        "can_start": (
            bot is not None and state == "stopped" and account_ready
            and engine_available and not start_in_progress
        ),
        # STOP stays available while a START is still synchronizing, so it can cancel it.
        "can_stop": state == "running" or start_in_progress,
        "start_in_progress": start_in_progress,
        "account_ready": account_ready,
        "trading_engine_available": engine_available,
        "start_blockers": blockers,
        "trading_engine_active": state == "running",
        "match_monitoring_active": state == "running",
        "position_open": position is not None,
    }

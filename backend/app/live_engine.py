from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from polymarket.errors import RequestRejectedError

LIVE_ORDER_NOT_FOUND_GRACE_SECONDS = 120

from .live_trading import (
    SHARE_DUST, collect_fills_for_order, is_trade_for_order, parse_order_response, shares_in_trade, trade_status,
)
from .reconciliation import describe_error, is_definite_refusal, resolve_unknown_order, wallet_holds


def _reconciliation_grace_elapsed(order: dict[str, Any], reconciled_at_utc: str) -> bool:
    return _grace_since(order.get("submitted_at_utc"), reconciled_at_utc)


def _grace_since(submitted_at: Any, reconciled_at_utc: str) -> bool:
    try:
        submitted = datetime.fromisoformat(str(submitted_at).replace("Z", "+00:00"))
        reconciled = datetime.fromisoformat(reconciled_at_utc.replace("Z", "+00:00"))
        if submitted.tzinfo is None:
            submitted = submitted.replace(tzinfo=timezone.utc)
        if reconciled.tzinfo is None:
            reconciled = reconciled.replace(tzinfo=timezone.utc)
        return (
            reconciled.astimezone(timezone.utc) - submitted.astimezone(timezone.utc)
        ).total_seconds() >= LIVE_ORDER_NOT_FOUND_GRACE_SECONDS
    except (TypeError, ValueError):
        return False


def _response_payload(response: Any) -> dict[str, Any]:
    if hasattr(response, "model_dump"):
        value = response.model_dump(mode="json")
        return value if isinstance(value, dict) else {"response_type": type(response).__name__}
    if isinstance(response, dict):
        return dict(response)
    return {
        "ok": getattr(response, "ok", None),
        "order_id": getattr(response, "order_id", None),
        "status": getattr(response, "status", None),
        "code": getattr(response, "code", None),
        "message": getattr(response, "message", None),
        "making_amount": str(getattr(response, "making_amount", "")),
        "taking_amount": str(getattr(response, "taking_amount", "")),
        "trade_ids": list(getattr(response, "trade_ids", ()) or ()),
    }


async def submit_persisted_order(
    database: Any,
    sdk: Any,
    *,
    order_id: str,
    order_arguments: dict[str, Any],
    side: str,
    now_utc: str,
    allow_stopping: bool = False,
) -> dict[str, Any]:
    """Sign, persist the pre-POST boundary, then post exactly once.

    A signing failure is a definite no-submit. Any exception after the durable
    submission boundary is ambiguous and must be reconciled before another order.
    """
    if side not in {"BUY", "SELL"}:
        raise ValueError("LIVE order side must be BUY or SELL")
    try:
        create = sdk.create_limit_order if "price" in order_arguments else sdk.create_market_order
        signed_order = await create(**order_arguments)
    except Exception as exc:
        database.mark_live_order_submission(
            order_id, status="rejected", exchange_order_id=None,
            response={"stage": "sign", "error_type": type(exc).__name__},
            submitted_at_utc=now_utc, error=f"signing_failed:{type(exc).__name__}",
        )
        return {"status": "rejected", "reason": "signing_failed"}

    try:
        database.mark_live_order_submission_started(
            order_id, now_utc, allow_stopping=allow_stopping,
        )
    except Exception as exc:
        database.mark_live_order_submission(
            order_id, status="rejected", exchange_order_id=None,
            response={"stage": "pre_post", "error_type": type(exc).__name__},
            submitted_at_utc=now_utc,
            error=f"submission_blocked_before_post:{type(exc).__name__}",
        )
        return {"status": "rejected", "reason": "submission_blocked_before_post"}
    try:
        response = await sdk.post_order(signed_order)
    except Exception as exc:
        detail = describe_error(exc)
        if is_definite_refusal(exc):
            database.mark_live_order_submission(
                order_id, status="rejected", exchange_order_id=None,
                response={"stage": "post", "accepted": False, **detail},
                submitted_at_utc=now_utc,
                error=f"post_rejected:{detail.get('message') or detail['error_type']}",
            )
            return {"status": "rejected", "reason": detail.get("message") or "post_rejected"}
        database.mark_live_order_submission(
            order_id, status="submission_unknown", exchange_order_id=None,
            response={"stage": "post", **detail},
            submitted_at_utc=now_utc, error=f"post_outcome_unknown:{type(exc).__name__}",
            outcome_unknown=True,
        )
        return {"status": "submission_unknown", "reason": type(exc).__name__}

    try:
        parsed = parse_order_response(response, side)  # type: ignore[arg-type]
    except Exception as exc:
        database.mark_live_order_submission(
            order_id, status="submission_unknown", exchange_order_id=None,
            response={"stage": "parse_response", "error_type": type(exc).__name__,
                      "response": _response_payload(response)},
            submitted_at_utc=now_utc, error=f"response_unparseable:{type(exc).__name__}",
            outcome_unknown=True,
        )
        return {"status": "submission_unknown", "reason": "response_unparseable"}

    if not parsed["accepted"]:
        database.mark_live_order_submission(
            order_id, status="rejected", exchange_order_id=None,
            response={"accepted": False, "code": parsed["code"],
                      "message": parsed["message"]},
            submitted_at_utc=now_utc, error=str(parsed.get("code") or "rejected"),
        )
        return {"status": "rejected", "reason": parsed.get("code")}

    exchange_order_id = str(parsed.get("order_id") or "")
    if not exchange_order_id:
        database.mark_live_order_submission(
            order_id, status="submission_unknown", exchange_order_id=None,
            response={"stage": "accepted_without_order_id",
                      "response": _response_payload(response)},
            submitted_at_utc=now_utc, error="accepted_response_missing_order_id",
            outcome_unknown=True,
        )
        return {"status": "submission_unknown", "reason": "missing_order_id"}

    database.mark_live_order_submission(
        order_id, status="submitted", exchange_order_id=exchange_order_id,
        response={
            "accepted": True, "status": parsed["status"],
            "shares": str(parsed["shares"]),
            "gross_collateral": str(parsed["gross_collateral"]),
            "average_price": str(parsed["average_price"]),
            "trade_ids": list(parsed["trade_ids"]),
        },
        submitted_at_utc=now_utc,
    )
    return {"status": "submitted", "exchange_order_id": exchange_order_id}


async def _close_failed_order(
    database: Any, sdk: Any, order: dict[str, Any], *, reconciled_at_utc: str,
) -> dict[str, Any]:
    """All that this order traded was cancelled by Polymarket. For a BUY the wallet must agree: no shares."""
    if str(order.get("side") or "").upper() == "BUY" and await wallet_holds(sdk, str(order.get("asset_id") or "")):
        return {"status": "unresolved" if _reconciliation_grace_elapsed(order, reconciled_at_utc) else "pending",
                "reason": "wallet_holds_shares_of_a_failed_trade"}
    database.mark_live_order_reconciled_without_fill(
        order["id"], final_status="no_fill", reconciled_at_utc=reconciled_at_utc,
    )
    return {"status": "no_fill", "reason": "trades_failed"}


async def reconcile_persisted_order(
    database: Any,
    sdk: Any,
    order: dict[str, Any],
    *,
    reconciled_at_utc: str,
) -> dict[str, Any]:
    """Reconcile one known exchange order using complete trades and wallet-order pages."""
    exchange_order_id = str(order.get("exchange_order_id") or "")
    asset_id = str(order.get("asset_id") or "")
    condition_id = str(order.get("condition_id") or "")
    side = str(order.get("side") or "").upper()
    if not exchange_order_id:
        if str(order.get("status") or "") == "pending_submit" and not order.get("submitted_at_utc"):
            # The durable pre-POST boundary was never crossed; no network submission occurred.
            database.mark_live_order_reconciled_without_fill(
                order["id"], final_status="no_fill", reconciled_at_utc=reconciled_at_utc,
            )
            return {"status": "no_fill", "reason": "crashed_before_post_boundary"}
        # Posted without an answer: ask Polymarket what it has before deciding.
        return await resolve_unknown_order(
            database, sdk, order, reconciled_at_utc=reconciled_at_utc,
        )
    if not asset_id or not condition_id or side not in {"BUY", "SELL"}:
        return {"status": "unresolved", "reason": "persisted_order_identity_incomplete"}

    # Both paginators must finish before absence can be treated as evidence.
    # Filter by market only: a resting order can be filled against a buyer of the OTHER outcome,
    # and then the trade carries that asset id. Fills are still selected by our order id.
    trades = await sdk.list_account_trades_all(market=condition_id)
    open_orders = await sdk.list_wallet_open_orders_all()
    is_open = any(str(getattr(item, "id", item.get("id") if isinstance(item, dict) else "")) == exchange_order_id
                  for item in open_orders)

    try:
        exchange_order = await sdk.get_order(exchange_order_id)
    except RequestRejectedError as exc:
        if getattr(exc, "status", None) != 404:
            raise
        exchange_order = None

    # What Polymarket cancelled leaves the books (once) and is never booked again, whatever an older answer says.
    known_failed, failed, retrying = database.failed_trades(), {}, False
    for trade in trades:
        if not is_trade_for_order(trade, exchange_order_id):
            continue
        trade_id = str(trade.get("id") if isinstance(trade, dict) else trade.id)
        if trade_status(trade) == "FAILED" or trade_id in known_failed:
            failed[trade_id] = shares_in_trade(trade, exchange_order_id)
            database.drop_failed_trade(order["id"], trade_id, reconciled_at_utc)
        elif trade_status(trade) == "RETRYING":
            retrying = True
    total_failed = sum(failed.values(), Decimal("0"))
    # Another trade of the same order may not be listed yet: it gets the usual time to appear.
    failed_is_all = all(_grace_since(known_failed.get(item), reconciled_at_utc) for item in failed)
    trades = [trade for trade in trades
              if str(trade.get("id") if isinstance(trade, dict) else trade.id) not in failed]
    fills = collect_fills_for_order(
        trades, exchange_order_id, side, (order.get("request_json") or {}).get("fee"), order)  # type: ignore[arg-type]
    fill_rows = [
        {
            "trade_id": item.trade_id, "side": item.side,
            "shares": str(item.shares), "price": str(item.price),
            "fee": str(item.fee), "filled_at_utc": item.filled_at, "status": item.status,
        }
        for item in fills
    ]
    total_filled = sum((item.shares for item in fills), Decimal("0"))

    if is_open:
        if fill_rows:
            database.record_live_order_fills(order["id"], fill_rows, reconciled_at_utc)
        return {"status": "pending", "reason": "exchange_order_still_open",
                "filled_shares": str(total_filled)}
    if retrying:
        # It may still go through or fail: until then the order is neither finished nor sent again.
        if fill_rows:
            database.record_live_order_fills(order["id"], fill_rows, reconciled_at_utc)
        return {"status": "pending", "reason": "trade_still_settling", "filled_shares": str(total_filled)}

    if exchange_order is None:
        response_data = order.get("response_json") or {}
        expected_shares = Decimal(str(response_data.get("shares") or "0"))
        expected_trade_ids = {
            str(item) for item in (response_data.get("trade_ids") or ())
        }
        observed_trade_ids = {str(item.trade_id) for item in fills} | set(failed)
        accounted = total_filled + total_failed
        grace_elapsed = _reconciliation_grace_elapsed(order, reconciled_at_utc)
        requested = order.get("request_json") or {}
        complete = "size" in requested and accounted > Decimal(str(requested["size"])) - SHARE_DUST
        if failed and not complete and not failed_is_all:
            grace_elapsed = False
        if (failed and not fill_rows and (complete or grace_elapsed)
                and expected_shares - accounted < SHARE_DUST and not expected_trade_ids - observed_trade_ids):
            return await _close_failed_order(database, sdk, order, reconciled_at_utc=reconciled_at_utc)
        if "size" in requested and fill_rows and (complete or grace_elapsed):
            terminal = "filled" if complete and not failed else "cancelled"
            database.record_live_order_fills(
                order["id"], fill_rows, reconciled_at_utc, terminal_status=terminal,
            )
            return {"status": "reconciled", "reason": terminal, "filled_shares": str(total_filled)}
        if "size" in requested and fill_rows:
            database.record_live_order_fills(order["id"], fill_rows, reconciled_at_utc)
            return {"status": "pending", "reason": "resting_order_fills_settling",
                    "filled_shares": str(total_filled)}
        if fill_rows:
            # Persist every authenticated fill even when the response/trade index disagrees.
            # The order remains locked until the complete fill set is proven.
            database.record_live_order_fills(order["id"], fill_rows, reconciled_at_utc)
            if expected_shares <= 0:
                return {"status": "unresolved", "reason": "submitted_order_amount_missing"}
            if total_filled - expected_shares >= SHARE_DUST:
                return {"status": "unresolved", "reason": "fills_exceed_submitted_order_amount"}
            missing_trade_ids = expected_trade_ids - observed_trade_ids
            if expected_shares - accounted >= SHARE_DUST or missing_trade_ids:
                if not grace_elapsed:
                    return {"status": "pending", "reason": "account_trades_not_yet_complete",
                            "expected_shares": str(expected_shares),
                            "observed_fills": str(total_filled),
                            "missing_trade_ids": sorted(missing_trade_ids)}
                return {"status": "unresolved", "reason": "accepted_response_fill_not_fully_reconciled",
                        "expected_shares": str(expected_shares),
                        "observed_fills": str(total_filled),
                        "missing_trade_ids": sorted(missing_trade_ids)}
            database.record_live_order_fills(
                order["id"], fill_rows, reconciled_at_utc, terminal_status="filled",
            )
            return {"status": "reconciled", "reason": "filled",
                    "filled_shares": str(total_filled)}
        if str(order.get("status") or "") == "pending_submit":
            database.mark_live_order_reconciled_without_fill(
                order["id"], final_status="no_fill", reconciled_at_utc=reconciled_at_utc,
            )
            return {"status": "no_fill", "reason": "crashed_before_post_boundary"}
        if expected_shares > 0 or expected_trade_ids:
            if not grace_elapsed:
                return {"status": "pending", "reason": "accepted_fill_not_yet_visible_in_account_trades"}
            return {"status": "unresolved", "reason": "accepted_response_fill_missing_from_account_trades",
                    "expected_shares": str(expected_shares),
                    "expected_trade_ids": sorted(expected_trade_ids)}
        if not grace_elapsed:
            return {"status": "pending", "reason": "exchange_order_not_found_within_grace_period"}
        database.mark_live_order_reconciled_without_fill(
            order["id"], final_status="no_fill", reconciled_at_utc=reconciled_at_utc,
        )
        return {"status": "no_fill", "reason": "order_absent_after_reconciliation_grace"}

    matched = Decimal(str(getattr(exchange_order, "size_matched", "0")))
    original = Decimal(str(getattr(exchange_order, "original_size", "0")))
    if matched < 0 or original < 0 or matched - original >= SHARE_DUST:
        return {"status": "unresolved", "reason": "exchange_order_amounts_invalid"}
    # Polymarket may or may not count a failed trade as matched. A trade it names but does not list yet is waited for.
    named = {str(item) for item in getattr(exchange_order, "associate_trades", None) or ()}
    unseen = named - set(failed) - {item.trade_id for item in fills} if failed else set()
    unclear = (failed and not failed_is_all and matched - total_filled >= SHARE_DUST
               and original - total_filled - total_failed >= SHARE_DUST)
    if matched - total_filled - total_failed >= SHARE_DUST or unseen or unclear:
        if fill_rows:
            database.record_live_order_fills(order["id"], fill_rows, reconciled_at_utc)
        return {"status": "pending", "reason": "account_trades_not_yet_complete",
                "matched_shares": str(matched), "observed_fills": str(total_filled)}
    if total_filled - matched >= SHARE_DUST:
        return {"status": "unresolved", "reason": "account_trades_exceed_order_matched_amount"}
    if failed and not fill_rows and (matched >= SHARE_DUST or total_failed > original - SHARE_DUST):
        return await _close_failed_order(database, sdk, order, reconciled_at_utc=reconciled_at_utc)
    if not fill_rows:
        terminal_status = str(getattr(exchange_order, "status", "") or "").upper()
        # MATCHED with nothing matched: what it traded has failed, and it is no longer in the market.
        ended = ("CANCEL", "EXPIRED", "REJECTED", "FAILED", "UNMATCHED", *(("MATCHED",) if failed else ()))
        if not any(word in terminal_status for word in ended):
            return {"status": "pending", "reason": "zero_fill_order_not_confirmed_terminal"}
        if failed:
            return await _close_failed_order(database, sdk, order, reconciled_at_utc=reconciled_at_utc)
        database.mark_live_order_reconciled_without_fill(
            order["id"], final_status="no_fill", reconciled_at_utc=reconciled_at_utc,
        )
        return {"status": "no_fill", "reason": terminal_status.lower()}
    terminal = "filled" if original > 0 and total_filled > original - SHARE_DUST else "cancelled"
    database.record_live_order_fills(
        order["id"], fill_rows, reconciled_at_utc, terminal_status=terminal,
    )
    return {"status": "reconciled", "reason": terminal,
            "filled_shares": str(total_filled)}

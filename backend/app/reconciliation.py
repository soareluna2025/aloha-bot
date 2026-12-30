"""Make the local database agree with what Polymarket actually holds.

Reads only from Polymarket and writes only to the local database. No order is signed or posted.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from polymarket.errors import RequestRejectedError

from .live_trading import LiveFill, parse_account_trade, parse_order_fill

# Time given to Polymarket to show an order or its trades before absence counts as proof.
UNKNOWN_ORDER_GRACE_SECONDS = 120
SHARE_DUST = Decimal("0.01")
_CLOCK_SKEW_SECONDS = 5
# Trade prices are derived from amounts: 0.99 can arrive as 0.98999999.
_PRICE_TOLERANCE = Decimal("0.0001")


def _plain(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    return dict(getattr(value, "__dict__", {}))


def _number(value: Any) -> Decimal | None:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return result if result.is_finite() else None


def _asset(data: dict[str, Any]) -> str:
    return str(data.get("asset_id") or data.get("token_id") or "")


def _time(value: Any) -> datetime | None:
    text = str(value or "")
    try:
        if text.isdigit():
            number = int(text)
            return datetime.fromtimestamp(number / 1000 if number > 10**11 else number, timezone.utc)
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (ValueError, OverflowError, OSError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def describe_error(exc: BaseException) -> dict[str, Any]:
    """Everything the SDK says about a failure, without long hex values (keys, signatures)."""
    detail: dict[str, Any] = {"error_type": type(exc).__name__}
    for name in ("status", "code", "restriction"):
        value = getattr(exc, name, None)
        if value is not None:
            detail[name] = value if isinstance(value, (int, str)) else str(value)
    message = re.sub(r"(0x)?[0-9a-fA-F]{40,}", "<ascuns>", str(exc)).strip()
    if message:
        detail["message"] = message[:300]
    return detail


def is_definite_refusal(exc: BaseException) -> bool:
    """HTTP 400 from the order endpoint: Polymarket read the order and did not accept it."""
    return (isinstance(exc, RequestRejectedError) and getattr(exc, "status", None) == 400
            and "duplicat" not in str(exc).casefold())


def our_legs(trade: Any, wallet: str, fee_rule: Any = None) -> list[tuple[str, str, LiveFill]]:
    """``(order_id, asset_id, fill)`` for this account's side(s) of one account trade."""
    data = _plain(trade)
    status = str(data.get("status") or "").upper()
    if status.endswith(("FAILED", "RETRYING")):
        return []
    role = str(data.get("trader_side") or "").upper()
    if role == "TAKER":
        order_id = str(data.get("taker_order_id") or "")
        return [(order_id, _asset(data), parse_account_trade(data, fee_rule))] if order_id else []
    legs = []
    if role == "MAKER" and wallet:
        for maker in data.get("maker_orders") or ():
            maker = _plain(maker)
            if str(maker.get("maker_address") or "").casefold() != wallet.casefold():
                continue
            order_id = str(maker.get("order_id") or "")
            fill = parse_order_fill({**data, "taker_order_id": "", "maker_orders": [maker]}, order_id, fee_rule)
            if order_id and fill is not None:
                legs.append((order_id, _asset(maker), fill))
    return legs


async def resolve_unknown_order(
    database: Any, sdk: Any, order: dict[str, Any], *, reconciled_at_utc: str,
) -> dict[str, Any]:
    """Decide what happened to a posted order for which no exchange ID came back."""
    submitted = _time(order.get("submitted_at_utc"))
    now = _time(reconciled_at_utc)
    asset_id = str(order.get("asset_id") or "")
    condition_id = str(order.get("condition_id") or "")
    side = str(order.get("side") or "").upper()
    request = order.get("request_json") or {}
    price = _number(request.get("price"))
    size = _number(request.get("size") or request.get("shares"))
    if not (submitted and now and asset_id and condition_id and side in {"BUY", "SELL"}):
        return {"status": "unresolved", "reason": "persisted_order_identity_incomplete"}
    age = (now - submitted).total_seconds()

    known = database.live_exchange_order_ids()
    resting = []
    for item in await sdk.list_wallet_open_orders_all():
        data = _plain(item)
        if (str(data.get("id") or "") not in known and _asset(data) == asset_id
                and str(data.get("side") or "").upper() == side
                and price is not None and _number(data.get("price")) == price
                and size is not None and _number(data.get("original_size")) == size):
            created = _time(data.get("created_at"))
            if created is None:
                return {"status": "unresolved", "reason": "matching_open_order_of_unknown_age"}
            # An older identical order was placed by someone else.
            if (created - submitted).total_seconds() >= -_CLOCK_SKEW_SECONDS:
                resting.append(str(data.get("id")))
    if len(resting) == 1:
        database.adopt_live_exchange_order_id(order["id"], resting[0], reconciled_at_utc)
        return {"status": "pending", "reason": "found_resting_on_polymarket"}
    if resting:
        return {"status": "unresolved", "reason": "several_matching_open_orders"}
    if age < UNKNOWN_ORDER_GRACE_SECONDS:
        return {"status": "pending", "reason": "waiting_for_polymarket"}

    wallet = str(getattr(sdk, "wallet_address", "") or "")
    recorded = database.recorded_fill_ids()
    matched: set[str] = set()
    for trade in await sdk.list_account_trades_all(market=condition_id):
        data = _plain(trade)
        when = _time(data.get("matched_at") or data.get("match_time"))
        if str(data.get("id") or "") in recorded:
            continue
        if when is not None and (when - submitted).total_seconds() < -_CLOCK_SKEW_SECONDS:
            continue
        status = str(data.get("status") or "").upper()
        if status.endswith("FAILED"):
            continue
        if status.endswith("RETRYING"):
            return {"status": "pending", "reason": "trade_still_settling"}
        legs = our_legs(data, wallet)
        if not legs and str(data.get("trader_side") or "").upper() == "MAKER":
            return {"status": "unresolved", "reason": "maker_trade_cannot_be_attributed"}
        for order_id, leg_asset, fill in legs:
            within_limit = price is None or (fill.price >= price - _PRICE_TOLERANCE if side == "SELL"
                                             else fill.price <= price + _PRICE_TOLERANCE)
            if order_id not in known and leg_asset in {asset_id, ""} and fill.side == side and within_limit:
                matched.add(order_id)
    if len(matched) == 1:
        database.adopt_live_exchange_order_id(order["id"], matched.pop(), reconciled_at_utc)
        return {"status": "pending", "reason": "found_in_account_trades"}
    if matched:
        return {"status": "unresolved", "reason": "several_matching_trades"}
    if side == "BUY":
        for item in await sdk.list_positions_all():
            data = _plain(item)
            held = _number(data.get("current_size"))
            if _asset(data) == asset_id and held is not None and held >= SHARE_DUST:
                return {"status": "unresolved", "reason": "wallet_holds_shares_without_a_trade"}
    database.mark_live_order_reconciled_without_fill(
        order["id"], final_status="no_fill", reconciled_at_utc=reconciled_at_utc,
    )
    return {"status": "no_fill", "reason": "not_on_polymarket"}


async def record_outside_sales(
    database: Any, sdk: Any, position: dict[str, Any], *, now_utc: str,
) -> list[LiveFill]:
    """Record SELL trades of this position that the engine did not place (sold by hand)."""
    asset_id = str(position.get("asset_id") or "")
    condition_id = str(position.get("condition_id") or "")
    opened = _time(position.get("created_at_utc"))
    if not asset_id or not condition_id or opened is None:
        return []
    wallet = str(getattr(sdk, "wallet_address", "") or "")
    known = database.live_exchange_order_ids()
    recorded = database.recorded_fill_ids()
    sales: dict[str, list[LiveFill]] = {}
    for trade in await sdk.list_account_trades_all(market=condition_id):
        data = _plain(trade)
        when = _time(data.get("matched_at") or data.get("match_time"))
        if when is None or (when - opened).total_seconds() < -_CLOCK_SKEW_SECONDS:
            continue
        for order_id, leg_asset, fill in our_legs(data, wallet, position.get("fee_rule")):
            if (fill.side == "SELL" and leg_asset == asset_id and order_id not in known
                    and fill.trade_id not in recorded):
                sales.setdefault(fill.trade_id, []).append(fill)

    remaining = _number(position.get("filled_shares")) or Decimal("0")
    added = []
    for trade_id, parts in sorted(sales.items(), key=lambda item: item[1][0].filled_at):
        total = sum((part.shares for part in parts), Decimal("0"))
        shares = min(total, remaining)
        if shares <= 0:
            break
        price = sum((part.shares * part.price for part in parts), Decimal("0")) / total
        price = price.quantize(Decimal("0.000001"))
        fee = sum((part.fee for part in parts), Decimal("0")) * shares / total
        when = _time(parts[0].filled_at)
        sold_at = when.astimezone(timezone.utc).isoformat().replace("+00:00", "Z") if when else now_utc
        fill = LiveFill(trade_id, "SELL", shares, price, fee, sold_at)
        row = {"trade_id": trade_id, "side": "SELL", "shares": str(shares), "price": str(price),
               "fee": str(fee), "filled_at_utc": sold_at}
        intent = database.prepare_live_external_sell_intent(
            position_id=str(position["id"]), asset_id=asset_id, fill=row, now_utc=now_utc,
        )
        if not intent.get("order_id"):
            continue
        database.record_live_order_fills(intent["order_id"], [row], now_utc, terminal_status="filled")
        remaining -= shares
        added.append(fill)
    return added


async def find_redeem_transaction(sdk: Any, position: dict[str, Any]) -> str | None:
    """Hash of the redemption Polymarket recorded for this position; None when there is none."""
    condition_id = str(position.get("condition_id") or "")
    opened = _time(position.get("created_at_utc"))
    if not condition_id or opened is None:
        return None
    for item in await sdk.list_market_redeems(condition_id):
        data = _plain(item)
        when = _time(data.get("timestamp"))
        amount = _number(data.get("amount"))
        tx_hash = str(data.get("transaction_hash") or "")
        if (str(data.get("type") or "").upper() == "REDEEM" and tx_hash
                and str(data.get("condition_id") or "").casefold() == condition_id.casefold()
                and amount is not None and amount > 0
                and when is not None and (when - opened).total_seconds() >= -_CLOCK_SKEW_SECONDS):
            return tx_hash
    return None

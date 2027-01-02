"""Fail-closed LIVE trading primitives.

This module contains deterministic planning and SDK response reconciliation helpers.
It deliberately does not start a worker or submit orders on import.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_DOWN, ROUND_HALF_UP
from typing import Any, Literal

from .paper import (
    EntryDecision,
    evaluate_entry_candidate,
    polymarket_fee_calculator,
)
from .price_steps import limit_x100

LIVE_MAX_QUOTE_AGE_SECONDS = 15
LIVE_TAKE_PROFIT_PRICE = Decimal("0.99")
USDC_BASE_UNITS = Decimal("1000000")
# Shares are traded in steps of 0.01: a smaller difference is rounding, 0.01 or more is a real one.
SHARE_DUST = Decimal("0.01")


@dataclass(frozen=True)
class LiveFill:
    trade_id: str
    side: Literal["BUY", "SELL"]
    shares: Decimal
    price: Decimal
    fee: Decimal
    filled_at: str
    status: str | None = None   # where the trade is on its way to the chain; only CONFIRMED is the end of it


def trade_status(trade: Any) -> str:
    """MATCHED, MINED, CONFIRMED, RETRYING (not moved yet, will be) or FAILED (never moved, never will)."""
    value = trade.get("status") if isinstance(trade, dict) else getattr(trade, "status", None)
    return str(getattr(value, "value", value) or "").upper().removeprefix("TRADE_STATUS_")


def _decimal(value: Any) -> Decimal | None:
    try:
        result = Decimal(str(value))
        return result if result.is_finite() else None
    except (InvalidOperation, TypeError, ValueError):
        return None


def collateral_usdc_from_base_units(value: Any) -> Decimal:
    """SDK collateral balance is an integer base-unit amount (six decimals)."""
    if isinstance(value, bool):
        raise ValueError("collateral balance must be integer base units")
    try:
        raw = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("collateral balance must be integer base units") from exc
    if raw < 0:
        raise ValueError("collateral balance cannot be negative")
    return Decimal(raw) / USDC_BASE_UNITS


def resolve_stake_budget(settings: dict[str, Any], available_balance: Decimal) -> Decimal:
    """FIXED never scales down, except for a few cents missing in the wallet; UNLIMITED uses all available collateral to cents."""
    if not available_balance.is_finite() or available_balance <= 0:
        raise ValueError("available collateral must be positive")
    mode = settings.get("stake_mode")
    if mode == "fixed":
        amount = _decimal(settings.get("stake_amount_usdc"))
        if amount is None or amount != amount.to_integral_value() or amount < 1 or amount > 5000:
            raise ValueError("fixed stake must be an integer from 1 to 5000 USDC")
        if available_balance >= amount:
            return amount
        # Only the cents that the wallet itself lacks (see LiveTradingEngine._maybe_buy) make the stake smaller.
        if amount - available_balance > (_decimal(settings.get("stake_may_miss")) or Decimal("0")):
            raise ValueError("available collateral is below the saved fixed stake")
        return available_balance.quantize(Decimal("0.01"), rounding=ROUND_DOWN)
    if mode == "unlimited":
        # The SDK order amount is cent-precision; retain sub-cent dust rather than
        # rounding up and risking an overdraft.
        budget = available_balance.quantize(Decimal("0.01"), rounding=ROUND_DOWN)
        if budget <= 0:
            raise ValueError("available collateral is below one cent")
        return budget
    raise ValueError("unknown stake mode")


# One cent above the price of its lambda a BUY already goes out: it rests at that price, without a fee, and is
# in the queue when the market comes down (owner's rule; on 2 January 2027 goals came while the bot only watched).
LIMIT_BUY_TRIGGER_OFFSET = Decimal("0.01")
# A market at or under that price is taken at once. The order is one cent above the ask, never above the price of its lambda:
# it fills at the ask, and a one-cent move while the order travels does not lose it.
BETTER_PRICE_MARGIN = Decimal("0.01")
SHARE_STEP = Decimal("0.01")


@dataclass(frozen=True)
class LimitEntryPlan:
    decision: EntryDecision
    price: Decimal
    size: Decimal
    asset_id: str
    waits: bool = False  # True = the market is up to one cent above: the order rests at its price
    cost: Decimal = Decimal("0")  # the most this order can take, fee included


def limit_buy_price(settings: dict[str, Any], match: dict[str, Any], tick_size: Decimal) -> Decimal | None:
    """The price of this match's lambda step, rounded DOWN to the market price grid; None without a lambda."""
    limit = limit_x100(settings, match)
    if limit is None:
        return None
    return (Decimal(limit) / Decimal("10000") / tick_size).to_integral_value(rounding=ROUND_DOWN) * tick_size


def best_entry_price(limit: Decimal, ask: Decimal, tick: Decimal) -> Decimal | None:
    """Where a BUY goes when the best ask is ``ask``; None while the market is more than one cent above ``limit``."""
    if ask > limit + LIMIT_BUY_TRIGGER_OFFSET:
        return None
    if ask > limit:
        return limit
    return (min(limit, ask + BETTER_PRICE_MARGIN) / tick).to_integral_value(rounding=ROUND_DOWN) * tick


def stake_setting(settings: dict[str, Any]) -> str:
    """The STAKE chosen by the owner, saved with each BUY so that only a real change cancels it."""
    mode = str(settings.get("stake_mode"))
    return f"fixed:{settings.get('stake_amount_usdc')}" if mode == "fixed" else mode


def plan_limit_entry(
    match: dict[str, Any], market: dict[str, Any] | None, settings: dict[str, Any],
    available_balance: Decimal, now: Any = None,
) -> LimitEntryPlan:
    """The BUY for one match, never above the price of its lambda.

    Market at or under that price: taken at once, the taker fee fits in the stake.
    Market up to one cent above it: the same order rests at that price and pays no fee. It is not "post-only":
    if the market comes down while it travels it must fill, not be refused. So its size leaves room for the fee too.
    """
    if not isinstance(market, dict):
        raise ValueError("matched market data is required")
    book = market.get("book") if isinstance(market.get("book"), dict) else {}
    tick = _decimal(book.get("tick_size"))
    if tick is None or not Decimal("0") < tick < Decimal("1"):
        raise ValueError("authoritative market tick size is missing or invalid")
    limit = limit_buy_price(settings, match, tick)
    decision = evaluate_entry_candidate(
        match, market, now, max_live_minute=int(settings["exclude_minute"]),
        min_live_minute=int(settings["min_minute"]),
        max_entry_price=Decimal("1") if limit is None else limit + LIMIT_BUY_TRIGGER_OFFSET,
        max_quote_age_seconds=LIVE_MAX_QUOTE_AGE_SECONDS,
    )
    price = limit or Decimal("0")

    def rejected(reason: str) -> LimitEntryPlan:
        return LimitEntryPlan(EntryDecision(
            decision.source_match_id, False, reason, decision.kickoff_utc,
            decision.fixture_id, decision.best_ask), price, Decimal("0"), "")

    if not decision.eligible:
        return LimitEntryPlan(decision, price, Decimal("0"), "")
    if limit is None:
        return rejected("lambda_missing")
    asset_id = str(market.get("yes_asset_id") or "")
    if not asset_id:
        raise ValueError("authorized YES asset ID is missing")
    budget = resolve_stake_budget(settings, available_balance)
    price = best_entry_price(limit, decision.best_ask, tick)
    cost = _cost_per_share(price, market.get("fee_info"))
    if cost is None:
        return rejected("fee_schedule_unknown")
    size = (budget / cost).quantize(SHARE_STEP, rounding=ROUND_DOWN)
    minimum = _decimal(book.get("min_order_size"))
    if minimum is None or minimum <= 0:
        return rejected("minimum_order_size_unknown")
    if size < minimum:
        return rejected("stake_below_polymarket_minimum")
    return LimitEntryPlan(decision, price, size, asset_id, decision.best_ask > limit, cost * size)


def _cost_per_share(price: Decimal, fee_info: Any) -> Decimal | None:
    """The most one share can cost up to ``price`` when it is taken at once: price plus fee."""
    info = fee_info if isinstance(fee_info, dict) else {}
    rate, exponent = _decimal(info.get("rate")), _decimal(info.get("exponent"))
    if info.get("supported") is not True or rate is None or exponent is None or rate < 0 or exponent < 0:
        return None
    return price + rate * (price * (Decimal("1") - price)) ** exponent


def build_limit_arguments(
    asset_id: str, side: Literal["BUY", "SELL"], price: Decimal, size: Decimal,
    *, post_only: bool | None = None,
) -> dict[str, Any]:
    if not asset_id or side not in {"BUY", "SELL"} or not Decimal("0") < price < Decimal("1") or size <= 0:
        raise ValueError("invalid limit order")
    return {"asset_id": asset_id, "side": side, "price": str(price), "size": str(size),
            "post_only": side == "BUY" if post_only is None else post_only}


def trade_fee(rule: Any, shares: Decimal, price: Decimal, *, maker: bool) -> Decimal | None:
    """The fee of one fill from the market's own rule (``fee_info``); None when the rule is unknown.

    A resting order pays nothing unless the rule says that makers pay as well.
    """
    info = rule if isinstance(rule, dict) else {}
    rate, exponent = _decimal(info.get("rate")), _decimal(info.get("exponent"))
    if info.get("supported") is not True or rate is None or exponent is None or rate < 0 or exponent < 0:
        return None
    if price == 1 or (maker and info.get("taker_only") is not False):
        return Decimal("0")  # at 1 $ the fee curve rate * p * (1-p) is zero
    return polymarket_fee_calculator(rate, exponent)(price, shares)


_PRICE_SLACK = Decimal("0.0001")


def _price_from_makers(data: dict[str, Any], side: str, shares: Decimal) -> Decimal | None:
    """Average price of our taker trade from the orders it was matched with; None unless they cover it."""
    filled = gross = Decimal("0")
    for maker in data.get("maker_orders") or ():
        if not isinstance(maker, dict):
            maker = maker.model_dump(mode="json") if hasattr(maker, "model_dump") else vars(maker)
        amount, price = _decimal(maker.get("matched_amount")), _decimal(maker.get("price"))
        maker_side = str(maker.get("side") or "").upper()
        if (amount is None or amount <= 0 or price is None or not 0 < price < 1
                or maker_side not in {"BUY", "SELL"}):
            return None
        filled += amount
        # Same side as ours: the maker traded the OTHER outcome, whose price is the complement.
        gross += amount * (1 - price if maker_side == side else price)
    return gross / filled if filled > 0 and abs(filled - shares) <= Decimal("0.01") else None


def _taker_price(data: dict[str, Any], side: str, shares: Decimal, order: dict[str, Any] | None) -> Decimal:
    """The price of our taker trade, also when Polymarket reports one that is not below 1 $.

    A sale at 99.9 cents after a goal can be reported as 1 $ (1 January 2027, Norwich - Lincoln). The
    exact price then comes from the matched orders or from the answer to our own order. Either one is
    used only if it agrees with the order's limit, or, without an order, with the reported price.
    """
    reported = _decimal(data.get("price"))
    if reported is not None and 0 < reported < 1:
        return reported
    limit = _decimal(((order or {}).get("request_json") or {}).get("price"))
    answer = (order or {}).get("response_json") or {}
    answered = _decimal(answer.get("average_price")) if (_decimal(answer.get("shares")) or 0) > 0 else None
    for price in (_price_from_makers(data, side, shares), answered):
        if price is None or not 0 < price < 1:
            continue
        if limit is not None:
            fits = price >= limit - _PRICE_SLACK if side == "SELL" else price <= limit + _PRICE_SLACK
        else:
            fits = reported is not None and abs(price - reported) <= Decimal("0.01")
        if fits:
            return price.quantize(Decimal("0.000001"))
    if reported == 1 and side == "SELL":
        return reported
    raise ValueError(f"account trade price is invalid: {str(data.get('price'))[:20]}")


def parse_order_fill(
    trade: Any, order_id: str, fee_rule: Any = None, order: dict[str, Any] | None = None,
) -> LiveFill | None:
    """Our part of one account trade.

    As TAKER the trade-level fields are ours. As MAKER (a resting order) they describe the other
    party, so our side, price and amount come from the matching ``maker_orders`` entry.
    """
    data = trade.model_dump(mode="json") if hasattr(trade, "model_dump") else dict(trade)
    if str(data.get("taker_order_id") or "") == order_id:
        return parse_account_trade(trade, fee_rule, order)
    for maker in data.get("maker_orders") or ():
        if not isinstance(maker, dict):
            maker = maker.model_dump(mode="json") if hasattr(maker, "model_dump") else vars(maker)
        if str(maker.get("order_id") or "") != order_id:
            continue
        trade_id = str(data.get("id") or "")
        side = str(maker.get("side") or "").upper()
        shares, price = _decimal(maker.get("matched_amount")), _decimal(maker.get("price"))
        if (not trade_id or side not in {"BUY", "SELL"} or shares is None or shares <= 0
                or price is None or not (0 < price < 1 or (price == 1 and side == "SELL"))):
            raise ValueError("maker trade record is incomplete")
        matched_at = data.get("matched_at") or data.get("match_time")
        fee = trade_fee(fee_rule, shares, price, maker=True) or Decimal("0")
        return LiveFill(trade_id, side, shares, price, fee, str(matched_at or ""), trade_status(data) or None)
    return None


def resolve_sell_minimum_price(configured_min_price: Decimal, tick_size: Decimal) -> Decimal | None:
    """Round a SELL floor UP to the market tick; None means no valid price can honor it."""
    if (not isinstance(configured_min_price, Decimal) or not configured_min_price.is_finite()
            or not Decimal("0") < configured_min_price < Decimal("1")
            or not isinstance(tick_size, Decimal) or not tick_size.is_finite()
            or not Decimal("0") < tick_size < Decimal("1")):
        raise ValueError("configured SELL price and market tick size must be finite and positive")
    effective = (configured_min_price / tick_size).to_integral_value(rounding=ROUND_CEILING) * tick_size
    maximum_valid = Decimal("1") - tick_size
    return effective if effective <= maximum_valid else None


def build_fak_sell_arguments(
    asset_id: str, shares: Decimal, min_price: Decimal = LIVE_TAKE_PROFIT_PRICE,
) -> dict[str, Any]:
    if not asset_id or not shares.is_finite() or shares <= 0:
        raise ValueError("asset ID and positive share amount are required")
    if not isinstance(min_price, Decimal) or not min_price.is_finite() or not Decimal("0") < min_price < Decimal("1"):
        raise ValueError("minimum SELL price must be a finite value between zero and one")
    return {
        "asset_id": asset_id,
        "side": "SELL",
        "shares": str(shares),
        "min_price": str(min_price),
        "order_type": "FAK",
    }


def parse_order_response(response: Any, side: Literal["BUY", "SELL"]) -> dict[str, Any]:
    """Normalize SDK AcceptedOrder/RejectedOrder without assuming raw wire casing."""
    if hasattr(response, "model_dump"):
        data = response.model_dump(mode="json")
    elif isinstance(response, dict):
        data = dict(response)
    else:
        data = {
            "ok": getattr(response, "ok", None),
            "order_id": getattr(response, "order_id", None),
            "status": getattr(response, "status", None),
            "making_amount": getattr(response, "making_amount", None),
            "taking_amount": getattr(response, "taking_amount", None),
            "trade_ids": getattr(response, "trade_ids", ()),
            "code": getattr(response, "code", None),
            "message": getattr(response, "message", None),
        }
    if data.get("ok") is not True:
        return {"accepted": False, "code": data.get("code", "unknown"),
                "message": data.get("message", "Order rejected")}
    making = _decimal(data.get("making_amount"))
    taking = _decimal(data.get("taking_amount"))
    if making is None or taking is None or making < 0 or taking < 0:
        raise ValueError("SDK accepted order returned invalid matched amounts")
    if side == "BUY":
        spend, shares = making, taking
    else:
        shares, spend = making, taking
    price = spend / shares if shares > 0 else Decimal("0")
    trade_ids = data.get("trade_ids") or ()
    return {
        "accepted": True,
        "order_id": str(data.get("order_id") or ""),
        "status": str(data.get("status") or ""),
        "shares": shares,
        "gross_collateral": spend,
        "average_price": price,
        "trade_ids": tuple(str(item) for item in trade_ids),
    }


def parse_account_trade(
    trade: Any, fee_rule: Any = None, order: dict[str, Any] | None = None,
) -> LiveFill:
    data = trade.model_dump(mode="json") if hasattr(trade, "model_dump") else dict(trade)
    trade_id = str(data.get("id") or "")
    side = str(data.get("side") or "").upper()
    shares = _decimal(data.get("size"))
    fee_bps = _decimal(data.get("fee_rate_bps"))
    trader_side = str(data.get("trader_side") or "").upper()
    matched_at = data.get("matched_at") or data.get("match_time")
    if not trade_id or side not in {"BUY", "SELL"} or shares is None or shares <= 0:
        raise ValueError("account trade record is incomplete")
    price = _taker_price(data, side, shares, order)
    if trader_side not in {"MAKER", "TAKER"}:
        raise ValueError("account trade liquidity role is missing or invalid")
    # The market's rule decides. fee_rate_bps of the trade arrives as 0 even when a fee was taken,
    # so it only counts for an order without a saved rule: C * rate * p * (1-p), makers pay nothing.
    maker = trader_side == "MAKER"
    fee = trade_fee(fee_rule, shares, price, maker=maker)
    if fee is None:
        if fee_bps is None or fee_bps < 0:
            raise ValueError("account trade fee is invalid")
        fee = Decimal("0") if maker else (
            shares * (fee_bps / Decimal("10000")) * price * (Decimal("1") - price)
        ).quantize(Decimal("0.00001"), rounding=ROUND_HALF_UP)
    return LiveFill(trade_id, side, shares, price, fee, str(matched_at or ""), trade_status(data) or None)


def collect_fills_for_order(
    trades: list[Any], order_id: str, expected_side: Literal["BUY", "SELL"], fee_rule: Any = None,
    order: dict[str, Any] | None = None,
) -> list[LiveFill]:
    """Select only authenticated account fills provably linked to one exchange order.

    A trade that is retried has not moved anything yet and one that failed never will: neither is a fill.
    """
    if not order_id or expected_side not in {"BUY", "SELL"}:
        raise ValueError("exchange order ID and expected side are required")
    selected: dict[str, LiveFill] = {}
    for trade in trades:
        if not is_trade_for_order(trade, order_id) or trade_status(trade) in ("RETRYING", "FAILED"):
            continue
        fill = parse_order_fill(trade, order_id, fee_rule, order)
        if fill is None:
            continue
        if fill.side != expected_side:
            raise ValueError("exchange fill side does not match persisted order")
        previous = selected.get(fill.trade_id)
        if previous is not None and previous != fill:
            raise ValueError("conflicting duplicate account trade records")
        selected[fill.trade_id] = fill
    return sorted(selected.values(), key=lambda fill: (fill.filled_at, fill.trade_id))


def shares_in_trade(trade: Any, order_id: str) -> Decimal:
    """How many shares of one order are in this trade, whatever became of it."""
    data = trade.model_dump(mode="json") if hasattr(trade, "model_dump") else dict(trade)
    if str(data.get("taker_order_id") or "") == order_id:
        return _decimal(data.get("size")) or Decimal("0")
    makers = (item if isinstance(item, dict) else vars(item) for item in data.get("maker_orders") or ())
    return sum((_decimal(item.get("matched_amount")) or Decimal("0") for item in makers
                if str(item.get("order_id") or "") == order_id), Decimal("0"))


def is_trade_for_order(trade: Any, order_id: str) -> bool:
    data = trade.model_dump(mode="json") if hasattr(trade, "model_dump") else dict(trade)
    if str(data.get("taker_order_id") or "") == order_id:
        return True
    for maker in data.get("maker_orders") or ():
        if str(maker.get("order_id") if isinstance(maker, dict) else getattr(maker, "order_id", "")) == order_id:
            return True
    return False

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
    PaperFill,
    evaluate_entry_candidate,
    polymarket_fee_calculator,
)

LIVE_MAX_ENTRY_MINUTE = 60
LIVE_MAX_QUOTE_AGE_SECONDS = 15
LIVE_TAKE_PROFIT_PRICE = Decimal("0.99")
USDC_BASE_UNITS = Decimal("1000000")


@dataclass(frozen=True)
class LiveEntryPlan:
    decision: EntryDecision
    stake_mode: str
    bankroll_budget: Decimal
    gross_order_amount: Decimal
    estimated_fees: Decimal
    estimated_total: Decimal
    max_price: Decimal
    asset_id: str


@dataclass(frozen=True)
class LiveFill:
    trade_id: str
    side: Literal["BUY", "SELL"]
    shares: Decimal
    price: Decimal
    fee: Decimal
    filled_at: str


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


def simulate_fak_buy_budget(
    budget: Decimal,
    asks: list[dict[str, Any]],
    fee_calculator: Any,
    max_price: Decimal,
) -> PaperFill:
    """Estimate a FAK BUY: consume available depth up to the budget and allow partial fills."""
    if not budget.is_finite() or budget <= 0:
        return PaperFill(False, "available_balance_must_be_positive")
    if fee_calculator is None:
        return PaperFill(False, "fee_model_unverified")
    levels: list[tuple[Decimal, Decimal]] = []
    try:
        for level in asks:
            price, size = _decimal(level.get("price")), _decimal(level.get("size"))
            if price is None or size is None or price <= 0 or price > 1 or size <= 0:
                return PaperFill(False, "order_book_level_invalid")
            levels.append((price, size))
    except (AttributeError, TypeError):
        return PaperFill(False, "order_book_invalid")
    levels.sort(key=lambda item: item[0])

    remaining = budget
    gross = Decimal("0")
    fees = Decimal("0")
    fills: list[dict[str, Decimal]] = []
    share_unit = Decimal("0.000001")
    dust_limit = Decimal("0.00001")

    for price, size in levels:
        if remaining <= dust_limit or price > max_price:
            break
        max_units = int((min(size, remaining / price) / share_unit).to_integral_value(rounding=ROUND_DOWN))
        low, high, best = 0, max_units, 0
        while low <= high:
            mid = (low + high) // 2
            quantity = share_unit * mid
            try:
                fee = _decimal(fee_calculator(price, quantity))
            except Exception:
                return PaperFill(False, "fee_calculation_failed")
            if fee is None or fee < 0:
                return PaperFill(False, "fee_calculation_invalid")
            if price * quantity + fee <= remaining:
                best, low = mid, mid + 1
            else:
                high = mid - 1
        if best == 0:
            continue
        quantity = share_unit * best
        fee = _decimal(fee_calculator(price, quantity))
        if fee is None or fee < 0:
            return PaperFill(False, "fee_calculation_invalid")
        fills.append({"price": price, "shares": quantity, "fee": fee})
        gross += price * quantity
        fees += fee
        remaining -= price * quantity + fee

    if not fills:
        return PaperFill(False, "fak_no_fill_available")
    return PaperFill(True, "fak_fillable", tuple(fills), gross, fees, gross + fees)


def plan_live_entry(
    match: dict[str, Any],
    market: dict[str, Any] | None,
    settings: dict[str, Any],
    available_balance: Decimal,
    fee_info: dict[str, Any],
    now: Any = None,
) -> LiveEntryPlan:
    """Build a bounded FAK BUY plan; no SDK calls or side effects occur here."""
    max_price_x100 = settings.get("max_buy_price_cents_x100")
    if max_price_x100 is None:
        legacy = settings.get("max_buy_price_cents")
        if isinstance(legacy, bool) or not isinstance(legacy, int):
            raise ValueError("max_buy_price_cents must be a valid price")
        max_price_x100 = legacy * 100
    if isinstance(max_price_x100, bool) or not isinstance(max_price_x100, int) or not 6000 <= max_price_x100 <= 9500:
        raise ValueError("max_buy_price_cents_x100 must be between 6000 and 9500")
    if not isinstance(market, dict):
        raise ValueError("matched market data is required")
    configured_max_price = Decimal(max_price_x100) / Decimal("10000")
    book = market.get("book") if isinstance(market.get("book"), dict) else {}
    tick_size = _decimal(book.get("tick_size"))
    if tick_size is None or tick_size <= 0 or tick_size >= 1:
        raise ValueError("authoritative market tick size is missing or invalid")
    # BUY ceilings are rounded DOWN to the market's valid price grid; never exceed the saved cap.
    max_price = (configured_max_price / tick_size).to_integral_value(rounding=ROUND_DOWN) * tick_size
    if max_price < tick_size:
        raise ValueError("saved BUY ceiling is below the market minimum tick")
    decision = evaluate_entry_candidate(
        match,
        market,
        now,
        max_live_minute=LIVE_MAX_ENTRY_MINUTE,
        max_entry_price=max_price,
        max_quote_age_seconds=LIVE_MAX_QUOTE_AGE_SECONDS,
    )
    if not decision.eligible:
        return LiveEntryPlan(decision, str(settings.get("stake_mode")), Decimal("0"),
                             Decimal("0"), Decimal("0"), Decimal("0"), max_price, "")
    asset_id = str(market.get("yes_asset_id") or "")
    if not asset_id:
        raise ValueError("authorized YES asset ID is missing")
    if not isinstance(fee_info, dict) or fee_info.get("supported") is not True:
        raise ValueError("authoritative market fee schedule is not verified")
    rate = _decimal(fee_info.get("rate"))
    exponent = _decimal(fee_info.get("exponent"))
    if rate is None or exponent is None or rate < 0 or exponent < 0:
        raise ValueError("authoritative market fee schedule is invalid")
    budget = resolve_stake_budget(settings, available_balance)
    fee_calculator = polymarket_fee_calculator(rate, exponent)
    fill: PaperFill = simulate_fak_buy_budget(
        budget,
        book.get("asks") if isinstance(book.get("asks"), list) else [],
        fee_calculator,
        max_price,
    )
    if not fill.accepted:
        rejected = EntryDecision(
            decision.source_match_id, False, fill.reason,
            decision.kickoff_utc, decision.fixture_id, decision.best_ask,
        )
        return LiveEntryPlan(rejected, str(settings.get("stake_mode")), budget,
                             Decimal("0"), Decimal("0"), Decimal("0"), max_price, asset_id)
    return LiveEntryPlan(
        decision, str(settings.get("stake_mode")), budget,
        budget, fill.fees, fill.total_amount, max_price, asset_id,
    )


# The resting BUY is placed once the best ask is within this distance above the limit.
LIMIT_BUY_TRIGGER_OFFSET = Decimal("0.01")
# A better price (ask at or below the slider) is ordered one cent above the ask, never above the slider:
# it fills at the ask, and a one-cent move while the order travels does not lose it.
BETTER_PRICE_MARGIN = Decimal("0.01")
SHARE_STEP = Decimal("0.01")


@dataclass(frozen=True)
class LimitEntryPlan:
    decision: EntryDecision
    price: Decimal
    size: Decimal
    asset_id: str
    post_only: bool = True
    cost: Decimal = Decimal("0")  # the most this order can take, fee included


def limit_buy_price(settings: dict[str, Any], tick_size: Decimal) -> Decimal:
    """The buy slider, rounded DOWN to the market price grid."""
    cents_x100 = settings.get("max_buy_price_cents_x100")
    if isinstance(cents_x100, bool) or not isinstance(cents_x100, int) or not 6000 <= cents_x100 <= 9500:
        raise ValueError("max_buy_price_cents_x100 must be between 6000 and 9500")
    configured = Decimal(cents_x100) / Decimal("10000")
    return (configured / tick_size).to_integral_value(rounding=ROUND_DOWN) * tick_size


def best_entry_price(limit: Decimal, ask: Decimal, tick: Decimal) -> Decimal | None:
    """Where a BUY goes when the best ask is ``ask``; ``limit`` is the slider on the market grid.

    None while the market is more than one cent above the slider.
    """
    if ask > limit + LIMIT_BUY_TRIGGER_OFFSET:
        return None
    if ask > limit:
        return limit
    price = min(limit, ask + BETTER_PRICE_MARGIN)
    return (price / tick).to_integral_value(rounding=ROUND_DOWN) * tick


def stake_setting(settings: dict[str, Any]) -> str:
    """The STAKE chosen by the owner, saved with each BUY so that only a real change cancels it."""
    mode = str(settings.get("stake_mode"))
    return f"fixed:{settings.get('stake_amount_usdc')}" if mode == "fixed" else mode


def plan_limit_entry(
    match: dict[str, Any], market: dict[str, Any] | None, settings: dict[str, Any],
    available_balance: Decimal, now: Any = None,
) -> LimitEntryPlan:
    """The BUY for one match, never above the slider price.

    Ask one cent above the slider: a post-only order rests at the slider price (no fee).
    Ask already at or below it: the better price is taken at once, whatever it is (the taker fee fits
    in the stake). Only the match itself (minute, goal, red card) ends the search.
    """
    if not isinstance(market, dict):
        raise ValueError("matched market data is required")
    book = market.get("book") if isinstance(market.get("book"), dict) else {}
    tick = _decimal(book.get("tick_size"))
    if tick is None or not Decimal("0") < tick < Decimal("1"):
        raise ValueError("authoritative market tick size is missing or invalid")
    price = limit_buy_price(settings, tick)
    decision = evaluate_entry_candidate(
        match, market, now, max_live_minute=int(settings["exclude_minute"]),
        min_live_minute=int(settings["min_minute"]),
        max_entry_price=price + LIMIT_BUY_TRIGGER_OFFSET,
        max_quote_age_seconds=LIVE_MAX_QUOTE_AGE_SECONDS,
    )

    def rejected(reason: str) -> LimitEntryPlan:
        return LimitEntryPlan(EntryDecision(
            decision.source_match_id, False, reason, decision.kickoff_utc,
            decision.fixture_id, decision.best_ask), price, Decimal("0"), "")

    if not decision.eligible:
        return LimitEntryPlan(decision, price, Decimal("0"), "")
    asset_id = str(market.get("yes_asset_id") or "")
    if not asset_id:
        raise ValueError("authorized YES asset ID is missing")
    budget = resolve_stake_budget(settings, available_balance)
    post_only = decision.best_ask > price
    if post_only:
        cost = price
        size = (budget / price).quantize(SHARE_STEP, rounding=ROUND_DOWN)
    else:
        price = best_entry_price(price, decision.best_ask, tick)
        cost = _cost_per_share(price, market.get("fee_info"))
        if cost is None:
            return rejected("fee_schedule_unknown")
        size = (budget / cost).quantize(SHARE_STEP, rounding=ROUND_DOWN)
    minimum = _decimal(book.get("min_order_size"))
    if minimum is None or minimum <= 0:
        return rejected("minimum_order_size_unknown")
    if size < minimum:
        return rejected("stake_below_polymarket_minimum")
    return LimitEntryPlan(decision, price, size, asset_id, post_only, cost * size)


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
    if str(data.get("status") or "").upper().endswith("FAILED"):
        return None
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
        return LiveFill(trade_id, side, shares, price, fee, str(matched_at or ""))
    return None


def build_fak_buy_arguments(plan: LiveEntryPlan) -> dict[str, Any]:
    if not plan.decision.eligible or not plan.asset_id or plan.gross_order_amount <= 0:
        raise ValueError("cannot create an order from a rejected entry plan")
    return {
        "asset_id": plan.asset_id,
        "side": "BUY",
        "amount": str(plan.gross_order_amount),
        "max_spend": str(plan.bankroll_budget),
        "max_price": str(plan.max_price),
        "order_type": "FAK",
    }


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
    return LiveFill(trade_id, side, shares, price, fee, str(matched_at or ""))


def collect_fills_for_order(
    trades: list[Any], order_id: str, expected_side: Literal["BUY", "SELL"], fee_rule: Any = None,
    order: dict[str, Any] | None = None,
) -> list[LiveFill]:
    """Select only authenticated account fills provably linked to one exchange order."""
    if not order_id or expected_side not in {"BUY", "SELL"}:
        raise ValueError("exchange order ID and expected side are required")
    selected: dict[str, LiveFill] = {}
    for trade in trades:
        if not is_trade_for_order(trade, order_id):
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


def is_trade_for_order(trade: Any, order_id: str) -> bool:
    data = trade.model_dump(mode="json") if hasattr(trade, "model_dump") else dict(trade)
    if str(data.get("taker_order_id") or "") == order_id:
        return True
    for maker in data.get("maker_orders") or ():
        if str(maker.get("order_id") if isinstance(maker, dict) else getattr(maker, "order_id", "")) == order_id:
            return True
    return False

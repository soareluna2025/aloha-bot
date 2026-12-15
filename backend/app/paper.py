from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Callable, Any

MAX_ENTRY_PRICE = Decimal("0.85")
MIN_EXIT_BID = Decimal("0.99")
MAX_LIVE_MINUTE = 70
MAX_MATCH_AGE_SECONDS = 30
MAX_QUOTE_AGE_SECONDS = 15
ALLOWED_MARKET_SCOPE = "over_0_5_goals_yes"


def _decimal(value: Any) -> Decimal | None:
    try:
        result = Decimal(str(value))
        return result if result.is_finite() else None
    except (InvalidOperation, TypeError, ValueError):
        return None


def _timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc)


def _fresh(value: Any, now: datetime, max_age: int) -> bool:
    stamp = _timestamp(value)
    if stamp is None:
        return False
    age = (now - stamp).total_seconds()
    return 0 <= age <= max_age


@dataclass(frozen=True)
class EntryDecision:
    source_match_id: str
    eligible: bool
    reason: str
    kickoff_utc: str | None = None
    fixture_id: int | None = None
    best_ask: Decimal | None = None


@dataclass(frozen=True)
class PaperFill:
    accepted: bool
    reason: str
    fills: tuple[dict[str, Decimal], ...] = ()
    gross_amount: Decimal = Decimal("0")
    fees: Decimal = Decimal("0")
    total_amount: Decimal = Decimal("0")


def evaluate_entry_candidate(
    match: dict[str, Any],
    market: dict[str, Any] | None,
    now: datetime | None = None,
) -> EntryDecision:
    """Fail-closed evaluation of the user's live-entry rules; never sends an order."""
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        return EntryDecision(str(match.get("source_match_id") or ""), False, "clock_not_timezone_aware")

    source_id = str(match.get("source_match_id") or "")
    source = match.get("source") if isinstance(match.get("source"), dict) else {}
    try:
        fixture_id = int(source.get("fixture_id"))
    except (TypeError, ValueError):
        return EntryDecision(source_id, False, "fixture_id_missing_or_invalid")

    if not source_id or source_id != str(fixture_id):
        return EntryDecision(source_id, False, "fixture_identity_mismatch", fixture_id=fixture_id)

    kickoff = _timestamp(match.get("kickoff_utc"))
    if kickoff is None:
        return EntryDecision(source_id, False, "kickoff_missing_or_invalid", fixture_id=fixture_id)
    if not _fresh(match.get("updated_at_utc"), current, MAX_MATCH_AGE_SECONDS):
        return EntryDecision(source_id, False, "match_data_stale_or_unsynchronized", kickoff.isoformat(), fixture_id)

    status = str(match.get("status") or "").strip().casefold().replace("-", "_")
    status_short = str(match.get("status_short") or "").strip().upper()
    if status not in {"live", "in_play", "inplay"} and status_short not in {"1H", "2H", "ET", "LIVE"}:
        return EntryDecision(source_id, False, "match_not_live", kickoff.isoformat(), fixture_id)

    score = match.get("score") if isinstance(match.get("score"), dict) else {}
    if score.get("home") != 0 or score.get("away") != 0:
        return EntryDecision(source_id, False, "score_not_0_0", kickoff.isoformat(), fixture_id)

    cards = match.get("cards") if isinstance(match.get("cards"), dict) else {}
    if cards.get("home_red") is None or cards.get("away_red") is None:
        return EntryDecision(source_id, False, "red_card_data_missing", kickoff.isoformat(), fixture_id)
    try:
        if int(cards["home_red"]) != 0 or int(cards["away_red"]) != 0:
            return EntryDecision(source_id, False, "red_card_present", kickoff.isoformat(), fixture_id)
    except (TypeError, ValueError):
        return EntryDecision(source_id, False, "red_card_data_invalid", kickoff.isoformat(), fixture_id)

    try:
        minute = int(match.get("minute"))
    except (TypeError, ValueError):
        return EntryDecision(source_id, False, "match_minute_missing_or_invalid", kickoff.isoformat(), fixture_id)
    if minute < 0 or minute >= MAX_LIVE_MINUTE:
        return EntryDecision(source_id, False, "minute_limit_reached", kickoff.isoformat(), fixture_id)

    if not isinstance(market, dict):
        return EntryDecision(source_id, False, "market_data_missing", kickoff.isoformat(), fixture_id)
    if market.get("status") != "matched" or market.get("market_scope") != ALLOWED_MARKET_SCOPE:
        return EntryDecision(source_id, False, "authorized_over_0_5_yes_market_not_matched", kickoff.isoformat(), fixture_id)
    if market.get("quote_valid") is not True or market.get("quote_connection") != "websocket":
        return EntryDecision(source_id, False, "market_quote_not_websocket_valid", kickoff.isoformat(), fixture_id)
    quote_time = market.get("quote_confirmed_at_utc") or market.get("last_market_update_at_utc")
    if not _fresh(quote_time, current, MAX_QUOTE_AGE_SECONDS):
        return EntryDecision(source_id, False, "market_quote_stale_or_unsynchronized", kickoff.isoformat(), fixture_id)

    book = market.get("book") if isinstance(market.get("book"), dict) else {}
    if book.get("depth_valid") is not True:
        return EntryDecision(source_id, False, "full_order_book_depth_missing", kickoff.isoformat(), fixture_id)
    asks = book.get("asks")
    if not isinstance(asks, list) or not asks:
        return EntryDecision(source_id, False, "ask_depth_missing", kickoff.isoformat(), fixture_id)
    best_ask = _decimal(book.get("best_ask"))
    ask_prices = [_decimal(level.get("price")) for level in asks if isinstance(level, dict)]
    if len(ask_prices) != len(asks) or any(price is None or price <= 0 or price > 1 for price in ask_prices):
        return EntryDecision(source_id, False, "ask_depth_invalid", kickoff.isoformat(), fixture_id)
    if best_ask is None or best_ask <= 0 or best_ask > 1:
        return EntryDecision(source_id, False, "best_ask_invalid", kickoff.isoformat(), fixture_id)
    if min(ask_prices) != best_ask:
        return EntryDecision(source_id, False, "best_ask_depth_mismatch", kickoff.isoformat(), fixture_id)
    if best_ask > MAX_ENTRY_PRICE:
        return EntryDecision(source_id, False, "entry_price_above_85_cents", kickoff.isoformat(), fixture_id)
    return EntryDecision(source_id, True, "eligible", kickoff.isoformat(), fixture_id, best_ask)


def select_first_eligible(
    matches: list[dict[str, Any]],
    markets_by_match: dict[str, dict[str, Any]],
    now: datetime | None = None,
) -> tuple[EntryDecision | None, list[EntryDecision]]:
    """Selects deterministically by kickoff then numeric fixture_id; no market discovery."""
    decisions = [
        evaluate_entry_candidate(
            match,
            markets_by_match.get(str(match.get("source_match_id") or "")),
            now,
        )
        for match in matches
    ]
    eligible = [item for item in decisions if item.eligible]
    eligible.sort(key=lambda item: (item.kickoff_utc or "", item.fixture_id or 0))
    return (eligible[0] if eligible else None), decisions


def simulate_fok_buy(
    requested_shares: Decimal,
    asks: list[dict[str, Any]],
    fee_calculator: Callable[[Decimal, Decimal], Decimal] | None,
    max_price: Decimal = MAX_ENTRY_PRICE,
) -> PaperFill:
    """Simulates an all-or-nothing buy against full ask depth; no live order is sent."""
    if requested_shares <= 0:
        return PaperFill(False, "requested_shares_must_be_positive")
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

    remaining = requested_shares
    fills: list[dict[str, Decimal]] = []
    gross = Decimal("0")
    fees = Decimal("0")
    for price, size in levels:
        if remaining <= 0:
            break
        if price > max_price:
            break
        quantity = min(remaining, size)
        try:
            fee = _decimal(fee_calculator(price, quantity))
        except Exception:
            return PaperFill(False, "fee_calculation_failed")
        if fee is None or fee < 0:
            return PaperFill(False, "fee_calculation_invalid")
        fills.append({"price": price, "shares": quantity, "fee": fee})
        gross += price * quantity
        fees += fee
        remaining -= quantity

    if remaining > 0:
        return PaperFill(False, "fok_depth_or_price_limit_insufficient")
    return PaperFill(True, "fok_filled_in_paper", tuple(fills), gross, fees, gross + fees)



def polymarket_fee_calculator(rate: Decimal, exponent: Decimal) -> Callable[[Decimal, Decimal], Decimal]:
    """Builds the current CLOB V2 per-market fee function; fees round to 5 decimals."""
    if rate < 0 or exponent < 0:
        raise ValueError("fee rate and exponent must be non-negative")

    def calculate(price: Decimal, shares: Decimal) -> Decimal:
        if price <= 0 or price >= 1 or shares < 0:
            raise ValueError("fee inputs are outside the valid range")
        fee = shares * rate * (price * (Decimal("1") - price)) ** exponent
        return fee.quantize(Decimal("0.00001"), rounding=ROUND_HALF_UP)

    return calculate


def simulate_fok_buy_budget(
    budget: Decimal,
    asks: list[dict[str, Any]],
    fee_calculator: Callable[[Decimal, Decimal], Decimal] | None,
    max_price: Decimal = MAX_ENTRY_PRICE,
) -> PaperFill:
    """Simulates a budget-sized FOK buy, including per-level fees and the 85-cent cap."""
    if budget <= 0:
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
        if remaining <= dust_limit:
            break
        if price > max_price:
            break
        try:
            full_fee = _decimal(fee_calculator(price, size))
        except Exception:
            return PaperFill(False, "fee_calculation_failed")
        if full_fee is None or full_fee < 0:
            return PaperFill(False, "fee_calculation_invalid")
        full_cost = price * size + full_fee
        if full_cost <= remaining:
            quantity, fee = size, full_fee
        else:
            max_units = int(min(size, remaining / price) / share_unit)
            low, high, best = 0, max_units, 0
            while low <= high:
                mid = (low + high) // 2
                candidate = share_unit * mid
                try:
                    candidate_fee = _decimal(fee_calculator(price, candidate))
                except Exception:
                    return PaperFill(False, "fee_calculation_failed")
                if candidate_fee is None or candidate_fee < 0:
                    return PaperFill(False, "fee_calculation_invalid")
                if price * candidate + candidate_fee <= remaining:
                    best, low = mid, mid + 1
                else:
                    high = mid - 1
            if best == 0:
                continue
            quantity = share_unit * best
            fee = _decimal(fee_calculator(price, quantity))
            if fee is None or fee < 0:
                return PaperFill(False, "fee_calculation_invalid")
        amount = price * quantity + fee
        fills.append({"price": price, "shares": quantity, "fee": fee})
        gross += price * quantity
        fees += fee
        remaining -= amount

    if remaining > dust_limit:
        return PaperFill(False, "fok_depth_or_price_limit_insufficient")
    return PaperFill(True, "fok_filled_in_paper", tuple(fills), gross, fees, gross + fees)


def simulate_take_profit_sell(
    shares: Decimal,
    bids: list[dict[str, Any]],
    fee_calculator: Callable[[Decimal, Decimal], Decimal] | None,
) -> PaperFill:
    """Simulates a full-depth sell only at bids >= 99 cents; otherwise holds."""
    if shares <= 0:
        return PaperFill(False, "position_shares_must_be_positive")
    if fee_calculator is None:
        return PaperFill(False, "fee_model_unverified")
    levels: list[tuple[Decimal, Decimal]] = []
    try:
        for level in bids:
            price, size = _decimal(level.get("price")), _decimal(level.get("size"))
            if price is None or size is None or price < MIN_EXIT_BID or price > 1 or size <= 0:
                continue
            levels.append((price, size))
    except (AttributeError, TypeError):
        return PaperFill(False, "order_book_invalid")
    levels.sort(key=lambda item: item[0], reverse=True)

    remaining = shares
    fills: list[dict[str, Decimal]] = []
    gross = Decimal("0")
    fees = Decimal("0")
    for price, size in levels:
        if remaining <= 0:
            break
        quantity = min(remaining, size)
        try:
            fee = _decimal(fee_calculator(price, quantity))
        except Exception:
            return PaperFill(False, "fee_calculation_failed")
        if fee is None or fee < 0:
            return PaperFill(False, "fee_calculation_invalid")
        fills.append({"price": price, "shares": quantity, "fee": fee})
        gross += price * quantity
        fees += fee
        remaining -= quantity
    if remaining > 0:
        return PaperFill(False, "take_profit_depth_insufficient_hold_position")
    return PaperFill(True, "take_profit_filled_in_paper", tuple(fills), gross, fees, gross - fees)


def simulate_resolution(shares: Decimal, invested_total: Decimal, outcome: str) -> dict[str, Any]:
    """Applies the resolved YES/NO outcome; unresolved outcomes never close a position."""
    normalized = str(outcome or "").strip().casefold()
    if normalized not in {"yes", "no"}:
        return {"closed": False, "reason": "market_resolution_unconfirmed"}
    if shares <= 0 or invested_total < 0:
        return {"closed": False, "reason": "position_accounting_invalid"}
    payout = shares if normalized == "yes" else Decimal("0")
    profit = payout - invested_total
    return {
        "closed": True,
        "outcome": normalized,
        "payout": payout,
        "net_profit": profit,
        "loss": profit < 0,
        "stop_latch_required": profit < 0,
    }


def withdrawal_due(
    closed_trades_since_checkpoint: int,
    balance: Decimal,
    has_open_position: bool,
    bot_stopped: bool,
) -> Decimal:
    """Returns the excess to withdraw at a 10-close checkpoint, or zero."""
    if closed_trades_since_checkpoint != 10:
        return Decimal("0")
    if has_open_position or bot_stopped or balance <= Decimal("100"):
        return Decimal("0")
    return balance - Decimal("100")

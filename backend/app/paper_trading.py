from __future__ import annotations

from datetime import datetime, timezone
import re
import unicodedata
from decimal import Decimal, InvalidOperation
from typing import Any

from .match_eligibility import within_selection_window

ALLOWED_MARKET_SCOPE = "over_0_5_goals_yes"


def _normalise(value: Any) -> str:
    raw = unicodedata.normalize("NFKD", str(value or ""))
    raw = "".join(ch for ch in raw if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", " ", raw.casefold()).strip()


def _is_over_half_goals(question: str) -> bool:
    raw = str(question or "").strip()
    lowered = raw.casefold()
    if re.search(r"\\b(?:1st|2nd|first|second)\\s+half\\b|\\b[12]h\\b", lowered):
        return False
    value = _normalise(raw)
    if re.search(r"\\bo\\s*/\\s*u\\s+0[.,]5(?:\\s+goals?)?\\s*$", lowered):
        return True
    return bool(
        re.search(r"\\bover\\s+0[.,]5\\s+(?:total\\s+)?goals?\\b", lowered)
        or re.search(r"\\btotal\\s+goals?\\s+over\\s+0[.,]5\\b", lowered)
        or re.search(r"\\bover\\s+0\\s+5\\s+(?:total\\s+)?goals?\\b", value)
        or re.search(r"\\btotal\\s+goals?\\s+over\\s+0\\s+5\\b", value)
    )


DEFAULT_PAPER_CAPITAL = Decimal("50")
DEFAULT_MAX_BUY_PRICE = Decimal("0.85")
DEFAULT_MIN_SELL_PRICE = Decimal("0.99")
DEFAULT_MAX_MATCH_MINUTE = 70
POLYMARKET_FEE_RATE = Decimal("0.05")
QUOTE_MAX_AGE_SECONDS = 25
FEED_MAX_AGE_SECONDS = 90


def _decimal(value: Any) -> Decimal | None:
    try:
        result = Decimal(str(value))
        return result if result.is_finite() else None
    except (InvalidOperation, TypeError, ValueError):
        return None


def _quote_fresh(market: dict[str, Any], now: datetime | None = None) -> bool:
    value = market.get("quote_confirmed_at_utc")
    if not value:
        return False
    try:
        confirmed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if confirmed.tzinfo is None:
            confirmed = confirmed.replace(tzinfo=timezone.utc)
        current = now or datetime.now(timezone.utc)
        age = (current - confirmed).total_seconds()
        return 0 <= age <= QUOTE_MAX_AGE_SECONDS
    except (TypeError, ValueError):
        return False


def evaluate_entry(
    match: dict[str, Any],
    market: dict[str, Any],
    *,
    bot_running: bool,
    active_position_exists: bool,
    available_capital: Decimal = DEFAULT_PAPER_CAPITAL,
    max_buy_price: Decimal = DEFAULT_MAX_BUY_PRICE,
    max_match_minute: int = DEFAULT_MAX_MATCH_MINUTE,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Fail-closed entry gate. It never submits an exchange order."""
    if not bot_running:
        return {"eligible": False, "reason": "paper_bot_stopped"}
    if active_position_exists:
        return {"eligible": False, "reason": "one_global_active_position_limit"}
    if available_capital <= 0:
        return {"eligible": False, "reason": "no_available_paper_capital"}
    if not within_selection_window(match, now):
        return {"eligible": False, "reason": "outside_selection_window"}
    if market.get("status") != "matched" or market.get("market_scope") != ALLOWED_MARKET_SCOPE:
        return {"eligible": False, "reason": "market_not_authorized"}
    source_updated = match.get("updated_at_utc")
    if not source_updated:
        return {"eligible": False, "reason": "source_feed_timestamp_missing"}
    try:
        source_at = datetime.fromisoformat(str(source_updated).replace("Z", "+00:00"))
        if source_at.tzinfo is None:
            source_at = source_at.replace(tzinfo=timezone.utc)
        current = now or datetime.now(timezone.utc)
        feed_age = (current - source_at).total_seconds()
        if feed_age < 0 or feed_age > FEED_MAX_AGE_SECONDS:
            return {"eligible": False, "reason": "source_feed_stale"}
    except (TypeError, ValueError):
        return {"eligible": False, "reason": "source_feed_timestamp_invalid"}
    if not _is_over_half_goals(market.get("question")):
        return {"eligible": False, "reason": "market_not_over_05_yes"}
    if market.get("quote_valid") is not True or not _quote_fresh(market, now):
        return {"eligible": False, "reason": "quote_missing_or_stale"}
    if match.get("eligibility_state") == "disqualified":
        return {"eligible": False, "reason": "match_disqualified"}
    if match.get("purchase_suspended") or match.get("eligibility_state") == "goal_pending":
        return {"eligible": False, "reason": "goal_confirmation_pending"}
    status = str(match.get("status_short") or "").upper()
    match_status = str(match.get("status") or "").casefold().replace("-", "_")
    if status in {"FT", "AET", "PEN", "CANC", "ABD", "AWD", "WO"}:
        return {"eligible": False, "reason": "match_finished_or_cancelled"}
    if match_status not in {"live", "in_play", "inplay"} and status not in {"1H", "2H", "ET", "LIVE"}:
        return {"eligible": False, "reason": "match_not_live"}
    score = match.get("score") or {}
    if score.get("home") != 0 or score.get("away") != 0:
        return {"eligible": False, "reason": "score_not_zero_zero"}
    cards = match.get("cards") or {}
    red = match.get("red_cards") or {"home": cards.get("home_red", 0), "away": cards.get("away_red", 0)}
    if int(red.get("home") or 0) > 0 or int(red.get("away") or 0) > 0:
        return {"eligible": False, "reason": "red_card"}
    minute = match.get("elapsed_minute", match.get("minute"))
    added_time = match.get("added_time") or 0
    if status in {"1H", "2H", "LIVE", "ET", "P"} and minute is None:
        return {"eligible": False, "reason": "live_minute_unverified"}
    if minute is not None and int(minute) + int(added_time) >= max_match_minute:
        return {"eligible": False, "reason": "minute_limit_exceeded"}
    book = market.get("book") or {}
    asks = book.get("asks") or []
    best_ask = _decimal(book.get("best_ask"))
    if best_ask is None and asks:
        best_ask = min((_decimal(level.get("price")) for level in asks if _decimal(level.get("price")) is not None), default=None)
    if best_ask is None or best_ask > max_buy_price:
        return {"eligible": False, "reason": "ask_above_buy_limit_or_missing"}
    return {
        "eligible": True,
        "reason": "all_entry_conditions_passed",
        "best_ask": str(best_ask),
        "max_buy_price": str(max_buy_price),
        "available_capital": str(available_capital),
    }


def simulate_buy(
    book: dict[str, Any],
    budget: Decimal,
    *,
    max_price: Decimal = DEFAULT_MAX_BUY_PRICE,
) -> dict[str, Any]:
    """Walk visible YES asks up to the cap, including the Polymarket sports fee."""
    if budget <= 0:
        raise ValueError("budget must be greater than zero")
    levels = sorted(
        (
            (price, size)
            for level in (book.get("asks") or [])
            if (price := _decimal(level.get("price"))) is not None
            and (size := _decimal(level.get("size"))) is not None
            and price > 0 and size > 0 and price <= max_price
        ),
        key=lambda item: item[0],
    )
    remaining = budget
    shares = Decimal(0)
    gross_cost = Decimal(0)
    fees = Decimal(0)
    fills: list[dict[str, str]] = []
    for price, available in levels:
        fee_per_share = POLYMARKET_FEE_RATE * price * (Decimal(1) - price)
        total_per_share = price + fee_per_share
        quantity = min(available, remaining / total_per_share)
        if quantity <= 0:
            continue
        level_gross = quantity * price
        level_fee = quantity * fee_per_share
        level_total = level_gross + level_fee
        shares += quantity
        gross_cost += level_gross
        fees += level_fee
        remaining -= level_total
        fills.append({
            "price": str(price), "shares": str(quantity),
            "gross_cost": str(level_gross), "fee": str(level_fee),
        })
        if remaining <= Decimal("0.00000001"):
            remaining = Decimal(0)
            break
    invested = gross_cost + fees
    return {
        "mode": "paper",
        "side": "BUY",
        "shares": str(shares),
        "gross_cost": str(gross_cost),
        "fees": str(fees),
        "invested": str(invested),
        "average_entry_price": str(gross_cost / shares) if shares else None,
        "remaining_capital": str(remaining),
        "fully_filled_from_visible_eligible_asks": remaining == 0,
        "fills": fills,
        "real_order_submitted": False,
    }


def simulate_sell(
    book: dict[str, Any],
    shares_to_sell: Decimal,
    *,
    min_price: Decimal = DEFAULT_MIN_SELL_PRICE,
) -> dict[str, Any]:
    """Simulate a limit exit only against visible YES bids at or above 99¢."""
    if shares_to_sell <= 0:
        raise ValueError("shares_to_sell must be greater than zero")
    levels = sorted(
        (
            (price, size)
            for level in (book.get("bids") or [])
            if (price := _decimal(level.get("price"))) is not None
            and (size := _decimal(level.get("size"))) is not None
            and price >= min_price and size > 0
        ),
        key=lambda item: item[0],
        reverse=True,
    )
    remaining = shares_to_sell
    gross_proceeds = Decimal(0)
    fees = Decimal(0)
    fills: list[dict[str, str]] = []
    for price, available in levels:
        quantity = min(available, remaining)
        if quantity <= 0:
            continue
        fee_per_share = POLYMARKET_FEE_RATE * price * (Decimal(1) - price)
        level_gross = quantity * price
        level_fee = quantity * fee_per_share
        gross_proceeds += level_gross
        fees += level_fee
        remaining -= quantity
        fills.append({
            "price": str(price), "shares": str(quantity),
            "gross_proceeds": str(level_gross), "fee": str(level_fee),
        })
        if remaining <= Decimal("0.00000001"):
            remaining = Decimal(0)
            break
    return {
        "mode": "paper",
        "side": "SELL",
        "shares_sold": str(shares_to_sell - remaining),
        "gross_proceeds": str(gross_proceeds),
        "fees": str(fees),
        "net_proceeds": str(gross_proceeds - fees),
        "remaining_shares": str(remaining),
        "fully_filled": remaining == 0,
        "fills": fills,
        "real_order_submitted": False,
    }


def settle_yes_position(shares: Decimal, final_score: dict[str, Any]) -> dict[str, str]:
    """Settle a YES position at $1/share if the match ends with at least one goal."""
    home, away = final_score.get("home"), final_score.get("away")
    if home is None or away is None:
        raise ValueError("Final score is required for paper settlement.")
    payout = shares if int(home) + int(away) > 0 else Decimal(0)
    return {
        "outcome": "YES" if payout else "NO",
        "payout": str(payout),
        "shares": str(shares),
    }

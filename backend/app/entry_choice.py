"""Which live match the bot takes first, shared by the LIVE worker and the dashboard."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from .paper import evaluate_entry_candidate


def _match_lambda(match: dict[str, Any]) -> Decimal | None:
    """AlohaScan's lambda for the match; None when it is missing or unusable."""
    try:
        value = Decimal(str(match["lambda_total"]))
    except (ArithmeticError, KeyError, TypeError, ValueError):
        return None
    return value if value.is_finite() and value > 0 else None


def _match_average(match: dict[str, Any]) -> Decimal | None:
    """AlohaScan's action average (points / minute); None when there are no live statistics."""
    try:
        value = Decimal(str(match["action"]["average"]))
    except (ArithmeticError, KeyError, TypeError, ValueError):
        return None
    return value if value.is_finite() and value >= 0 else None


def _market_ask(market: dict[str, Any] | None) -> Decimal | None:
    try:
        ask = Decimal(str(((market or {}).get("book") or {})["best_ask"]))
    except (ArithmeticError, KeyError, TypeError, ValueError):
        return None
    return ask if ask.is_finite() else None


def _entry_rank(match: dict[str, Any], market: dict[str, Any] | None) -> tuple[Decimal, Decimal, Decimal]:
    """Highest action average first; only at equal averages the highest lambda, then the lowest ask.

    A match without an average comes after every match that has one, even 0. A stable sort keeps
    the list order for the rest.

    Whether the price fits the BUY slider is not decided here: plan_limit_entry skips those that don't.
    """
    average, value, ask = _match_average(match), _match_lambda(match), _market_ask(market)
    return (-average if average is not None else Decimal("1"),
            -value if value is not None else Decimal("0"), ask if ask is not None else Decimal("2"))


def next_choice(
    matches: list[dict[str, Any]], quotes: dict[str, dict[str, Any]], settings: dict[str, Any],
    price_margin: Decimal, now: datetime,
) -> str | None:
    """The match the bot would buy now if it were free; None when no match passes every rule.

    Display only. ``quotes`` are the dashboard prices; the LIVE worker checks its own again.
    """
    limit = Decimal(int(settings["max_buy_price_cents_x100"])) / Decimal("10000") + price_margin
    passed = []
    for match in sorted(matches, key=lambda item: str(item.get("kickoff_utc") or "")):
        source_id = str(match.get("source_match_id") or "")
        quote = quotes.get(source_id) or {}
        market = {"book": {"best_ask": quote.get("best_ask")}}
        ask = _market_ask(market)
        if quote.get("quoted") is not True or quote.get("source") == "stale" or ask is None or ask > limit:
            continue
        decision = evaluate_entry_candidate(match, None, now, max_live_minute=int(settings["exclude_minute"]),
                                            min_live_minute=int(settings["min_minute"]))
        if decision.reason == "market_data_missing":  # every rule of the match itself is met
            passed.append((_entry_rank(match, market), source_id))
    return min(passed, key=lambda item: item[0])[1] if passed else None

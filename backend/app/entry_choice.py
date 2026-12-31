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


def _number(match: dict[str, Any], field: str) -> int | None:
    action = match.get("action")
    value = action.get(field) if isinstance(action, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def last_points(match: dict[str, Any]) -> int | None:
    """Points of the last 10 played minutes, worked out by AlohaScan; None while it has no 10 minutes of data."""
    return _number(match, "last10")


def action_blocker(match: dict[str, Any]) -> str | None:
    """Why the action of a match does not allow a BUY; None means it was active in the last 10 played minutes."""
    if not isinstance(match.get("action"), dict):
        return "action_missing"
    if "last10" not in match["action"]:  # an AlohaScan that does not know the last 10 minutes yet
        return "action_not_sent"
    points = last_points(match)
    if points is None:
        return "action_collecting"
    return None if points > 0 else "no_action_now"


def _market_ask(market: dict[str, Any] | None) -> Decimal | None:
    try:
        ask = Decimal(str(((market or {}).get("book") or {})["best_ask"]))
    except (ArithmeticError, KeyError, TypeError, ValueError):
        return None
    return ask if ask.is_finite() else None


def entry_rank(match: dict[str, Any]) -> tuple[int, int, Decimal, int]:
    """The same order as in AlohaScan (byAction, action-score.js), checked on the same data in both.

    Most points in the last 10 played minutes; then the younger match (fewer minutes played); then the
    higher lambda; the match id only makes the order the same everywhere. Smallest comes first.
    """
    points, played, value = last_points(match), _number(match, "played"), _match_lambda(match)
    try:
        number = int(str(match.get("source_match_id")))
    except ValueError:
        number = 0
    return (-points if points is not None else 1, played if played is not None else 999,
            -value if value is not None else Decimal("0"), number)


def next_choice(
    matches: list[dict[str, Any]], quotes: dict[str, dict[str, Any]], settings: dict[str, Any],
    price_margin: Decimal, now: datetime, compare_at_least: int = 1,
) -> str | None:
    """The match the bot would buy now if it were free; None when too few matches pass every rule.

    Display only. ``quotes`` are the dashboard prices; the LIVE worker checks its own again.
    """
    limit = Decimal(int(settings["max_buy_price_cents_x100"])) / Decimal("10000") + price_margin
    passed = []
    for match in matches:
        source_id = str(match.get("source_match_id") or "")
        quote = quotes.get(source_id) or {}
        ask = _market_ask({"book": {"best_ask": quote.get("best_ask")}})
        if quote.get("quoted") is not True or quote.get("source") == "stale" or ask is None or ask > limit:
            continue
        decision = evaluate_entry_candidate(match, None, now, max_live_minute=int(settings["exclude_minute"]),
                                            min_live_minute=int(settings["min_minute"]))
        # "market_data_missing" = every rule of the match itself is met
        if decision.reason == "market_data_missing" and action_blocker(match) is None:
            passed.append((entry_rank(match), source_id))
    return min(passed, key=lambda item: item[0])[1] if len(passed) >= max(1, compare_at_least) else None

"""Which live match the bot takes first, shared by the LIVE worker and the dashboard."""
from __future__ import annotations

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from .live_trading import LIMIT_BUY_TRIGGER_OFFSET
from .paper import evaluate_entry_candidate
from .price_steps import limit_x100, match_lambda

# Two matches whose lambda is the same to one decimal count as equal: then the shots on target decide.
LAMBDA_STEP = Decimal("0.1")


def _number(match: dict[str, Any], field: str) -> int | None:
    action = match.get("action")
    value = action.get(field) if isinstance(action, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def shots_on_target(match: dict[str, Any]) -> int:
    """Both teams together; a match without live statistics counts as zero and can still be bought."""
    return _number(match, "shots_on_target") or 0


def _market_ask(market: dict[str, Any] | None) -> Decimal | None:
    try:
        ask = Decimal(str(((market or {}).get("book") or {})["best_ask"]))
    except (ArithmeticError, KeyError, TypeError, ValueError):
        return None
    return ask if ask.is_finite() else None


def _minute(match: dict[str, Any]) -> int:
    value = match.get("minute")
    return value if isinstance(value, int) and not isinstance(value, bool) else 999


def entry_rank(match: dict[str, Any]) -> tuple[Decimal, int, int, Decimal, int]:
    """Smallest first: the higher lambda; almost equal, more shots on target; then the younger match.

    The exact lambda and the match id only make the order the same everywhere.
    """
    value = match_lambda(match) or Decimal("0")
    try:
        number = int(str(match.get("source_match_id")))
    except ValueError:
        number = 0
    return (-value.quantize(LAMBDA_STEP, rounding=ROUND_HALF_UP), -shots_on_target(match), _minute(match), -value, number)


def next_choice(
    matches: list[dict[str, Any]], quotes: dict[str, dict[str, Any]], settings: dict[str, Any], now: datetime,
) -> str | None:
    """The match the bot would buy now if it were free; None when none is at most one cent above its own price.

    One that can be bought now comes first, then one where the order would wait at its price.

    Display only. ``quotes`` are the dashboard prices; the LIVE worker checks its own again.
    """
    waiting = None
    for match in sorted(matches, key=entry_rank):
        source_id = str(match.get("source_match_id") or "")
        quote, limit = quotes.get(source_id) or {}, limit_x100(settings, match)
        ask = _market_ask({"book": {"best_ask": quote.get("best_ask")}})
        if (quote.get("quoted") is not True or quote.get("source") == "stale" or ask is None or limit is None
                or ask > Decimal(limit) / 10000 + LIMIT_BUY_TRIGGER_OFFSET):
            continue
        decision = evaluate_entry_candidate(match, None, now, max_live_minute=int(settings["exclude_minute"]),
                                            min_live_minute=int(settings["min_minute"]))
        # "market_data_missing" = every rule of the match itself is met
        if decision.reason == "market_data_missing":
            if ask * 10000 <= limit:
                return source_id
            waiting = waiting or source_id
    return waiting

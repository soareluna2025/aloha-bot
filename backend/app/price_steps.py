"""The most the bot pays for a match, by its lambda: six steps set by the owner.

One step covers every lambda from its lower bound up to the next one, so no match is without a price.
"""
from __future__ import annotations

from bisect import bisect_right
from decimal import Decimal
from typing import Any

# The step of a lambda: below 2.0, 2.0-2.5, 2.5-3.0, 3.0-3.3, 3.3-3.7, 3.7 and above.
BOUNDS = (Decimal("2.0"), Decimal("2.5"), Decimal("3.0"), Decimal("3.3"), Decimal("3.7"))
# Hundredths of a cent, the lowest lambda first.
DEFAULT_X100 = (7000, 7000, 7000, 9200, 9400, 9600)  # December 2026: under lambda 3 only a very low price did not lose
MIN_X100, MAX_X100 = 5000, 9800


def match_lambda(match: dict[str, Any]) -> Decimal | None:
    """AlohaScan's lambda for the match; None when it is missing or unusable."""
    try:
        value = Decimal(str(match["lambda_total"]))
    except (ArithmeticError, KeyError, TypeError, ValueError):
        return None
    return value if value.is_finite() and value > 0 else None


def checked(steps: Any) -> tuple[int, ...]:
    """The six prices, or ValueError."""
    if not isinstance(steps, (list, tuple)) or len(steps) != len(BOUNDS) + 1:
        raise ValueError("buy_steps_x100 must hold six prices")
    for price in steps:
        if isinstance(price, bool) or not isinstance(price, int) or not MIN_X100 <= price <= MAX_X100:
            raise ValueError(f"every BUY price must be between {MIN_X100} and {MAX_X100}")
    return tuple(steps)


def limit_x100(settings: dict[str, Any], match: dict[str, Any]) -> int | None:
    """The most that may be paid for this match; None when its lambda is not known."""
    value = match_lambda(match)
    return None if value is None else checked(settings.get("buy_steps_x100"))[bisect_right(BOUNDS, value)]

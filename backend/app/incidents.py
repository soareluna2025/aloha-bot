"""Turns repeated health readings into one "down" and one "restored" message.

Pure standard library: used by the bot's own monitor and by the separate watchdog.
The state is a plain dict that the caller stores, so a restart never repeats or loses a message.
"""
from __future__ import annotations

from typing import Any

DOWN_AFTER_SECONDS = 120
UP_AFTER_SECONDS = 30


def observe(
    state: dict[str, Any], key: str, healthy: bool | None, now: float, *,
    down_after: float = DOWN_AFTER_SECONDS, up_after: float = UP_AFTER_SECONDS,
) -> tuple[str, float] | None:
    """Record one reading. Returns ("down", seconds) or ("up", seconds) when a message is due.

    ``healthy=None`` means "cannot be judged now": nothing changes and no time is counted.
    """
    item = state.get(key)
    if healthy is None:
        if item and not item.get("notified"):
            state.pop(key)
        return None
    if healthy:
        if not item:
            return None
        if not item.get("notified"):
            state.pop(key)
            return None
        up_since = item.setdefault("up_since", now)
        if now - up_since < up_after:
            return None
        state.pop(key)
        return "up", max(0.0, up_since - item["since"])
    if not item:
        item = state[key] = {"since": now, "notified": False}
    item.pop("up_since", None)
    if item["notified"] or now - item["since"] < down_after:
        return None
    item["notified"] = True
    return "down", now - item["since"]


def duration(seconds: float) -> str:
    minutes = max(1, round(seconds / 60))
    hours, rest = divmod(minutes, 60)
    if not hours:
        return f"{minutes} min"
    return f"{hours} h {rest} min" if rest else f"{hours} h"

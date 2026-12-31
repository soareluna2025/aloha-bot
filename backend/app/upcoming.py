"""What AlohaScan says comes next, only to be shown on the "Cursa" page.

Kept in memory, sent again by AlohaScan at least once a minute. The bot never chooses or buys from it.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

MAX_MATCHES = 60
STARTED_KEPT = timedelta(minutes=30)  # a match that has just begun stays until it may join the race


def _text(value: Any, limit: int) -> str | None:
    return value.strip()[:limit] or None if isinstance(value, str) else None


def _side(value: Any) -> dict[str, Any]:
    side = value if isinstance(value, dict) else {}
    logo = _text(side.get("logo"), 2048)
    return {"name": _text(side.get("name"), 120) or "?", "logo": logo if logo and logo.startswith("https://") else None}


def _clean(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    try:
        kickoff = datetime.fromisoformat(str(item.get("kickoff_utc")).replace("Z", "+00:00"))
    except ValueError:
        return None
    if kickoff.tzinfo is None:
        return None
    minute, value = item.get("minute"), item.get("lambda_total")
    return {
        "id": str(item.get("id") or "")[:160], "home": _side(item.get("home")), "away": _side(item.get("away")),
        "competition": _text(item.get("competition"), 160),
        "kickoff_utc": kickoff.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        "lambda_total": value if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < value <= 20 else None,
        "minute": minute if isinstance(minute, int) and not isinstance(minute, bool) and 0 <= minute <= 150 else None,
    }


class UpcomingMatches:
    def __init__(self) -> None:
        self._matches: list[dict[str, Any]] | None = None  # None = nothing received since the start

    def put(self, value: Any) -> None:
        """A message without a list, or with something else in its place, changes nothing."""
        if isinstance(value, list):
            cleaned = [match for match in map(_clean, value[:MAX_MATCHES]) if match and match["id"]]
            self._matches = sorted(cleaned, key=lambda match: match["kickoff_utc"])

    def current(self, now: datetime) -> list[dict[str, Any]] | None:
        if self._matches is None:
            return None
        limit = (now - STARTED_KEPT).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        return [match for match in self._matches if match["kickoff_utc"] >= limit]

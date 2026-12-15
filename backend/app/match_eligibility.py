from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

GOAL_CONFIRMATION_SECONDS = 300
DEFAULT_MAX_MATCH_MINUTE = 60
FINISHED_STATUSES = {"ft", "aet", "pen", "full_time", "finished", "cancelled", "canceled", "abandoned"}
FINISHED_SHORTS = {"FT", "AET", "PEN", "CANC", "ABD", "AWD", "WO"}


def _parse_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def _card_counts(match: dict[str, Any]) -> tuple[int, int]:
    cards = match.get("cards") or {}
    red = match.get("red_cards") or {}
    home = cards.get("home_red", red.get("home", 0))
    away = cards.get("away_red", red.get("away", 0))
    try:
        return max(0, int(home or 0)), max(0, int(away or 0))
    except (TypeError, ValueError):
        return 0, 0


def within_selection_window(
    match: dict[str, Any],
    now_utc: datetime | None = None,
    *,
    upcoming_hours: int = 36,
) -> bool:
    """Only live fixtures or kickoffs in the next 36 hours belong in the queue."""
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    status = str(match.get("status") or "").casefold().replace("-", "_")
    status_short = str(match.get("status_short") or "").upper()
    live_codes = {"1H", "2H", "LIVE", "ET", "P", "HT", "BT"}
    live_statuses = {"live", "in_play", "inplay", "first_half", "second_half", "halftime", "extra_time", "penalties"}
    if status_short in live_codes or status in live_statuses:
        return True
    kickoff = _parse_utc(match.get("kickoff_utc"))
    if kickoff is None:
        return False
    current = now.astimezone(timezone.utc)
    return current <= kickoff <= current + timedelta(hours=upcoming_hours)


def advance_eligibility(
    match: dict[str, Any],
    previous: dict[str, Any] | None,
    now_utc: str,
    *,
    max_match_minute: int = DEFAULT_MAX_MATCH_MINUTE,
) -> dict[str, Any]:
    """Advance the persisted eligibility state from one AlohaScan snapshot."""
    previous = previous or {}
    previous_state = str(previous.get("state") or "eligible")
    now = _parse_utc(now_utc) or datetime.now(timezone.utc)

    # Terminal disqualifications cannot be reversed by a later stale/partial update.
    if previous_state == "disqualified":
        return {**previous, "state": "disqualified"}

    status = str(match.get("status") or "").casefold().replace("-", "_")
    status_short = str(match.get("status_short") or "").upper()
    if status in FINISHED_STATUSES or status_short in FINISHED_SHORTS:
        return {"state": "disqualified", "reason": "match_finished", "goal_detected_at_utc": None}
    home_red, away_red = _card_counts(match)
    if home_red + away_red > 0:
        return {"state": "disqualified", "reason": "red_card", "goal_detected_at_utc": None}

    minute = match.get("minute", match.get("elapsed_minute"))
    added_time = match.get("added_time") or 0
    try:
        effective_minute = int(minute) + int(added_time) if minute is not None else None
        if effective_minute is not None and effective_minute >= max_match_minute:
            return {"state": "disqualified", "reason": "minute_limit_exceeded", "goal_detected_at_utc": None}
    except (TypeError, ValueError):
        return {"state": "disqualified", "reason": "invalid_match_minute", "goal_detected_at_utc": None}

    score = match.get("score") or {}
    try:
        home_score = int(score.get("home") or 0)
        away_score = int(score.get("away") or 0)
    except (TypeError, ValueError):
        return {"state": "disqualified", "reason": "invalid_score", "goal_detected_at_utc": None}

    goal_status = str(
        match.get("goal_confirmation_status")
        or match.get("goal_status")
        or ""
    ).casefold()
    if goal_status in {"confirmed", "standing", "valid"}:
        return {"state": "disqualified", "reason": "goal_confirmed", "goal_detected_at_utc": previous.get("goal_detected_at_utc")}
    if goal_status in {"annulled", "disallowed", "cancelled"} and home_score == 0 and away_score == 0:
        return {"state": "eligible", "reason": None, "goal_detected_at_utc": None}

    if home_score == 0 and away_score == 0:
        return {"state": "eligible", "reason": None, "goal_detected_at_utc": None}

    detected = previous.get("goal_detected_at_utc")
    detected_at = _parse_utc(detected)
    if previous_state != "goal_pending" or detected_at is None:
        detected = now.isoformat().replace("+00:00", "Z")
        return {"state": "goal_pending", "reason": "goal_confirmation_pending", "goal_detected_at_utc": detected}

    elapsed = (now - detected_at).total_seconds()
    if elapsed >= GOAL_CONFIRMATION_SECONDS:
        return {"state": "disqualified", "reason": "goal_confirmed_after_grace_period", "goal_detected_at_utc": detected}
    return {"state": "goal_pending", "reason": "goal_confirmation_pending", "goal_detected_at_utc": detected}

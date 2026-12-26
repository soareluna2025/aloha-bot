from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

GOAL_CONFIRMATION_SECONDS = 300
DEFAULT_MAX_MATCH_MINUTE = 70
# A match the owner sent by hand after kick-off: his choice replaces the minute slider for it.
SENT_LIVE_MAX_MINUTE = 90
FINISHED_STATUSES = {"ft", "aet", "pen", "full_time", "finished", "cancelled", "canceled", "abandoned"}
FINISHED_SHORTS = {"FT", "AET", "PEN", "CANC", "ABD", "AWD", "WO"}


def minute_limit_for(match: dict[str, Any], slider_minute: int) -> int:
    """The exclusion minute of one match: the slider, or minute 90 when it was sent by hand after kick-off."""
    return SENT_LIVE_MAX_MINUTE if match.get("ignore_minute_limit") is True else slider_minute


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
    """Apply the five-minute VAR observation window to successive AlohaScan snapshots.

    A non-zero score starts a 300-second pending window. The fixture stays visible
    but purchases are suspended. A later snapshot still showing a goal after the
    window disqualifies it. A return to 0-0 clears the timer and restores eligibility,
    provided no independent exclusion applies. The minute-70 cutoff applies only
    while the score is 0-0.
    """
    previous = previous or {}
    max_match_minute = minute_limit_for(match, max_match_minute)
    if previous.get("reason") == "minute_limit_exceeded" and match.get("ignore_minute_limit") is True:
        previous = {}  # sent again by hand: judged from its latest data, under the new limit
    previous_state = str(previous.get("state") or "eligible")
    previous_reason = previous.get("reason")
    now = _parse_utc(now_utc) or datetime.now(timezone.utc)

    status = str(match.get("status") or "").casefold().replace("-", "_")
    status_short = str(match.get("status_short") or "").upper()
    if status in FINISHED_STATUSES or status_short in FINISHED_SHORTS:
        return {"state": "disqualified", "reason": "match_finished", "goal_detected_at_utc": None}

    home_red, away_red = _card_counts(match)
    if home_red + away_red > 0:
        return {"state": "disqualified", "reason": "red_card", "goal_detected_at_utc": None}

    if previous_state == "disqualified" and previous_reason != "goal_confirmed_after_grace_period":
        return {**previous, "state": "disqualified"}

    score = match.get("score")
    if not isinstance(score, dict):
        score = {}
    home_raw, away_raw = score.get("home"), score.get("away")
    if home_raw is None or away_raw is None:
        # Never clear a pending VAR timer because a snapshot omitted score fields.
        if previous_state == "goal_pending":
            return {
                "state": "goal_pending",
                "reason": "goal_confirmation_pending",
                "goal_detected_at_utc": previous.get("goal_detected_at_utc"),
            }
        upcoming_statuses = {"not_started", "scheduled", "fixture", "upcoming", "ns"}
        if home_raw is None and away_raw is None and (status in upcoming_statuses or status_short in {"NS", "TBD"}):
            home_score = away_score = 0
        else:
            return {"state": "disqualified", "reason": "invalid_score", "goal_detected_at_utc": None}
    else:
        try:
            home_score, away_score = int(home_raw), int(away_raw)
            if home_score < 0 or away_score < 0:
                raise ValueError("negative score")
        except (TypeError, ValueError):
            if previous_state == "goal_pending":
                return {
                    "state": "goal_pending",
                    "reason": "goal_confirmation_pending",
                    "goal_detected_at_utc": previous.get("goal_detected_at_utc"),
                }
            return {"state": "disqualified", "reason": "invalid_score", "goal_detected_at_utc": None}

    try:
        minute = match.get("minute", match.get("elapsed_minute"))
        added_time = match.get("added_time") or 0
        effective_minute = int(minute) + int(added_time) if minute is not None else None
    except (TypeError, ValueError):
        return {"state": "disqualified", "reason": "invalid_match_minute", "goal_detected_at_utc": None}

    # The 70-minute exclusion is specifically for 0-0 fixtures. A goal under VAR
    # review keeps its own five-minute window even if the match clock reaches 70.
    if home_score == 0 and away_score == 0:
        if effective_minute is not None and effective_minute >= max_match_minute:
            return {"state": "disqualified", "reason": "minute_limit_exceeded", "goal_detected_at_utc": None}
        return {"state": "eligible", "reason": None, "goal_detected_at_utc": None}

    # A prior goal-based exclusion can be reversed only when a later authoritative
    # snapshot actually returns the score to 0-0 (handled above). Other exclusions
    # such as red card or match end remain terminal.
    if previous_state == "disqualified":
        return {**previous, "state": "disqualified"}

    detected = previous.get("goal_detected_at_utc")
    detected_at = _parse_utc(detected)
    if previous_state != "goal_pending" or detected_at is None:
        detected = now.isoformat().replace("+00:00", "Z")
        return {"state": "goal_pending", "reason": "goal_confirmation_pending", "goal_detected_at_utc": detected}

    elapsed = (now - detected_at).total_seconds()
    if elapsed >= GOAL_CONFIRMATION_SECONDS:
        return {
            "state": "disqualified",
            "reason": "goal_confirmed_after_grace_period",
            "goal_detected_at_utc": detected,
        }

    return {"state": "goal_pending", "reason": "goal_confirmation_pending", "goal_detected_at_utc": detected}

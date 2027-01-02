"""How close a match came to its price before it was lost; written once per match, for calibrating the prices.

Nothing is decided from it. With every AlohaScan batch the price already read for the screen is compared with the
lowest one seen so far. When a goal, a red card, the last minute or the removal ends a match that was not bought,
one ``match_missed`` row goes to the audit log. The lows are kept in the database, so a restart loses nothing.
"""
from __future__ import annotations

import threading
from decimal import Decimal
from typing import Any

from .entry_choice import _market_ask
from .match_eligibility import match_minute
from .price_steps import limit_x100, match_lambda

STATE_NAME = "price_lows"


def _sides(values: Any, home: str, away: str) -> int:
    values = values if isinstance(values, dict) else {}
    return int(values.get(home) or 0) + int(values.get(away) or 0)


def _name(match: dict[str, Any]) -> str:
    return " - ".join(str((match.get(side) or {}).get("name") or "?") for side in ("home_team", "away_team"))


class MissedMatches:
    def __init__(self, database: Any) -> None:
        self.database = database
        self._lows: dict[str, dict[str, Any]] | None = None
        self._lock = threading.Lock()

    def _load(self) -> dict[str, dict[str, Any]]:
        if self._lows is None:
            self._lows = dict(self.database.get_monitor_state(STATE_NAME) or {})
        return self._lows

    def note(self, matches: list[dict[str, Any]], quotes: dict[str, dict[str, Any]], now_utc: str) -> None:
        """One AlohaScan batch; ``quotes`` are the dashboard prices by match id."""
        with self._lock:
            self._note(matches, quotes, now_utc)

    def _note(self, matches: list[dict[str, Any]], quotes: dict[str, dict[str, Any]], now_utc: str) -> None:
        lows, settings, changed = self._load(), self.database.get_bot_settings(), False
        running = self.database.live_engine_running()
        for match in matches:
            source_id = str(match.get("source_match_id") or "")
            try:
                minute = match_minute(match)
                goals = _sides(match.get("score"), "home", "away")
                red = _sides(match.get("cards"), "home_red", "away_red")
            except (TypeError, ValueError):
                continue
            ended = ("goal" if goals else "red_card" if red
                     else "last_minute" if minute is not None and minute >= int(settings["exclude_minute"]) else None)
            if ended is not None:
                changed = self._finish(source_id, ended, minute, now_utc) or changed
                continue
            quote, limit = quotes.get(source_id) or {}, limit_x100(settings, match)
            ask = _market_ask({"book": {"best_ask": quote.get("best_ask")}})
            if (not running or minute is None or minute < int(settings["min_minute"]) or limit is None or ask is None
                    or quote.get("quoted") is not True or quote.get("source") == "stale"):
                continue
            low = lows.get(source_id)
            if low is None or ask < Decimal(low["lowest_ask"]) or limit != low["limit_x100"]:
                lowest = ask if low is None else min(ask, Decimal(low["lowest_ask"]))
                lows[source_id] = {
                    "match": _name(match), "lambda": str(match_lambda(match)), "limit_x100": limit,
                    "first_ask": low["first_ask"] if low else str(ask), "lowest_ask": str(lowest),
                    "lowest_minute": minute if low is None or ask == lowest else low["lowest_minute"],
                }
                changed = True
        if changed:
            self.database.save_monitor_state(STATE_NAME, lows)

    def removed(self, source_match_id: str, now_utc: str) -> None:
        with self._lock:
            if self._finish(str(source_match_id), "removed", None, now_utc):
                self.database.save_monitor_state(STATE_NAME, self._load())

    def _finish(self, source_id: str, ended: str, minute: int | None, now_utc: str) -> bool:
        low = self._load().pop(source_id, None)
        if low is None:
            return False
        if not self.database.match_was_bought(source_id):
            above = (Decimal(low["lowest_ask"]) * 100 - Decimal(low["limit_x100"]) / 100).normalize()
            self.database.record_missed_match(
                {"source_match_id": source_id, **low, "cents_above_price": format(above, "f"),
                 "ended_by": ended, "ended_minute": minute}, now_utc)
        return True

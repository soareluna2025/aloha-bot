"""Buttons under "FĂRĂ EVENIMENT POLYMARKET": link the names of a match from Telegram.

A wrong link would make the bot trade another match, so a tap only shows which names would be
linked; they are saved after a second tap, and the saved link can be undone from the same message.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from .private_market_data import _SIDE_SPLIT, name_matches, normalize_team, shares_word
from .team_aliases import AliasStore
from .telegram_texts import alert, safe

LOGGER = logging.getLogger(__name__)

EVENT_PREFIX = "live-error:v1:nomatch:"
Keyboard = list[list[dict[str, str]]]

_SCHEMA = """CREATE TABLE IF NOT EXISTS team_link_choices (
    id INTEGER PRIMARY KEY AUTOINCREMENT, source_match_id TEXT NOT NULL, home TEXT NOT NULL, away TEXT NOT NULL,
    candidate TEXT NOT NULL, saved_json TEXT, UNIQUE(source_match_id, candidate)
)"""


def offer(database: Any, match: dict[str, Any], candidates: list[str]) -> None:
    """Remember what the buttons of this match mean, before its message is sent."""
    source_id = str(match.get("source_match_id") or "")
    home, away = (str((match.get(side) or {}).get("name") or "") for side in ("home_team", "away_team"))
    if not (source_id and home and away):
        return
    with database.connection() as conn:
        conn.execute(_SCHEMA)
        conn.executemany(
            "INSERT OR IGNORE INTO team_link_choices(source_match_id,home,away,candidate) VALUES(?,?,?,?)",
            [(source_id, home, away, name) for name in candidates if len(_SIDE_SPLIT.split(name)) == 2])


def keyboard_for(database: Any, event_id: str) -> Keyboard | None:
    if not event_id.startswith(EVENT_PREFIX):
        return None
    with database.connection() as conn:
        conn.execute(_SCHEMA)
        rows = conn.execute("SELECT id,candidate FROM team_link_choices WHERE source_match_id=? ORDER BY id",
                            (event_id[len(EVENT_PREFIX):],)).fetchall()
    return _choices(rows) or None


def _choices(rows: list[Any]) -> Keyboard:
    return [[{"text": f"🔗 {row['candidate']}", "callback_data": f"link:ask:{row['id']}"}] for row in rows[:5]]


def _pairs(home: str, away: str, candidate: str) -> list[tuple[str, str]]:
    """(our name, Polymarket name) for both teams; Polymarket may list them the other way round."""
    first, second = (part.strip() for part in _SIDE_SPLIT.split(candidate))

    def likeness(one: str, two: str) -> int:
        return sum(2 * name_matches(ours, theirs) + shares_word(ours, theirs)
                   for ours, theirs in ((home, one), (away, two)))

    if likeness(second, first) > likeness(first, second):
        first, second = second, first
    return [(home, first), (away, second)]


def handle(database: Any, data: str) -> tuple[str, Keyboard | None]:
    """The new text and buttons of the message whose button was tapped."""
    parts = data.split(":")
    if len(parts) != 3 or parts[0] != "link" or not parts[2].isdigit():
        return alert("⚠️", "BUTON NECUNOSCUT"), None
    action, choice_id = parts[1], int(parts[2])
    with database.connection() as conn:
        conn.execute(_SCHEMA)
        row = conn.execute("SELECT * FROM team_link_choices WHERE id=?", (choice_id,)).fetchone()
        siblings = conn.execute("SELECT id,candidate FROM team_link_choices WHERE source_match_id=? ORDER BY id",
                                (row["source_match_id"],)).fetchall() if row else []
    if row is None:
        return alert("⚠️", "MECIUL NU MAI ESTE ÎN LISTĂ"), None
    title = f"<b>{safe(row['home'])} – {safe(row['away'])}</b>"
    pairs = _pairs(row["home"], row["away"], row["candidate"])
    lines = [f"{safe(ours)} = <b>{safe(theirs)}</b>" for ours, theirs in pairs]
    store = AliasStore(database.path)

    if action == "ask":
        return alert("🔗", "LEGI ACESTE ECHIPE?", title, *lines,
                     "Verifică: dacă sunt alte echipe, botul ar cumpăra alt meci."), [[
                         {"text": "✅ Da, leagă", "callback_data": f"link:yes:{choice_id}"},
                         {"text": "✖️ Nu", "callback_data": f"link:no:{choice_id}"}]]
    if action == "no":
        return alert("🔍", "FĂRĂ EVENIMENT POLYMARKET", title, "Alege meciul corect:"), _choices(siblings)
    if action == "yes":
        saved = json.loads(row["saved_json"] or "[]")
        for ours, theirs in pairs:
            if not name_matches(ours, theirs) and store.remember(normalize_team(ours), normalize_team(theirs)):
                saved.append([ours, theirs])
        if any(not name_matches(ours, theirs)
               and normalize_team(theirs) not in store.load().get(" ".join(sorted(normalize_team(ours))), ())
               for ours, theirs in pairs):
            return alert("❌", "NU S-A SALVAT", title, "Încearcă din nou."), [[
                {"text": "🔗 Încearcă din nou", "callback_data": f"link:yes:{choice_id}"}]]
        _save(database, choice_id, saved)
        return alert("✅", "ECHIPE LEGATE", title, *lines, "Prețul apare la următoarea citire."), [[
            {"text": "↩️ Anulează legătura", "callback_data": f"link:undo:{choice_id}"}]]
    if action == "undo":
        for ours, theirs in json.loads(row["saved_json"] or "[]"):
            store.forget_pair(normalize_team(ours), normalize_team(theirs))
        _save(database, choice_id, [])
        return alert("↩️", "LEGĂTURĂ ANULATĂ", title, "Alege meciul corect:"), _choices(siblings)
    return alert("⚠️", "BUTON NECUNOSCUT"), None


def _save(database: Any, choice_id: int, saved: list[list[str]]) -> None:
    with database.connection() as conn:
        conn.execute("UPDATE team_link_choices SET saved_json=? WHERE id=?",
                     (json.dumps(saved, ensure_ascii=False), choice_id))

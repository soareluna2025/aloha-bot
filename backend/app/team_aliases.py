"""Learned team names: AlohaScan name -> name used by Polymarket.

Command line (on the server):
  python -m backend.app.team_aliases list
  python -m backend.app.team_aliases add "Pusamania Borneo" "Borneo Samarinda"
  python -m backend.app.team_aliases remove "Pusamania Borneo"
"""
from __future__ import annotations

import logging
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from .db import DEFAULT_DB_PATH

LOGGER = logging.getLogger(__name__)

_SCHEMA = """CREATE TABLE IF NOT EXISTS team_aliases (
    aloha_key TEXT NOT NULL, polymarket_key TEXT NOT NULL, PRIMARY KEY (aloha_key, polymarket_key)
)"""


def alias_key(tokens: frozenset[str]) -> str:
    return " ".join(sorted(tokens))


class AliasStore:
    """A storage failure never stops price reading: it only means no learned names."""

    def __init__(self, path: Path = DEFAULT_DB_PATH) -> None:
        self._path = Path(path)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._path, timeout=5)
        conn.execute(_SCHEMA)
        return conn

    def load(self) -> dict[str, set[frozenset[str]]]:
        found: dict[str, set[frozenset[str]]] = {}
        try:
            with closing(self._connect()) as conn:
                for aloha, polymarket in conn.execute("SELECT aloha_key, polymarket_key FROM team_aliases"):
                    found.setdefault(aloha, set()).add(frozenset(polymarket.split()))
        except sqlite3.Error as exc:
            LOGGER.warning("Team aliases unavailable: %s", type(exc).__name__)
        return found

    def remember(self, aloha: frozenset[str], polymarket: frozenset[str]) -> bool:
        try:
            with closing(self._connect()) as conn, conn:
                cursor = conn.execute("INSERT OR IGNORE INTO team_aliases VALUES (?,?)",
                                      (alias_key(aloha), alias_key(polymarket)))
                return cursor.rowcount == 1
        except sqlite3.Error as exc:
            LOGGER.warning("Team alias not saved: %s", type(exc).__name__)
            return False

    def forget_pair(self, aloha: frozenset[str], polymarket: frozenset[str]) -> int:
        with closing(self._connect()) as conn, conn:
            return conn.execute("DELETE FROM team_aliases WHERE aloha_key=? AND polymarket_key=?",
                                (alias_key(aloha), alias_key(polymarket))).rowcount

    def forget(self, aloha: frozenset[str]) -> int:
        with closing(self._connect()) as conn, conn:
            return conn.execute("DELETE FROM team_aliases WHERE aloha_key=?", (alias_key(aloha),)).rowcount


def main(argv: list[str]) -> int:
    from .private_market_data import normalize_team

    store = AliasStore()
    if argv[:1] == ["list"] and len(argv) == 1:
        for aloha, names in sorted(store.load().items()):
            for name in names:
                print(f"{aloha} = {alias_key(name)}")
    elif argv[:1] == ["add"] and len(argv) == 3:
        added = store.remember(normalize_team(argv[1]), normalize_team(argv[2]))
        print("salvat" if added else "exista deja sau nu s-a putut salva")
    elif argv[:1] == ["remove"] and len(argv) == 2:
        print(f"sterse: {store.forget(normalize_team(argv[1]))}")
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

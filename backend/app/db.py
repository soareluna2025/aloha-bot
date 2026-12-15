from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .match_eligibility import advance_eligibility, within_selection_window

DEFAULT_DB_PATH = Path(os.getenv("ALOHABOT_DB_PATH", "/var/lib/aloha-bot/aloha-bot.sqlite3"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS bot_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    state TEXT NOT NULL DEFAULT 'stopped' CHECK (state IN ('stopped','running','stopping','error')),
    message TEXT NOT NULL DEFAULT 'Motorul de tranzacționare nu este activat.',
    updated_at_utc TEXT NOT NULL
);
INSERT OR IGNORE INTO bot_state (id, state, message, updated_at_utc)
VALUES (1, 'stopped', 'Motorul de tranzacționare nu este activat.', strftime('%Y-%m-%dT%H:%M:%fZ','now'));
CREATE TABLE IF NOT EXISTS capital_state (
    id INTEGER PRIMARY KEY CHECK (id = 1), currency TEXT NOT NULL DEFAULT 'USDC',
    available TEXT, locked TEXT, net_profit TEXT, reconciled_at_utc TEXT
);
INSERT OR IGNORE INTO capital_state (id, currency) VALUES (1, 'USDC');
CREATE TABLE IF NOT EXISTS positions (
    id TEXT PRIMARY KEY, source_match_id TEXT, match_name TEXT NOT NULL, market TEXT NOT NULL,
    status TEXT NOT NULL, average_entry_price TEXT, filled_shares TEXT, invested TEXT,
    entry_minute INTEGER, created_at_utc TEXT NOT NULL, updated_at_utc TEXT NOT NULL, closed_at_utc TEXT
);
CREATE INDEX IF NOT EXISTS idx_positions_status ON positions(status, updated_at_utc);
CREATE TABLE IF NOT EXISTS orders (
    id TEXT PRIMARY KEY, idempotency_key TEXT NOT NULL UNIQUE, position_id TEXT REFERENCES positions(id),
    match_id TEXT, market TEXT NOT NULL, side TEXT NOT NULL CHECK (side IN ('BUY','SELL')),
    status TEXT NOT NULL, requested_shares TEXT, filled_shares TEXT, average_price TEXT, fees TEXT,
    exchange_order_id TEXT UNIQUE, created_at_utc TEXT NOT NULL, updated_at_utc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status, updated_at_utc);
CREATE TABLE IF NOT EXISTS order_fills (
    id TEXT PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders(id), exchange_fill_id TEXT NOT NULL UNIQUE,
    side TEXT NOT NULL CHECK (side IN ('BUY','SELL')), shares TEXT NOT NULL, price TEXT NOT NULL,
    fee TEXT NOT NULL DEFAULT '0', filled_at_utc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_order_fills_order ON order_fills(order_id, filled_at_utc);
CREATE TABLE IF NOT EXISTS capital_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT NOT NULL CHECK (event_type IN ('deposit','withdrawal','buy_fill','sell_proceeds','fee','settlement','adjustment')),
    amount TEXT NOT NULL, currency TEXT NOT NULL DEFAULT 'USDC', balance_after TEXT,
    order_id TEXT REFERENCES orders(id), external_ref TEXT UNIQUE, created_at_utc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_capital_ledger_time ON capital_ledger(created_at_utc DESC);
CREATE TABLE IF NOT EXISTS operations (
    id INTEGER PRIMARY KEY AUTOINCREMENT, match_name TEXT, description TEXT NOT NULL,
    type TEXT NOT NULL, status TEXT NOT NULL, amount TEXT, net_profit TEXT,
    timestamp_utc TEXT NOT NULL, external_id TEXT UNIQUE
);
CREATE INDEX IF NOT EXISTS idx_operations_time ON operations(timestamp_utc DESC);
CREATE TABLE IF NOT EXISTS service_checks (
    service TEXT PRIMARY KEY, status TEXT NOT NULL DEFAULT 'unknown', checked_at_utc TEXT, detail TEXT
);
CREATE TABLE IF NOT EXISTS match_feed_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL, source_match_id TEXT NOT NULL,
    payload_json TEXT NOT NULL, source_updated_at_utc TEXT, received_at_utc TEXT NOT NULL,
    UNIQUE(source, source_match_id, source_updated_at_utc)
);
CREATE INDEX IF NOT EXISTS idx_match_feed_received ON match_feed_snapshots(received_at_utc DESC);
CREATE TABLE IF NOT EXISTS selected_matches (
    source_match_id TEXT PRIMARY KEY,
    selection_order INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    source_updated_at_utc TEXT NOT NULL,
    received_at_utc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_selected_matches_order ON selected_matches(selection_order, received_at_utc);
CREATE TABLE IF NOT EXISTS match_eligibility (
    source_match_id TEXT PRIMARY KEY,
    state TEXT NOT NULL CHECK (state IN ('eligible','goal_pending','disqualified')),
    reason TEXT,
    goal_detected_at_utc TEXT,
    updated_at_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, event_type TEXT NOT NULL, detail TEXT NOT NULL,
    created_at_utc TEXT NOT NULL
);
"""


class Database:
    def __init__(self, path: Path = DEFAULT_DB_PATH) -> None:
        self.path = path

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as conn:
            conn.executescript(SCHEMA)
            conn.execute("PRAGMA user_version = 3")

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=10, isolation_level="DEFERRED")
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 10000")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def health(self) -> dict[str, Any]:
        with self.connection() as conn:
            conn.execute("SELECT 1").fetchone()
            version = conn.execute("PRAGMA user_version").fetchone()[0]
        return {"status": "connected", "schema_version": version}

    def ingest_aloha_matches(self, matches: list[dict[str, Any]], received_at: str) -> dict[str, int]:
        inserted = updated = duplicates = stale = 0
        eligibility_matches: list[dict[str, Any]] = []
        with self.connection() as conn:
            for match in matches:
                match_id = match["source_match_id"]
                source_updated = match["updated_at_utc"]
                payload = json.dumps(match, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
                previous = conn.execute(
                    "SELECT selection_order, payload_json, source_updated_at_utc FROM selected_matches WHERE source_match_id=?",
                    (match_id,),
                ).fetchone()
                if previous and source_updated < previous["source_updated_at_utc"]:
                    stale += 1
                    continue
                if previous and source_updated == previous["source_updated_at_utc"] and payload == previous["payload_json"]:
                    duplicates += 1
                    eligibility_matches.append(json.loads(previous["payload_json"]))
                    continue
                if previous:
                    # Keep the first real pre-match Lambda immutable across later live snapshots.
                    previous_payload = json.loads(previous["payload_json"])
                    previous_lambda_home = previous_payload.get("lambda_home")
                    previous_lambda_away = previous_payload.get("lambda_away")
                    previous_lambda = previous_payload.get("lambda_total")
                    previous_lambda_v2 = previous_payload.get("lambda_v2_total")
                    if previous_lambda_home is not None:
                        match["lambda_home"] = previous_lambda_home
                    if previous_lambda_away is not None:
                        match["lambda_away"] = previous_lambda_away
                    if previous_lambda is not None:
                        match["lambda_total"] = previous_lambda
                    if previous_lambda_v2 is not None:
                        match["lambda_v2_total"] = previous_lambda_v2
                    payload = json.dumps(match, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
                    # Updates retain the original local order; AlohaScan does not send selection_order.
                    conn.execute(
                        """UPDATE selected_matches SET payload_json=?, source_updated_at_utc=?,
                           received_at_utc=? WHERE source_match_id=?""",
                        (payload, source_updated, received_at, match_id),
                    )
                    updated += 1
                else:
                    next_order = conn.execute(
                        "SELECT COALESCE(MAX(selection_order), 0) + 1 FROM selected_matches"
                    ).fetchone()[0]
                    conn.execute(
                        """INSERT INTO selected_matches
                           (source_match_id, selection_order, payload_json, source_updated_at_utc, received_at_utc)
                           VALUES (?,?,?,?,?)""",
                        (match_id, next_order, payload, source_updated, received_at),
                    )
                    inserted += 1
                conn.execute(
                    """INSERT OR IGNORE INTO match_feed_snapshots
                       (source, source_match_id, payload_json, source_updated_at_utc, received_at_utc)
                       VALUES ('aloha',?,?,?,?)""",
                    (match_id, payload, source_updated, received_at),
                )
                eligibility_matches.append(match)
            for match in eligibility_matches:
                match_id = str(match["source_match_id"])
                prior = conn.execute(
                    "SELECT state, reason, goal_detected_at_utc FROM match_eligibility WHERE source_match_id=?",
                    (match_id,),
                ).fetchone()
                eligibility = advance_eligibility(
                    match, dict(prior) if prior else None, received_at,
                )
                conn.execute(
                    """INSERT INTO match_eligibility
                       (source_match_id,state,reason,goal_detected_at_utc,updated_at_utc)
                       VALUES (?,?,?,?,?) ON CONFLICT(source_match_id) DO UPDATE SET
                       state=excluded.state, reason=excluded.reason,
                       goal_detected_at_utc=excluded.goal_detected_at_utc,
                       updated_at_utc=excluded.updated_at_utc""",
                    (match_id, eligibility["state"], eligibility.get("reason"),
                     eligibility.get("goal_detected_at_utc"), received_at),
                )
            conn.execute(
                "INSERT INTO audit_log(event_type, detail, created_at_utc) VALUES (?,?,?)",
                ("aloha_matches_received", json.dumps({"inserted": inserted, "updated": updated,
                 "duplicates": duplicates, "stale": stale}, separators=(",", ":")), received_at),
            )
        return {"inserted": inserted, "updated": updated, "duplicates": duplicates, "stale": stale}

    def active_position_match_ids(self) -> set[str]:
        with self.connection() as conn:
            rows = conn.execute(
                """SELECT DISTINCT source_match_id FROM positions
                   WHERE status IN ('open','partially_filled','closing') AND source_match_id IS NOT NULL"""
            ).fetchall()
        return {str(row["source_match_id"]) for row in rows}

    def fill_missing_lambda_components(
        self, values: dict[str, tuple[float, float]], updated_at: str
    ) -> int:
        """Fill absent pre-match Lambda components once; never overwrite received values."""
        updated = 0
        with self.connection() as conn:
            for source_match_id, pair in values.items():
                row = conn.execute(
                    "SELECT payload_json FROM selected_matches WHERE source_match_id=?",
                    (str(source_match_id),),
                ).fetchone()
                if row is None:
                    continue
                payload = json.loads(row["payload_json"])
                home, away = pair
                changed = False
                if payload.get("lambda_home") is None:
                    payload["lambda_home"] = home
                    changed = True
                if payload.get("lambda_away") is None:
                    payload["lambda_away"] = away
                    changed = True
                if not changed:
                    continue
                conn.execute(
                    "UPDATE selected_matches SET payload_json=? WHERE source_match_id=?",
                    (json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True),
                     str(source_match_id)),
                )
                updated += 1
            if updated:
                conn.execute(
                    "INSERT INTO audit_log(event_type, detail, created_at_utc) VALUES (?,?,?)",
                    ("aloha_lambda_enriched", json.dumps({"matches_updated": updated}, separators=(",", ":")), updated_at),
                )
        return updated

    def selected_matches(self) -> list[dict[str, Any]]:
        with self.connection() as conn:
            rows = conn.execute(
                """SELECT s.payload_json,e.state AS eligibility_state,e.reason AS eligibility_reason,
                          e.goal_detected_at_utc
                   FROM selected_matches s LEFT JOIN match_eligibility e
                     ON e.source_match_id=s.source_match_id
                   ORDER BY s.selection_order ASC, s.received_at_utc ASC"""
            ).fetchall()
        result = []
        for row in rows:
            payload = json.loads(row["payload_json"])
            payload["eligibility_state"] = row["eligibility_state"] or "eligible"
            payload["eligibility_reason"] = row["eligibility_reason"]
            payload["goal_detected_at_utc"] = row["goal_detected_at_utc"]
            payload["purchase_suspended"] = payload["eligibility_state"] == "goal_pending"
            result.append(payload)
        return result

    def remove_selected_match(self, source_match_id: str, removed_at: str) -> bool:
        with self.connection() as conn:
            cursor = conn.execute("DELETE FROM selected_matches WHERE source_match_id=?", (source_match_id,))
            if cursor.rowcount:
                conn.execute("DELETE FROM match_eligibility WHERE source_match_id=?", (source_match_id,))
                conn.execute(
                    "INSERT INTO audit_log(event_type, detail, created_at_utc) VALUES (?,?,?)",
                    ("aloha_match_removed", source_match_id, removed_at),
                )
            return cursor.rowcount > 0

    @staticmethod
    def _dashboard_match(
        payload: dict[str, Any], selection_order: int,
        eligibility_state: str = "eligible", eligibility_reason: str | None = None,
        goal_detected_at_utc: str | None = None,
    ) -> dict[str, Any]:
        # Support both legacy internal records and the canonical AlohaScan payload.
        competition_value = payload.get("competition")
        competition = competition_value if isinstance(competition_value, dict) else {}
        home_value = payload.get("home_team") or payload.get("home") or {}
        away_value = payload.get("away_team") or payload.get("away") or {}
        home = home_value if isinstance(home_value, dict) else {"name": home_value}
        away = away_value if isinstance(away_value, dict) else {"name": away_value}
        cards = payload.get("cards") or {}
        if not cards:
            old_red = payload.get("red_cards") or {}
            old_yellow = payload.get("yellow_cards") or {}
            cards = {
                "home_red": old_red.get("home", 0), "away_red": old_red.get("away", 0),
                "home_yellow": old_yellow.get("home", 0), "away_yellow": old_yellow.get("away", 0),
            }
        status = payload.get("status") or "unknown"
        return {
            "source_match_id": payload["source_match_id"],
            "source": payload.get("source"),
            "home": {
                "name": home.get("name"),
                "logo": home.get("logo") or home.get("logo_url"),
                "country": home.get("country") or home.get("country_name") or competition.get("country"),
                "country_code": home.get("country_code") or home.get("iso2") or competition.get("country_code"),
            },
            "away": {
                "name": away.get("name"),
                "logo": away.get("logo") or away.get("logo_url"),
                "country": away.get("country") or away.get("country_name") or competition.get("country"),
                "country_code": away.get("country_code") or away.get("iso2") or competition.get("country_code"),
            },
            "lambda_home": payload.get("lambda_home"),
            "lambda_away": payload.get("lambda_away"),
            "lambda_total": payload.get("lambda_total"),
            "lambda_v2_total": payload.get("lambda_v2_total"),
            "competition": competition.get("name") or competition.get("country") or (
                competition_value if isinstance(competition_value, str) else "Competiție necunoscută"
            ),
            "competition_id": competition.get("id") if competition else payload.get("competition_id"),
            "competition_country": competition.get("country"),
            "competition_country_code": competition.get("country_code") or competition.get("iso2"),
            "kickoff_utc": payload.get("kickoff_utc"),
            "status": status,
            "status_label": str(status).replace("_", " ").upper(),
            "status_short": payload.get("status_short"),
            "elapsed_minute": payload.get("minute", payload.get("elapsed_minute")),
            "added_time": payload.get("added_time"),
            "score": payload.get("score"),
            "red_cards": {"home": cards.get("home_red", 0), "away": cards.get("away_red", 0)},
            "yellow_cards": {"home": cards.get("home_yellow", 0), "away": cards.get("away_yellow", 0)},
            "goals": payload.get("goals", payload.get("goal_events", [])),
            "pick": payload.get("pick"),
            "selection_order": selection_order,
            "eligibility_state": eligibility_state,
            "eligibility_reason": eligibility_reason,
            "goal_detected_at_utc": goal_detected_at_utc,
            "purchase_suspended": eligibility_state == "goal_pending",
            "updated_at_utc": payload.get("updated_at_utc"),
        }

    def dashboard(self) -> dict[str, Any]:
        with self.connection() as conn:
            bot = conn.execute("SELECT state, message FROM bot_state WHERE id=1").fetchone()
            capital = conn.execute(
                "SELECT currency, available, locked, net_profit FROM capital_state WHERE id=1"
            ).fetchone()
            position = conn.execute(
                """SELECT source_match_id, status, match_name, market, average_entry_price, filled_shares,
                          invested, entry_minute
                   FROM positions WHERE status IN ('open','partially_filled','closing')
                   ORDER BY updated_at_utc DESC LIMIT 1"""
            ).fetchone()
            operations = conn.execute(
                """SELECT match_name, description, type, status, amount, net_profit, timestamp_utc
                   FROM operations ORDER BY timestamp_utc DESC LIMIT 20"""
            ).fetchall()
            checks = {row["service"]: row for row in conn.execute(
                "SELECT service, status, checked_at_utc FROM service_checks"
            ).fetchall()}
            match_rows = conn.execute(
                """SELECT s.selection_order,s.payload_json,
                          COALESCE(e.state,'eligible') AS eligibility_state,
                          e.reason AS eligibility_reason,e.goal_detected_at_utc
                   FROM selected_matches s LEFT JOIN match_eligibility e
                     ON e.source_match_id=s.source_match_id"""
            ).fetchall()

        services = {}
        defaults = {
            "polymarket": "waiting",  # No market can be checked until Aloha supplies a selected fixture.
            "aloha_api": "waiting",   # Becomes connected only after the first authenticated batch is accepted.
            "telegram": "not_configured",
        }
        for name, default_status in defaults.items():
            row = checks.get(name)
            services[name] = {
                "status": row["status"] if row else default_status,
                "checked_at_utc": row["checked_at_utc"] if row else None,
            }
        services["sqlite"] = {"status": "connected", "checked_at_utc": None}
        selected = [
            self._dashboard_match(
                json.loads(row["payload_json"]), row["selection_order"],
                row["eligibility_state"], row["eligibility_reason"], row["goal_detected_at_utc"],
            )
            for row in match_rows
        ]
        finished_statuses = ("ft", "aet", "pen", "full_time", "finished", "cancelled", "canceled", "abandoned")
        finished_shorts = ("FT", "AET", "PEN", "CANC", "ABD", "AWD", "WO")
        active_source_id = str(position["source_match_id"]) if position else None
        active_position = dict(position) if position else None
        if active_position:
            active_match = next(
                (match for match in selected
                 if str(match.get("source_match_id")) == active_source_id),
                None,
            )
            if active_match:
                active_position.update({
                    "home_team": active_match.get("home"),
                    "away_team": active_match.get("away"),
                    "red_cards": active_match.get("red_cards"),
                    "score": active_match.get("score"),
                    "minute": active_match.get("minute"),
                    "status_short": active_match.get("status_short"),
                })
        visible = [
            match for match in selected
            if str(match.get("source_match_id")) != active_source_id
            and match.get("eligibility_state") != "disqualified"
            and str(match.get("status", "")).lower().replace("-", "_") not in finished_statuses
            and str(match.get("status_short", "")).upper() not in finished_shorts
            and within_selection_window(match)
        ]
        visible.sort(key=lambda match: (match.get("kickoff_utc") or "", match["selection_order"]))
        next_match = visible[0] if visible else None
        return {
            "bot": {"state": bot["state"], "can_start": False,
                    "can_stop": bot["state"] in ("running", "stopping"), "message": bot["message"]},
            "capital": {"currency": capital["currency"], "available": capital["available"],
                        "locked": capital["locked"], "net_profit": capital["net_profit"]},
            "active_position": active_position,
            "next_match": next_match,
            "selected_matches": visible,
            "operations": [
                {"match_name": row["match_name"], "description": row["description"], "type": row["type"],
                 "status": row["status"], "amount": row["amount"], "net_profit": row["net_profit"],
                 "timestamp_utc": row["timestamp_utc"]} for row in operations
            ],
            "connectivity": services,
        }

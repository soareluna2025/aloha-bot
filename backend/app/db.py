from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
import sqlite3
import uuid
from decimal import Decimal
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from . import bots, notifications, price_steps, telegram_texts
from .entry_choice import entry_rank
from .match_eligibility import FINISHED_SHORTS, FINISHED_STATUSES, advance_eligibility, match_minute, within_selection_window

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
CREATE TABLE IF NOT EXISTS live_engine_control (
    id INTEGER PRIMARY KEY CHECK (id=1),
    state TEXT NOT NULL DEFAULT 'stopped' CHECK (state IN ('stopped','running','stopping','error')),
    message TEXT NOT NULL DEFAULT 'LIVE engine is stopped.',
    updated_at_utc TEXT NOT NULL
);
INSERT OR IGNORE INTO live_engine_control (id,state,message,updated_at_utc)
VALUES (1,'stopped','LIVE engine is stopped.',strftime('%Y-%m-%dT%H:%M:%fZ','now'));
CREATE TABLE IF NOT EXISTS bot_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    max_buy_price_cents INTEGER NOT NULL DEFAULT 85
        CHECK (max_buy_price_cents BETWEEN 60 AND 95),
    max_buy_price_cents_x100 INTEGER NOT NULL DEFAULT 8500
        CHECK (max_buy_price_cents_x100 BETWEEN 6000 AND 9500),
    min_sell_price_cents_x100 INTEGER NOT NULL DEFAULT 9900
        CHECK (min_sell_price_cents_x100 BETWEEN 8000 AND 9999),
    stake_mode TEXT NOT NULL DEFAULT 'fixed'
        CHECK (stake_mode IN ('fixed','unlimited')),
    stake_amount_usdc INTEGER NOT NULL DEFAULT 100
        CHECK (stake_amount_usdc BETWEEN 1 AND 5000),
    exclude_minute INTEGER NOT NULL DEFAULT 70
        CHECK (exclude_minute BETWEEN 1 AND 90),
    min_minute INTEGER NOT NULL DEFAULT 15
        CHECK (min_minute BETWEEN 1 AND 60),
    updated_at_utc TEXT NOT NULL
);
INSERT OR IGNORE INTO bot_settings (id, max_buy_price_cents, updated_at_utc)
VALUES (1, 85, strftime('%Y-%m-%dT%H:%M:%fZ','now'));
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
CREATE TABLE IF NOT EXISTS live_order_metadata (
    order_id TEXT PRIMARY KEY REFERENCES orders(id),
    request_json TEXT NOT NULL DEFAULT '{}',
    response_json TEXT,
    trade_ids_json TEXT NOT NULL DEFAULT '[]',
    reconcile_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (reconcile_status IN ('pending','complete','no_fill','reconciliation_required')),
    last_error TEXT,
    submitted_at_utc TEXT,
    updated_at_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS live_position_metadata (
    position_id TEXT PRIMARY KEY REFERENCES positions(id),
    source_match_id TEXT NOT NULL UNIQUE,
    market_id TEXT NOT NULL,
    condition_id TEXT NOT NULL,
    asset_id TEXT NOT NULL,
    match_payload_json TEXT NOT NULL DEFAULT '{}',
    original_invested TEXT NOT NULL DEFAULT '0',
    sold_shares TEXT NOT NULL DEFAULT '0',
    sell_proceeds TEXT NOT NULL DEFAULT '0',
    sell_fees TEXT NOT NULL DEFAULT '0',
    redeem_status TEXT NOT NULL DEFAULT 'not_started'
        CHECK (redeem_status IN ('not_started','submitting','redeemed','lost','reconciliation_required')),
    redeem_tx_hash TEXT,
    updated_at_utc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_live_position_metadata_source
    ON live_position_metadata(source_match_id);
CREATE TABLE IF NOT EXISTS order_fills (
    id TEXT PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders(id), exchange_fill_id TEXT NOT NULL UNIQUE,
    side TEXT NOT NULL CHECK (side IN ('BUY','SELL')), shares TEXT NOT NULL, price TEXT NOT NULL,
    fee TEXT NOT NULL DEFAULT '0', filled_at_utc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_order_fills_order ON order_fills(order_id, filled_at_utc);
-- Trades that Polymarket cancelled (FAILED): out of the books, once, and never booked again.
CREATE TABLE IF NOT EXISTS failed_trades (
    trade_id TEXT PRIMARY KEY, order_id TEXT NOT NULL REFERENCES orders(id), failed_at_utc TEXT NOT NULL,
    side TEXT, shares TEXT, price TEXT, fee TEXT
);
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
CREATE TABLE IF NOT EXISTS telegram_outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    message TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','sending','sent','failed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at_utc TEXT NOT NULL,
    last_error TEXT,
    telegram_message_id TEXT,
    created_at_utc TEXT NOT NULL,
    sent_at_utc TEXT
);
CREATE INDEX IF NOT EXISTS idx_telegram_outbox_pending
    ON telegram_outbox(status, next_attempt_at_utc, id);
CREATE TABLE IF NOT EXISTS notification_settings (
    option_key TEXT PRIMARY KEY, enabled INTEGER NOT NULL CHECK (enabled IN (0,1)), updated_at_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS monitor_state (
    name TEXT PRIMARY KEY, state_json TEXT NOT NULL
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
CREATE TABLE IF NOT EXISTS dashboard_sessions (
    token_hash TEXT PRIMARY KEY,
    created_at_utc TEXT NOT NULL,
    expires_at_utc TEXT NOT NULL,
    revoked_at_utc TEXT
);
CREATE INDEX IF NOT EXISTS idx_dashboard_sessions_expiry
    ON dashboard_sessions(expires_at_utc);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, event_type TEXT NOT NULL, detail TEXT NOT NULL,
    created_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS paper_account (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    state TEXT NOT NULL DEFAULT 'unconfigured'
        CHECK (state IN ('unconfigured','stopped','running','stopping','loss_latched','reconciliation_required')),
    initial_balance TEXT,
    available_balance TEXT,
    locked_balance TEXT NOT NULL DEFAULT '0',
    withdrawn_balance TEXT NOT NULL DEFAULT '0',
    closed_trade_count INTEGER NOT NULL DEFAULT 0,
    closed_since_checkpoint INTEGER NOT NULL DEFAULT 0,
    loss_latch INTEGER NOT NULL DEFAULT 0 CHECK (loss_latch IN (0,1)),
    stop_reason TEXT,
    updated_at_utc TEXT NOT NULL
);
INSERT OR IGNORE INTO paper_account (id, updated_at_utc)
VALUES (1, strftime('%Y-%m-%dT%H:%M:%fZ','now'));
CREATE TABLE IF NOT EXISTS paper_positions (
    id TEXT PRIMARY KEY,
    source_match_id TEXT NOT NULL UNIQUE,
    match_name TEXT NOT NULL,
    match_payload_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL CHECK (status IN ('open','closed')),
    shares TEXT NOT NULL,
    invested_total TEXT NOT NULL,
    entry_gross TEXT NOT NULL,
    entry_fees TEXT NOT NULL,
    entry_average_price TEXT NOT NULL,
    exit_gross TEXT,
    exit_fees TEXT,
    payout TEXT,
    net_profit TEXT,
    outcome TEXT,
    created_at_utc TEXT NOT NULL,
    closed_at_utc TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_paper_one_open_position
    ON paper_positions(status) WHERE status = 'open';
CREATE INDEX IF NOT EXISTS idx_paper_positions_status
    ON paper_positions(status, created_at_utc);
CREATE TABLE IF NOT EXISTS paper_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    idempotency_key TEXT NOT NULL UNIQUE,
    event_type TEXT NOT NULL,
    delta_available TEXT NOT NULL,
    delta_locked TEXT NOT NULL,
    delta_withdrawn TEXT NOT NULL,
    available_after TEXT NOT NULL,
    locked_after TEXT NOT NULL,
    withdrawn_after TEXT NOT NULL,
    detail_json TEXT NOT NULL,
    created_at_utc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_paper_ledger_time ON paper_ledger(created_at_utc DESC);
CREATE TABLE IF NOT EXISTS paper_decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_match_id TEXT NOT NULL,
    eligible INTEGER NOT NULL CHECK (eligible IN (0,1)),
    reason TEXT NOT NULL,
    detail_json TEXT NOT NULL,
    created_at_utc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_paper_decisions_time
    ON paper_decisions(created_at_utc DESC);

"""


# Fill messages wait for the rest of the order: this long after the last fill, and never longer than the limit.
FILL_MESSAGE_FINISHED_SECONDS = 2
FILL_MESSAGE_WAIT_SECONDS = 15
FILL_MESSAGE_LIMIT_SECONDS = 60
# History lines on the dashboard; several bots fill it faster than one did.
OPERATIONS_SHOWN = 60


class Database:
    def __init__(self, path: Path = DEFAULT_DB_PATH) -> None:
        self.path = path

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # WAL lets dashboard readers proceed while the ingestion and trading workers write.
        with sqlite3.connect(self.path, timeout=10) as wal_conn:
            journal_mode = str(wal_conn.execute("PRAGMA journal_mode=WAL").fetchone()[0]).casefold()
            if journal_mode != "wal":
                raise RuntimeError(f"SQLite WAL mode could not be enabled (got {journal_mode!r}).")
        with self.connection() as conn:
            conn.executescript(SCHEMA)
            paper_columns = {row["name"] for row in conn.execute("PRAGMA table_info(paper_positions)").fetchall()}
            if "match_payload_json" not in paper_columns:
                conn.execute("ALTER TABLE paper_positions ADD COLUMN match_payload_json TEXT NOT NULL DEFAULT '{}'")
            settings_columns = {row["name"] for row in conn.execute("PRAGMA table_info(bot_settings)").fetchall()}
            if "max_buy_price_cents_x100" not in settings_columns:
                conn.execute("ALTER TABLE bot_settings ADD COLUMN max_buy_price_cents_x100 INTEGER NOT NULL DEFAULT 8500 CHECK (max_buy_price_cents_x100 BETWEEN 6000 AND 9500)")
                conn.execute("UPDATE bot_settings SET max_buy_price_cents_x100=max_buy_price_cents*100 WHERE id=1")
            if "min_sell_price_cents_x100" not in settings_columns:
                conn.execute("ALTER TABLE bot_settings ADD COLUMN min_sell_price_cents_x100 INTEGER NOT NULL DEFAULT 9900 CHECK (min_sell_price_cents_x100 BETWEEN 8000 AND 9999)")
            if "stake_mode" not in settings_columns:
                conn.execute("ALTER TABLE bot_settings ADD COLUMN stake_mode TEXT NOT NULL DEFAULT 'fixed' CHECK (stake_mode IN ('fixed','unlimited'))")
            if "stake_amount_usdc" not in settings_columns:
                conn.execute("ALTER TABLE bot_settings ADD COLUMN stake_amount_usdc INTEGER NOT NULL DEFAULT 100 CHECK (stake_amount_usdc BETWEEN 1 AND 5000)")
            if "exclude_minute" not in settings_columns:
                conn.execute("ALTER TABLE bot_settings ADD COLUMN exclude_minute INTEGER NOT NULL DEFAULT 70 CHECK (exclude_minute BETWEEN 1 AND 90)")
            if "min_minute" not in settings_columns:
                conn.execute("ALTER TABLE bot_settings ADD COLUMN min_minute INTEGER NOT NULL DEFAULT 15 CHECK (min_minute BETWEEN 1 AND 60)")
                # Always under the last minute, also when that one is already set very low.
                conn.execute("UPDATE bot_settings SET min_minute=MIN(15,MAX(1,exclude_minute-1)) WHERE id=1")
            if "buy_steps_x100" not in settings_columns:
                # The price by lambda. The old single price stays in its column only for the older version.
                conn.execute("ALTER TABLE bot_settings ADD COLUMN buy_steps_x100 TEXT NOT NULL DEFAULT '"
                             + json.dumps(price_steps.DEFAULT_X100) + "'")
            position_columns = {row["name"] for row in conn.execute("PRAGMA table_info(live_position_metadata)").fetchall()}
            if "adjusted_shares" not in position_columns:
                # Shares that left the wallet without a trade the bot could read.
                conn.execute("ALTER TABLE live_position_metadata ADD COLUMN adjusted_shares TEXT NOT NULL DEFAULT '0'")
            fill_columns = {row["name"] for row in conn.execute("PRAGMA table_info(order_fills)").fetchall()}
            if "status" not in fill_columns:
                # Where the trade is on its way to the chain; empty for those of the version before.
                conn.execute("ALTER TABLE order_fills ADD COLUMN status TEXT")
            if "confirmed_at_utc" not in fill_columns:  # when the bot saw it confirmed, if it was booked before that
                conn.execute("ALTER TABLE order_fills ADD COLUMN confirmed_at_utc TEXT")
            bots.prepare(conn)
            conn.execute("PRAGMA user_version = 11")
            checked_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            conn.execute(
                """INSERT INTO service_checks(service,status,checked_at_utc,detail)
                   VALUES('sqlite','connected',?,'SQLite initialized and responsive.')
                   ON CONFLICT(service) DO UPDATE SET
                   status=excluded.status, checked_at_utc=excluded.checked_at_utc,
                   detail=excluded.detail""",
                (checked_at,),
            )

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=10, isolation_level="DEFERRED")
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 10000")
        conn.execute("PRAGMA synchronous = NORMAL")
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
            journal_mode = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).casefold()
            checked_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            conn.execute(
                """INSERT INTO service_checks(service,status,checked_at_utc,detail)
                   VALUES('sqlite','connected',?,'SQLite health check succeeded.')
                   ON CONFLICT(service) DO UPDATE SET
                   status=excluded.status, checked_at_utc=excluded.checked_at_utc,
                   detail=excluded.detail""",
                (checked_at,),
            )
        return {"status": "connected", "schema_version": version, "journal_mode": journal_mode}

    def ingest_aloha_matches(self, matches: list[dict[str, Any]], received_at: str) -> dict[str, int]:
        inserted = updated = duplicates = stale = heartbeats = 0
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
                    previous_lambda = previous_payload.get("lambda_total")
                    if previous_lambda is not None:
                        match["lambda_total"] = previous_lambda
                    payload = json.dumps(match, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
                    # Updates retain the original local order; AlohaScan does not send selection_order.
                    conn.execute(
                        """UPDATE selected_matches SET payload_json=?, source_updated_at_utc=?,
                           received_at_utc=? WHERE source_match_id=?""",
                        (payload, source_updated, received_at, match_id),
                    )
                    updated += 1
                    # Only the time stamp moved: AlohaScan confirming that nothing changed.
                    if {**previous_payload, "updated_at_utc": None} == {**match, "updated_at_utc": None}:
                        heartbeats += 1
                        eligibility_matches.append(match)
                        continue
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
                    max_match_minute=int(conn.execute(
                        "SELECT exclude_minute FROM bot_settings WHERE id=1").fetchone()[0]),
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
            if not heartbeats or heartbeats != len(matches):
                conn.execute(
                    "INSERT INTO audit_log(event_type, detail, created_at_utc) VALUES (?,?,?)",
                    ("aloha_matches_received", json.dumps({"inserted": inserted, "updated": updated,
                     "duplicates": duplicates, "stale": stale}, separators=(",", ":")), received_at),
                )
            conn.execute(
                """INSERT INTO service_checks(service,status,checked_at_utc,detail)
                   VALUES('aloha_api','connected',?,?)
                   ON CONFLICT(service) DO UPDATE SET
                   status=excluded.status, checked_at_utc=excluded.checked_at_utc,
                   detail=excluded.detail""",
                (received_at, f"Authenticated AlohaScan batch accepted; matches={len(matches)}."),
            )
        return {"inserted": inserted, "updated": updated, "duplicates": duplicates, "stale": stale}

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

    def record_match_choices(self, details: list[dict[str, Any]], now_utc: str) -> None:
        """One audit row per live match compared for a BUY, with the reason it was or was not chosen."""
        with self.connection() as conn:
            conn.executemany(
                "INSERT INTO audit_log(event_type,detail,created_at_utc) VALUES (?,?,?)",
                [("live_match_choice", json.dumps(item, separators=(",", ":"), ensure_ascii=False), now_utc)
                 for item in details],
            )

    def record_order_cancel(self, detail: dict[str, Any], now_utc: str) -> None:
        with self.connection() as conn:
            conn.execute(
                "INSERT INTO audit_log(event_type,detail,created_at_utc) VALUES (?,?,?)",
                ("live_order_cancelled", json.dumps(detail, separators=(",", ":"), ensure_ascii=False), now_utc),
            )

    def record_missed_match(self, detail: dict[str, Any], now_utc: str) -> None:
        """One audit row per match that ended without a BUY: see missed_matches.py."""
        with self.connection() as conn:
            conn.execute(
                "INSERT INTO audit_log(event_type,detail,created_at_utc) VALUES (?,?,?)",
                ("match_missed", json.dumps(detail, separators=(",", ":"), ensure_ascii=False), now_utc),
            )

    def match_was_bought(self, source_match_id: str) -> bool:
        with self.connection() as conn:
            return conn.execute(
                "SELECT 1 FROM positions WHERE source_match_id=? AND CAST(COALESCE(filled_shares,'0') AS REAL)>0 LIMIT 1",
                (source_match_id,)).fetchone() is not None

    def live_engine_running(self) -> bool:
        with self.connection() as conn:
            row = conn.execute("SELECT state FROM live_engine_control WHERE id=1").fetchone()
            return row is not None and row["state"] == "running"

    def eligible_selected_matches(self) -> list[dict[str, Any]]:
        """Return only fixtures with an explicit eligible record; missing state is never tradable."""
        with self.connection() as conn:
            rows = conn.execute(
                """SELECT s.payload_json,e.reason,e.goal_detected_at_utc
                   FROM selected_matches s JOIN match_eligibility e
                     ON e.source_match_id=s.source_match_id
                   LEFT JOIN live_position_metadata pm
                     ON pm.source_match_id=s.source_match_id
                   WHERE e.state='eligible' AND pm.source_match_id IS NULL
                   ORDER BY s.selection_order ASC,s.received_at_utc ASC"""
            ).fetchall()
        result = []
        for row in rows:
            try:
                payload = json.loads(row["payload_json"])
            except (TypeError, ValueError):
                continue
            if isinstance(payload, dict):
                payload["eligibility_state"] = "eligible"
                payload["eligibility_reason"] = row["reason"]
                payload["goal_detected_at_utc"] = row["goal_detected_at_utc"]
                payload["purchase_suspended"] = False
                result.append(payload)
        return result

    def active_position_match_ids(self) -> set[str]:
        with self.connection() as conn:
            rows = conn.execute(
                """SELECT DISTINCT source_match_id FROM positions
                   WHERE source_match_id IS NOT NULL
                     AND status IN ('pending_entry','open','partially_filled','closing')"""
            ).fetchall()
        return {str(row["source_match_id"]) for row in rows}

    @staticmethod
    def _live_operation_profit(conn: sqlite3.Connection, operation: sqlite3.Row) -> str | None:
        """Realized result of a LIVE sale, redemption or loss; None for every other row."""
        external_id = str(operation["external_id"] or "")
        kind, _, key = external_id.partition(":")
        if kind == "live-fill" and operation["type"] == "SELL":
            sale = conn.execute(
                """SELECT o.position_id, f.shares, f.price, f.fee FROM order_fills f
                   JOIN orders o ON o.id=f.order_id
                   WHERE f.exchange_fill_id=? AND f.side='SELL'""",
                (key,),
            ).fetchone()
            position_id = sale["position_id"] if sale else None
        elif kind in {"live-redeem", "live-lost"}:
            sale, position_id = None, key
        else:
            return None
        if not position_id:
            return None
        fills = conn.execute(
            """SELECT f.side, f.shares, f.price, f.fee FROM order_fills f
               JOIN orders o ON o.id=f.order_id WHERE o.position_id=?""",
            (position_id,),
        ).fetchall()
        bought = sum((Decimal(row["shares"]) for row in fills if row["side"] == "BUY"), Decimal(0))
        if bought <= 0:
            return None
        cost = sum((Decimal(row["shares"]) * Decimal(row["price"]) + Decimal(row["fee"])
                    for row in fills if row["side"] == "BUY"), Decimal(0))
        average = cost / bought
        if kind == "live-fill":
            if sale is None:
                return None
            shares = Decimal(sale["shares"])
            result = shares * Decimal(sale["price"]) - Decimal(sale["fee"]) - shares * average
        else:
            sold = sum((Decimal(row["shares"]) for row in fills if row["side"] == "SELL"), Decimal(0))
            payout = Decimal(str(operation["amount"] or 0))
            result = payout - (cost - sold * average)
        return str(result.quantize(Decimal("0.01")))

    @staticmethod
    def _operation_position(conn: sqlite3.Connection, external_id: Any) -> str | None:
        """The bet of one history line; None for a line without one."""
        kind, _, key = str(external_id or "").partition(":")
        if kind == "live-fill":
            row = conn.execute("""SELECT o.position_id FROM order_fills f JOIN orders o ON o.id=f.order_id
                                  WHERE f.exchange_fill_id=?""", (key,)).fetchone()
            key = str(row["position_id"] or "") if row else ""
        return key if key and kind.startswith("live-") else None

    @staticmethod
    def _bet_teams(conn: sqlite3.Connection, position_id: str) -> dict[str, Any] | None:
        """The two teams of a bet, as AlohaScan sent them when it was bought; the match itself may be long gone."""
        row = conn.execute("SELECT match_payload_json FROM live_position_metadata WHERE position_id=?",
                           (position_id,)).fetchone()
        try:
            payload = json.loads(row["match_payload_json"]) if row else None
        except (TypeError, ValueError):
            payload = None
        if not isinstance(payload, dict):
            return None
        teams = {}
        for side in ("home", "away"):
            team = payload.get(side + "_team") or payload.get(side)
            team = team if isinstance(team, dict) else {"name": team}
            if not team.get("name"):
                return None
            teams[side] = {"name": str(team["name"]), "logo": team.get("logo") or team.get("logo_url")}
        return teams

    @staticmethod
    def _bot_name(conn: sqlite3.Connection, position_id: str) -> str | None:
        row = conn.execute("SELECT b.name FROM positions p JOIN bots b ON b.id=p.bot_id WHERE p.id=?",
                           (position_id,)).fetchone()
        return str(row["name"]) if row else None

    def _queue_fill_message(
        self, conn: sqlite3.Connection, position_id: str, side: str, *, name: str, at_utc: str,
        bought: Decimal, buy_gross: Decimal, invested: Decimal, sold: Decimal, received: Decimal,
        sell_gross: Decimal, remaining: Decimal, finished: bool,
    ) -> None:
        """One message per position and side, with totals. Fills that arrive close together only
        update the message that is still waiting; it leaves soon after the last one."""
        prefix = f"live-{side.lower()}:v1:{position_id}:"
        bot = self._bot_name(conn, position_id)
        rows = conn.execute(
            "SELECT id,status,created_at_utc FROM telegram_outbox WHERE event_id LIKE ? ORDER BY id",
            (prefix + "%",),
        ).fetchall()
        waiting = rows[-1] if rows and rows[-1]["status"] == "pending" else None
        follow_up = len(rows) > (1 if waiting else 0)
        if side == "BUY":
            match = conn.execute(
                """SELECT s.payload_json FROM selected_matches s
                   JOIN positions p ON p.source_match_id=s.source_match_id WHERE p.id=?""", (position_id,),
            ).fetchone()
            message = telegram_texts.buy_message(
                name=name, invested=invested, price=buy_gross / bought, shares=bought, at_utc=at_utc, bot=bot,
                match=json.loads(match["payload_json"]) if match else None, follow_up=follow_up,
            )
        else:
            outside = conn.execute(
                """SELECT 1 FROM orders WHERE position_id=? AND side='SELL'
                   AND idempotency_key LIKE 'live-external-sell:%' LIMIT 1""", (position_id,),
            ).fetchone() is not None
            message = telegram_texts.sell_message(
                name=name, received=received, price=sell_gross / sold, shares=sold, at_utc=at_utc, bot=bot,
                cost=invested * sold / bought if bought else None,
                entry_price=buy_gross / bought if bought else None,
                remaining=remaining, outside=outside, follow_up=follow_up,
                expected_balance=self._expected_balance(conn),
            )
        now = datetime.fromisoformat(at_utc.replace("Z", "+00:00"))
        due = now + timedelta(seconds=FILL_MESSAGE_FINISHED_SECONDS if finished else FILL_MESSAGE_WAIT_SECONDS)
        if waiting:
            first = datetime.fromisoformat(str(waiting["created_at_utc"]).replace("Z", "+00:00"))
            due = min(due, max(now, first + timedelta(seconds=FILL_MESSAGE_LIMIT_SECONDS)))
        due_text = due.isoformat().replace("+00:00", "Z")
        if waiting:
            conn.execute(
                "UPDATE telegram_outbox SET message=?,next_attempt_at_utc=? WHERE id=?",
                (message, due_text, waiting["id"]),
            )
        else:
            conn.execute(
                """INSERT OR IGNORE INTO telegram_outbox
                   (event_id,message,status,attempts,next_attempt_at_utc,created_at_utc)
                   VALUES (?,?,'pending',0,?,?)""",
                (f"{prefix}{len(rows) + 1}", message, due_text, at_utc),
            )

    def _recount_position(self, conn: sqlite3.Connection, position_id: str, at_utc: str) -> dict[str, Any]:
        """Shares, cost and state of a bet, from the trades in the books."""
        position_fill_rows = conn.execute(
            """SELECT f.side,f.shares,f.price,f.fee
               FROM order_fills f JOIN orders o ON o.id=f.order_id
               WHERE o.position_id=? ORDER BY f.filled_at_utc,f.exchange_fill_id""",
            (position_id,),
        ).fetchall()
        buy_rows = [row for row in position_fill_rows if row["side"] == "BUY"]
        sell_rows = [row for row in position_fill_rows if row["side"] == "SELL"]
        bought = sum((Decimal(row["shares"]) for row in buy_rows), Decimal("0"))
        sold = sum((Decimal(row["shares"]) for row in sell_rows), Decimal("0"))
        buy_gross = sum((Decimal(row["shares"]) * Decimal(row["price"]) for row in buy_rows), Decimal("0"))
        sell_gross = sum((Decimal(row["shares"]) * Decimal(row["price"]) for row in sell_rows), Decimal("0"))
        buy_fees = sum((Decimal(row["fee"]) for row in buy_rows), Decimal("0"))
        sell_fees = sum((Decimal(row["fee"]) for row in sell_rows), Decimal("0"))
        adjusted = self._adjusted_shares(conn, position_id)
        remaining = max(Decimal("0"), bought - sold - adjusted)
        avg_entry = buy_gross / bought if bought else Decimal("0")
        invested = buy_gross + buy_fees
        pos_status = "closed" if bought > 0 and remaining <= Decimal("0.0000001") else (
            "open" if bought > 0 else "pending_entry"
        )
        conn.execute(
            """UPDATE positions SET status=?,average_entry_price=?,filled_shares=?,
               invested=?,updated_at_utc=?,closed_at_utc=CASE WHEN ?='closed' THEN ? END,
               bought_at_utc=CASE WHEN ? THEN COALESCE(bought_at_utc,?) END
               WHERE id=?""",
            (pos_status, str(avg_entry), str(remaining), str(invested),
             at_utc, pos_status, at_utc, bought > 0, at_utc, position_id),
        )
        conn.execute(
            """UPDATE live_position_metadata SET original_invested=?,sold_shares=?,
               sell_proceeds=?,sell_fees=?,updated_at_utc=? WHERE position_id=?""",
            (str(invested), str(sold), str(sell_gross), str(sell_fees),
             at_utc, position_id),
        )
        return {"bought": bought, "sold": sold, "buy_gross": buy_gross, "sell_gross": sell_gross, "sell_fees": sell_fees,
                "invested": invested, "remaining": remaining, "status": pos_status}

    def record_live_order_fills(
        self, order_id: str, fills: list[dict[str, Any]], recorded_at_utc: str,
        *, terminal_status: str | None = None,
    ) -> dict[str, Any]:
        """Idempotently persist exchange fills and update order/position aggregates."""
        from decimal import Decimal, InvalidOperation

        if not isinstance(fills, list) or not recorded_at_utc:
            raise ValueError("LIVE fills and recording timestamp are required")
        if terminal_status not in {None, "filled", "partially_filled", "no_fill", "cancelled"}:
            raise ValueError("invalid terminal LIVE order status")
        normalized = []
        for item in fills:
            if not isinstance(item, dict):
                raise ValueError("LIVE fill must be an object")
            fill_id = str(item.get("trade_id") or item.get("id") or "")
            side = str(item.get("side") or "").upper()
            try:
                shares, price, fee = (Decimal(str(item.get(k))) for k in ("shares", "price", "fee"))
            except (InvalidOperation, TypeError, ValueError):
                raise ValueError("LIVE fill amounts are invalid")
            if (not fill_id or side not in {"BUY", "SELL"} or
                not shares.is_finite() or shares <= 0 or
                not price.is_finite() or price <= 0 or price > 1 or (price == 1 and side == "BUY") or
                not fee.is_finite() or fee < 0):
                raise ValueError("LIVE fill fields are outside allowed bounds")
            normalized.append((fill_id, side, shares, price, fee,
                               str(item.get("filled_at_utc") or recorded_at_utc), item.get("status")))
        inserted = 0
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            order = conn.execute(
                "SELECT id,position_id,side,status FROM orders WHERE id=?", (order_id,)
            ).fetchone()
            if order is None or not order["position_id"]:
                raise ValueError("LIVE order or its position does not exist")
            order_side = str(order["side"])
            position_name_row = conn.execute(
                "SELECT match_name FROM positions WHERE id=?", (order["position_id"],)
            ).fetchone()
            position_name = str(position_name_row["match_name"]) if position_name_row else "Meci"
            if any(item[1] != order_side for item in normalized):
                raise ValueError("fill side does not match persisted order side")
            for fill_id, side, shares, price, fee, filled_at, trade_status in normalized:
                if conn.execute("SELECT 1 FROM failed_trades WHERE trade_id=?", (fill_id,)).fetchone():
                    raise ValueError("a trade that Polymarket cancelled cannot be booked")
                cursor = conn.execute(
                    """INSERT OR IGNORE INTO order_fills
                       (id,order_id,exchange_fill_id,side,shares,price,fee,filled_at_utc,status)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    (str(uuid.uuid4()), order_id, fill_id, side, str(shares),
                     str(price), str(fee), filled_at, trade_status),
                )
                self._note_trade_status(conn, fill_id, trade_status, recorded_at_utc)
                if cursor.rowcount:
                    inserted += 1
                    gross = shares * price
                    if side == "BUY":
                        conn.execute(
                            """INSERT OR IGNORE INTO capital_ledger
                               (event_type,amount,currency,order_id,external_ref,created_at_utc)
                               VALUES ('buy_fill',?,'USDC',?,?,?)""",
                            (str(-gross), order_id, "live-fill-buy:" + fill_id, filled_at),
                        )
                    else:
                        conn.execute(
                            """INSERT OR IGNORE INTO capital_ledger
                               (event_type,amount,currency,order_id,external_ref,created_at_utc)
                               VALUES ('sell_proceeds',?,'USDC',?,?,?)""",
                            (str(gross), order_id, "live-fill-sell:" + fill_id, filled_at),
                        )
                    conn.execute(
                        """INSERT OR IGNORE INTO operations
                           (match_name,description,type,status,amount,timestamp_utc,external_id)
                           VALUES (?,?,?,'confirmed',?,?,?)""",
                        (position_name, f"{side} {shares} @ {price}", side, str(gross), filled_at,
                         "live-fill:" + fill_id),
                    )
                    if fee > 0:
                        conn.execute(
                            """INSERT OR IGNORE INTO capital_ledger
                               (event_type,amount,currency,order_id,external_ref,created_at_utc)
                               VALUES ('fee',?,'USDC',?,?,?)""",
                            (str(-fee), order_id, "live-fill-fee:" + fill_id, filled_at),
                        )
            order_fill_rows = conn.execute(
                """SELECT exchange_fill_id,side,shares,price,fee
                   FROM order_fills WHERE order_id=? ORDER BY filled_at_utc,exchange_fill_id""",
                (order_id,),
            ).fetchall()
            order_shares = sum((Decimal(row["shares"]) for row in order_fill_rows), Decimal("0"))
            order_gross = sum((Decimal(row["shares"]) * Decimal(row["price"]) for row in order_fill_rows), Decimal("0"))
            order_fees = sum((Decimal(row["fee"]) for row in order_fill_rows), Decimal("0"))
            if order_fill_rows:
                avg = order_gross / order_shares if order_shares else Decimal("0")
                status = terminal_status or ("partially_filled" if order["status"] in
                    {"pending_submit", "submitted", "submission_unknown"} else str(order["status"]))
                conn.execute(
                    """UPDATE orders SET status=?,filled_shares=?,average_price=?,fees=?,
                       updated_at_utc=? WHERE id=?""",
                    (status, str(order_shares), str(avg), str(order_fees), recorded_at_utc, order_id),
                )
                reconcile_status = (
                    "complete" if terminal_status in {"filled", "no_fill", "cancelled"}
                    else "pending"
                )
                conn.execute(
                    """UPDATE live_order_metadata SET reconcile_status=?,
                       trade_ids_json=?,last_error=NULL,updated_at_utc=? WHERE order_id=?""",
                    (reconcile_status,
                     json.dumps([row["exchange_fill_id"] for row in order_fill_rows], separators=(",", ":")),
                     recorded_at_utc, order_id),
                )
            position_id = str(order["position_id"])
            count = self._recount_position(conn, position_id, recorded_at_utc)
            if inserted:
                self._queue_fill_message(
                    conn, position_id, order_side, name=position_name, at_utc=recorded_at_utc,
                    bought=count["bought"], buy_gross=count["buy_gross"], invested=count["invested"], sold=count["sold"],
                    received=count["sell_gross"] - count["sell_fees"], sell_gross=count["sell_gross"],
                    remaining=count["remaining"],
                    finished=(terminal_status is not None if order_side == "BUY" else count["status"] == "closed"),
                )

        def exact_amount(value: Decimal) -> str:
            return format(value.normalize(), "f") if value else "0"

        return {"inserted_fills": inserted, "order_side": order_side,
                "position_id": position_id, "buy_shares": exact_amount(count["bought"]),
                "sold_shares": exact_amount(count["sold"]), "remaining_shares": exact_amount(count["remaining"]),
                "position_status": count["status"]}

    @staticmethod
    def _note_trade_status(conn: sqlite3.Connection, trade_id: str, status: str | None, at_utc: str) -> None:
        if status:  # CONFIRMED is the end: an older answer does not change it
            conn.execute("""UPDATE order_fills SET status=?,confirmed_at_utc=? WHERE exchange_fill_id=? AND status IS NOT ?
                            AND status IS NOT 'CONFIRMED'""",
                         (status, at_utc if status == "CONFIRMED" else None, trade_id, status))

    def note_trade_status(self, trade_id: str, status: str, at_utc: str) -> None:
        with self.connection() as conn:
            self._note_trade_status(conn, trade_id, status, at_utc)

    def latest_fills(self, limit: int = 200) -> list[dict[str, Any]]:
        with self.connection() as conn:
            return [dict(row) for row in conn.execute(
                """SELECT f.exchange_fill_id AS trade_id,f.order_id,f.status,f.filled_at_utc FROM order_fills f
                   JOIN live_order_metadata m ON m.order_id=f.order_id ORDER BY f.rowid DESC LIMIT ?""", (limit,))]

    def failed_trades(self) -> dict[str, str]:
        """Trade -> when the bot saw that it was cancelled."""
        with self.connection() as conn:
            return {str(row[0]): str(row[1]) for row in conn.execute("SELECT trade_id,failed_at_utc FROM failed_trades").fetchall()}

    def drop_failed_trade(self, order_id: str, trade_id: str, at_utc: str) -> bool:
        """Polymarket cancelled this trade: nothing moved. Its money and its shares go back, once.

        The entries of the ledger stay and get their opposite, so a reading taken meanwhile is recognised.
        True when the trade was in the books.
        """
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            fill = conn.execute("SELECT * FROM order_fills WHERE exchange_fill_id=?", (trade_id,)).fetchone()
            if fill is not None:
                order_id = str(fill["order_id"])
            details = tuple(fill[key] if fill else None for key in ("side", "shares", "price", "fee"))
            new = conn.execute("INSERT OR IGNORE INTO failed_trades VALUES (?,?,?,?,?,?,?)",
                               (trade_id, order_id, at_utc, *details)).rowcount
            if not new or fill is None:
                return False
            side, shares, price, fee = str(fill["side"]), *(Decimal(fill[key]) for key in ("shares", "price", "fee"))
            gross = shares * price

            def book(kind: str, amount: Decimal, reference: str) -> None:
                conn.execute(
                    """INSERT INTO capital_ledger(event_type,amount,currency,order_id,external_ref,created_at_utc)
                       VALUES (?,?,'USDC',?,?,?)""", (kind, str(amount), order_id, f"live-failed-{reference}:{trade_id}", at_utc))
            book(*(("buy_fill", gross, "buy") if side == "BUY" else ("sell_proceeds", -gross, "sell")))
            if fee:
                book("fee", fee, "fee")
            conn.execute("DELETE FROM order_fills WHERE exchange_fill_id=?", (trade_id,))
            conn.execute("DELETE FROM operations WHERE external_id=?", ("live-fill:" + trade_id,))

            left = conn.execute("SELECT exchange_fill_id,shares,price,fee FROM order_fills WHERE order_id=?",
                                (order_id,)).fetchall()
            filled = sum((Decimal(row["shares"]) for row in left), Decimal("0"))
            average = sum((Decimal(row["shares"]) * Decimal(row["price"]) for row in left), Decimal("0")) / (filled or 1)
            order = conn.execute("""SELECT o.position_id,o.status,m.reconcile_status FROM orders o
                                    JOIN live_order_metadata m ON m.order_id=o.id WHERE o.id=?""", (order_id,)).fetchone()
            finished = order["reconcile_status"] in ("complete", "no_fill")
            conn.execute(
                "UPDATE orders SET status=?,filled_shares=?,average_price=?,fees=?,updated_at_utc=? WHERE id=?",
                (("cancelled" if left else "no_fill") if finished else order["status"], str(filled), str(average),
                 str(sum((Decimal(row["fee"]) for row in left), Decimal("0"))), at_utc, order_id))
            conn.execute("UPDATE live_order_metadata SET trade_ids_json=?,updated_at_utc=? WHERE order_id=?",
                         (json.dumps([row["exchange_fill_id"] for row in left], separators=(",", ":")), at_utc, order_id))

            position_id = str(order["position_id"])
            before = conn.execute(
                """SELECT p.status,p.filled_shares,p.closed_at_utc,p.match_name,pm.redeem_status,pm.adjusted_shares
                   FROM positions p JOIN live_position_metadata pm ON pm.position_id=p.id WHERE p.id=?""",
                (position_id,)).fetchone()
            if before["status"] == "closed":  # it may open again beside a newer bet of the same bot
                conn.execute("UPDATE positions SET returned_at_utc=? WHERE id=?", (at_utc, position_id))
            if side == "BUY":  # shares that never came may have been written off as missing from the wallet
                conn.execute("UPDATE live_position_metadata SET adjusted_shares=? WHERE position_id=?", (
                    format(max(Decimal("0"), Decimal(before["adjusted_shares"]) - shares), "f"), position_id))
            count = self._recount_position(conn, position_id, at_utc)
            paid_out = before["redeem_status"] in ("redeemed", "lost")
            if paid_out:
                self._correct_payout(conn, position_id, order_id, trade_id, count["remaining"],
                                     Decimal(before["filled_shares"] or "0"), at_utc)
            waiting = conn.execute(f"""SELECT 1 FROM orders o JOIN live_order_metadata m ON m.order_id=o.id
                                       WHERE o.position_id=? AND o.side='BUY' AND {bots.PENDING}""", (position_id,)).fetchone()
            if paid_out or (not count["bought"] and not waiting):
                conn.execute("UPDATE positions SET status='closed',closed_at_utc=? WHERE id=?",
                             (before["closed_at_utc"] or at_utc, position_id))
            conn.execute("INSERT INTO audit_log(event_type,detail,created_at_utc) VALUES (?,?,?)", (
                "live_trade_failed", json.dumps(
                    {"position_id": position_id, "trade_id": trade_id, "side": side, "shares": str(shares),
                     "price": str(price), "fee": str(fee)}, separators=(",", ":")), at_utc))
            conn.execute(
                """INSERT OR IGNORE INTO telegram_outbox
                   (event_id,message,status,attempts,next_attempt_at_utc,created_at_utc) VALUES (?,?,'pending',0,?,?)""",
                ("live-sync:v1:failed-trade:" + trade_id, telegram_texts.trade_failed(
                    side, str(before["match_name"]), shares, price, gross + fee if side == "BUY" else gross - fee,
                    bought=count["bought"] > 0, over=paid_out, bot=self._bot_name(conn, position_id)), at_utc, at_utc))
        return True

    @staticmethod
    def _correct_payout(
        conn: sqlite3.Connection, position_id: str, order_id: str, trade_id: str, shares: Decimal, before: Decimal, at_utc: str,
    ) -> None:
        """The bet was paid out while the books still had the failed trade: the payout was for ``shares``, not ``before``."""
        settled = conn.execute("SELECT amount FROM capital_ledger WHERE external_ref=?",
                               ("live-redeem:" + position_id,)).fetchone()
        if settled is None or before <= 0 or shares == before:
            return
        more = Decimal(settled["amount"]) / before * (shares - before)
        conn.execute(
            """INSERT INTO capital_ledger(event_type,amount,currency,order_id,external_ref,created_at_utc)
               VALUES ('settlement',?,'USDC',?,?,?)""", (str(more), order_id, "live-failed-payout:" + trade_id, at_utc))
        line = conn.execute("SELECT id,amount FROM operations WHERE external_id=?", ("live-redeem:" + position_id,)).fetchone()
        if line is not None:
            conn.execute("UPDATE operations SET amount=? WHERE id=?", (str(Decimal(line["amount"]) + more), line["id"]))

    def prepare_live_external_sell_intent(
        self, *, position_id: str, asset_id: str, fill: dict[str, Any],
        now_utc: str,
    ) -> dict[str, Any]:
        """Persist a wallet-observed SELL fill made outside the LIVE engine exactly once."""
        from decimal import Decimal, InvalidOperation

        trade_id = str(fill.get("trade_id") or "")
        if not position_id or not asset_id or not trade_id or not now_utc:
            raise ValueError("external LIVE sell fill identity is incomplete")
        if str(fill.get("side") or "").upper() != "SELL":
            raise ValueError("external LIVE fill must be a SELL")
        try:
            shares = Decimal(str(fill.get("shares")))
            price = Decimal(str(fill.get("price")))
            fee = Decimal(str(fill.get("fee")))
        except (InvalidOperation, TypeError, ValueError):
            raise ValueError("external LIVE sell fill amounts are invalid")
        if (not shares.is_finite() or shares <= 0 or not price.is_finite()
                or price <= 0 or price > 1 or not fee.is_finite() or fee < 0):
            raise ValueError("external LIVE sell fill amounts are outside allowed bounds")
        idempotency_key = f"live-external-sell:v1:{position_id}:{trade_id}"
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing_fill = conn.execute(
                "SELECT 1 FROM order_fills WHERE exchange_fill_id=? LIMIT 1", (trade_id,)
            ).fetchone()
            if existing_fill:
                return {"created": False, "reason": "fill_already_recorded"}
            existing_order = conn.execute(
                "SELECT id,status FROM orders WHERE idempotency_key=?", (idempotency_key,)
            ).fetchone()
            if existing_order:
                return {"created": False, "order_id": str(existing_order["id"]),
                        "status": str(existing_order["status"])}
            position = conn.execute(
                """SELECT p.status,pm.asset_id FROM positions p
                   JOIN live_position_metadata pm ON pm.position_id=p.id
                   WHERE p.id=?""", (position_id,)
            ).fetchone()
            if not position or str(position["status"]) not in {"open", "partially_filled"}:
                raise RuntimeError("external SELL does not match an open LIVE position")
            if str(position["asset_id"]) != asset_id:
                raise ValueError("external SELL asset does not match the LIVE position")
            order_id = str(uuid.uuid4())
            conn.execute(
                """INSERT INTO orders
                   (id,idempotency_key,position_id,match_id,market,side,status,
                    requested_shares,created_at_utc,updated_at_utc)
                   VALUES (?,?,?,?,?,'SELL','pending_submit',?,?,?)""",
                (order_id, idempotency_key, position_id, None,
                 "External account SELL", str(shares), now_utc, now_utc),
            )
            conn.execute(
                """INSERT INTO live_order_metadata
                   (order_id,request_json,reconcile_status,updated_at_utc)
                   VALUES (?,?, 'pending', ?)""",
                (order_id, json.dumps({
                    "side": "SELL", "shares": str(shares), "asset_id": asset_id,
                    "source": "wallet_observed_external_sale", "trade_id": trade_id,
                }, separators=(",", ":"), sort_keys=True), now_utc),
            )
            conn.execute(
                "INSERT INTO audit_log(event_type,detail,created_at_utc) VALUES (?,?,?)",
                ("live_external_sell_fill_observed",
                 json.dumps({"position_id": position_id, "trade_id": trade_id,
                             "shares": str(shares), "price": str(price)},
                            separators=(",", ":")), now_utc),
            )
        return {"created": True, "order_id": order_id, "position_id": position_id,
                "status": "pending_submit"}

    @staticmethod
    def _adjusted_shares(conn: sqlite3.Connection, position_id: str) -> Decimal:
        row = conn.execute(
            "SELECT adjusted_shares FROM live_position_metadata WHERE position_id=?", (position_id,)
        ).fetchone()
        return Decimal(str(row["adjusted_shares"])) if row else Decimal("0")

    def live_exchange_order_ids(self) -> set[str]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT exchange_order_id FROM orders WHERE exchange_order_id IS NOT NULL"
            ).fetchall()
        return {str(row["exchange_order_id"]) for row in rows}

    def live_assets_closed_since(self, since_utc: str) -> set[tuple[str, str]]:
        """(condition, asset) of the bets that ended a moment ago: the wallet may still show them."""
        with self.connection() as conn:
            return {(str(row[0]), str(row[1])) for row in conn.execute(
                """SELECT m.condition_id,m.asset_id FROM positions p JOIN live_position_metadata m ON m.position_id=p.id
                   WHERE p.status='closed' AND p.closed_at_utc>=?""", (since_utc,)).fetchall()}

    def recorded_fill_ids(self) -> set[str]:
        """Trades that are, or were until Polymarket cancelled them, in the books."""
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT exchange_fill_id FROM order_fills UNION SELECT trade_id FROM failed_trades").fetchall()
        return {str(row["exchange_fill_id"]) for row in rows}

    def adopt_live_exchange_order_id(self, order_id: str, exchange_order_id: str, at_utc: str) -> None:
        """Attach the ID of an order that Polymarket accepted although no answer arrived."""
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "UPDATE orders SET status='submitted',exchange_order_id=?,updated_at_utc=? WHERE id=?",
                (exchange_order_id, at_utc, order_id),
            )
            conn.execute(
                """UPDATE live_order_metadata SET reconcile_status='pending',last_error=NULL,
                   updated_at_utc=? WHERE order_id=?""",
                (at_utc, order_id),
            )
            conn.execute(
                "INSERT INTO audit_log(event_type,detail,created_at_utc) VALUES (?,?,?)",
                ("live_order_id_recovered", json.dumps(
                    {"order_id": order_id, "exchange_order_id": exchange_order_id},
                    separators=(",", ":")), at_utc),
            )

    def align_live_position_shares(self, position_id: str, shares: Decimal, at_utc: str) -> None:
        """Set an open position to the smaller amount the wallet really holds (0 closes it)."""
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT status,filled_shares FROM positions WHERE id=?", (position_id,)
            ).fetchone()
            if row is None or str(row["status"]) == "closed":
                return
            previous = Decimal(str(row["filled_shares"] or "0"))
            if shares < 0 or shares >= previous:
                raise ValueError("alignment may only reduce a LIVE position")
            closed = shares == 0
            conn.execute(
                """UPDATE positions SET status=?,filled_shares=?,updated_at_utc=?,
                   closed_at_utc=? WHERE id=?""",
                ("closed" if closed else str(row["status"]), format(shares, "f"), at_utc,
                 at_utc if closed else None, position_id),
            )
            adjusted = self._adjusted_shares(conn, position_id) + previous - shares
            conn.execute(
                "UPDATE live_position_metadata SET adjusted_shares=?,updated_at_utc=? WHERE position_id=?",
                (format(adjusted, "f"), at_utc, position_id),
            )
            conn.execute(
                "INSERT INTO audit_log(event_type,detail,created_at_utc) VALUES (?,?,?)",
                ("live_position_aligned_to_wallet", json.dumps(
                    {"position_id": position_id, "previous_shares": str(previous),
                     "wallet_shares": str(shares)}, separators=(",", ":")), at_utc),
            )

    def mark_live_position_wallet_absent(self, position_id: str, at_utc: str) -> None:
        """Close a local position only after a complete wallet-position read confirms zero shares."""
        if not position_id or not at_utc:
            raise ValueError("LIVE position and wallet-check timestamp are required")
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT status,filled_shares FROM positions WHERE id=?", (position_id,)
            ).fetchone()
            if row is None:
                raise ValueError("LIVE position does not exist")
            if str(row["status"]) == "closed":
                return
            conn.execute(
                """UPDATE positions SET status='closed',filled_shares='0',
                   closed_at_utc=?,updated_at_utc=? WHERE id=?""",
                (at_utc, at_utc, position_id),
            )
            conn.execute(
                "INSERT INTO audit_log(event_type,detail,created_at_utc) VALUES (?,?,?)",
                ("live_position_absent_from_wallet_after_stop",
                 json.dumps({"position_id": position_id,
                             "previous_shares": str(row["filled_shares"] or "0")},
                            separators=(",", ":")), at_utc),
            )

    def live_orders_requiring_reconciliation(self) -> list[dict[str, Any]]:
        """Return persisted LIVE orders that must be checked against the wallet before any retry."""
        with self.connection() as conn:
            rows = conn.execute(
                """SELECT o.id,o.idempotency_key,o.position_id,o.match_id,o.market,o.side,
                          o.status,o.exchange_order_id,o.filled_shares,o.created_at_utc,
                          m.request_json,m.response_json,m.trade_ids_json,
                          m.reconcile_status,m.last_error,m.submitted_at_utc,
                          p.status AS position_status,p.match_name,pm.market_id,pm.condition_id,pm.asset_id,
                          p.bot_id,(SELECT b.name FROM bots b WHERE b.id=p.bot_id) AS bot_name,
                          p.filled_shares AS position_shares,
                          EXISTS (SELECT 1 FROM failed_trades t JOIN orders x ON x.id=t.order_id
                                  WHERE x.position_id=o.position_id) AS trade_failed
                   FROM orders o
                   JOIN live_order_metadata m ON m.order_id=o.id
                   LEFT JOIN positions p ON p.id=o.position_id
                   LEFT JOIN live_position_metadata pm ON pm.position_id=o.position_id
                   WHERE m.reconcile_status IN ('pending','reconciliation_required')
                      OR o.status IN ('pending_submit','submitting','submitted','submission_unknown','partially_filled')
                   ORDER BY o.created_at_utc"""
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            for key in ("request_json", "response_json", "trade_ids_json"):
                raw = item.get(key)
                if key == "request_json":
                    try: item[key] = json.loads(raw or "{}")
                    except (TypeError, ValueError): item[key] = {}
                elif key == "response_json":
                    try: item[key] = json.loads(raw) if raw else None
                    except (TypeError, ValueError): item[key] = None
                else:
                    try: item[key] = json.loads(raw or "[]")
                    except (TypeError, ValueError): item[key] = []
            result.append(item)
        return result

    @staticmethod
    def _release_unfilled_match(conn: sqlite3.Connection, position_id: str) -> None:
        """Let a match be tried again when its BUY ended with no fill at all.

        A BUY whose trades failed after they were matched is not that: its match is never bought again.
        """
        conn.execute(
            """UPDATE live_position_metadata
               SET source_match_id=source_match_id || '#unfilled:' || position_id
               WHERE position_id=? AND instr(source_match_id,'#unfilled:')=0
                 AND EXISTS (SELECT 1 FROM positions p WHERE p.id=position_id AND p.status='closed')
                 AND NOT EXISTS (SELECT 1 FROM order_fills f JOIN orders o ON o.id=f.order_id
                                 WHERE o.position_id=?)
                 AND NOT EXISTS (SELECT 1 FROM failed_trades t JOIN orders o ON o.id=t.order_id
                                 WHERE o.position_id=?)""",
            (position_id, position_id, position_id),
        )

    def mark_live_order_reconciled_without_fill(
        self, order_id: str, *, final_status: str, reconciled_at_utc: str,
    ) -> None:
        """Close a confirmed no-fill/cancelled intent; callers must prove absence from wallet state."""
        if final_status not in {"no_fill", "cancelled"}:
            raise ValueError("final reconciliation status must be no_fill or cancelled")
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT position_id FROM orders WHERE id=?", (order_id,)
            ).fetchone()
            if row is None:
                raise ValueError("LIVE order does not exist")
            conn.execute(
                """UPDATE orders SET status=?,updated_at_utc=? WHERE id=?""",
                (final_status, reconciled_at_utc, order_id),
            )
            conn.execute(
                """UPDATE live_order_metadata SET reconcile_status='no_fill',
                   last_error=NULL,updated_at_utc=? WHERE order_id=?""",
                (reconciled_at_utc, order_id),
            )
            position_id = row["position_id"]
            if position_id:
                remaining_orders = conn.execute(
                    """SELECT COUNT(*) FROM orders o JOIN live_order_metadata m ON m.order_id=o.id
                       WHERE o.position_id=?
                         AND (m.reconcile_status IN ('pending','reconciliation_required')
                              OR o.status IN ('pending_submit','submitting','submitted','submission_unknown','partially_filled'))
                         AND o.id<>?""", (position_id, order_id)
                ).fetchone()[0]
                if not remaining_orders:
                    fill_rows = conn.execute(
                        """SELECT f.side,f.shares FROM order_fills f
                           JOIN orders o ON o.id=f.order_id WHERE o.position_id=?""",
                        (position_id,),
                    ).fetchall()
                    bought = sum(
                        (Decimal(str(item["shares"])) for item in fill_rows if item["side"] == "BUY"),
                        Decimal("0"),
                    )
                    sold = sum(
                        (Decimal(str(item["shares"])) for item in fill_rows if item["side"] == "SELL"),
                        Decimal("0"),
                    )
                    remaining = max(Decimal("0"), bought - sold - self._adjusted_shares(conn, position_id))
                    if bought > 0 and remaining <= Decimal("0.0000001"):
                        conn.execute(
                            """UPDATE positions SET status='closed',filled_shares='0',
                               closed_at_utc=?,updated_at_utc=? WHERE id=?""",
                            (reconciled_at_utc, reconciled_at_utc, position_id),
                        )
                    elif bought > 0:
                        conn.execute(
                            """UPDATE positions SET status='open',filled_shares=?,
                               closed_at_utc=NULL,updated_at_utc=? WHERE id=?""",
                            (format(remaining, 'f'), reconciled_at_utc, position_id),
                        )
                    else:
                        conn.execute(
                            """UPDATE positions SET status='closed',closed_at_utc=?,updated_at_utc=?
                               WHERE id=? AND status='pending_entry'""",
                            (reconciled_at_utc, reconciled_at_utc, position_id),
                        )
                        self._release_unfilled_match(conn, str(position_id))


    def recover_live_redeem_submissions(self, recovered_at_utc: str) -> int:
        """Convert interrupted relayer submissions into locked reconciliation state."""
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.execute(
                """UPDATE live_position_metadata SET redeem_status='reconciliation_required',
                   updated_at_utc=? WHERE redeem_status='submitting'""",
                (recovered_at_utc,),
            )
            if cursor.rowcount:
                conn.execute(
                    "INSERT INTO audit_log(event_type,detail,created_at_utc) VALUES (?,?,?)",
                    ("live_redeem_restart_recovery",
                     json.dumps({"positions": cursor.rowcount}, separators=(",", ":")),
                     recovered_at_utc),
                )
            return cursor.rowcount

    def live_open_positions(self) -> list[dict[str, Any]]:
        """Return persisted LIVE positions with their market and redemption state."""
        with self.connection() as conn:
            rows = conn.execute(
                """SELECT p.id,p.source_match_id,p.match_name,p.market,p.status,
                          p.filled_shares,p.average_entry_price,p.invested,p.created_at_utc,p.updated_at_utc,
                          p.bot_id,(SELECT b.name FROM bots b WHERE b.id=p.bot_id) AS bot_name,
                          pm.market_id,pm.condition_id,pm.asset_id,pm.match_payload_json,
                          pm.redeem_status,pm.redeem_tx_hash,
                          pm.updated_at_utc AS redeem_updated_at_utc,
                          (SELECT json_extract(om.request_json,'$.fee') FROM orders o
                           JOIN live_order_metadata om ON om.order_id=o.id
                           WHERE o.position_id=p.id AND o.side='BUY' LIMIT 1) AS fee_rule
                   FROM positions p JOIN live_position_metadata pm ON pm.position_id=p.id
                   WHERE p.status IN ('pending_entry','open','partially_filled','closing')
                   ORDER BY p.created_at_utc"""
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            try:
                item["match_payload"] = json.loads(item.pop("match_payload_json") or "{}")
            except (TypeError, ValueError):
                item["match_payload"] = {}
            item["fee_rule"] = json.loads(item["fee_rule"]) if item["fee_rule"] else None
            result.append(item)
        return result

    def mark_live_redeem_started(self, position_id: str, started_at_utc: str) -> dict[str, str]:
        """Persist a one-shot redemption boundary before calling the relayer."""
        if not position_id or not started_at_utc:
            raise ValueError("LIVE redemption position and timestamp are required")
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            live_state = conn.execute(
                "SELECT state FROM live_engine_control WHERE id=1"
            ).fetchone()
            if not live_state or str(live_state["state"]) != "running":
                raise RuntimeError("LIVE redemption is blocked unless the engine is running")
            row = conn.execute(
                """SELECT p.status,pm.condition_id,pm.redeem_status
                   FROM positions p JOIN live_position_metadata pm ON pm.position_id=p.id
                   WHERE p.id=?""", (position_id,)
            ).fetchone()
            if row is None:
                raise ValueError("LIVE redemption position does not exist")
            if str(row["status"]) not in {"open", "partially_filled"}:
                raise RuntimeError("LIVE position is not eligible for redemption")
            if str(row["redeem_status"]) != "not_started":
                raise RuntimeError("LIVE redemption is already submitted, unresolved, or terminal")
            conn.execute(
                """UPDATE live_position_metadata SET redeem_status='submitting',
                   updated_at_utc=? WHERE position_id=?""",
                (started_at_utc, position_id),
            )
            conn.execute(
                "INSERT INTO audit_log(event_type,detail,created_at_utc) VALUES (?,?,?)",
                ("live_redeem_submission_started",
                 json.dumps({"position_id": position_id}, separators=(",", ":")), started_at_utc),
            )
            return {"condition_id": str(row["condition_id"])}

    def mark_live_redeem_unknown(self, position_id: str, at_utc: str, error: str) -> None:
        if not position_id or not at_utc:
            raise ValueError("LIVE redemption position and timestamp are required")
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT redeem_status FROM live_position_metadata WHERE position_id=?",
                (position_id,),
            ).fetchone()
            if row is None:
                raise ValueError("LIVE redemption position does not exist")
            if str(row["redeem_status"]) != "submitting":
                raise RuntimeError("LIVE redemption is not in the submitting state")
            conn.execute(
                """UPDATE live_position_metadata SET redeem_status='reconciliation_required',
                   updated_at_utc=? WHERE position_id=?""",
                (at_utc, position_id),
            )
            conn.execute(
                "INSERT INTO audit_log(event_type,detail,created_at_utc) VALUES (?,?,?)",
                ("live_redeem_outcome_unknown",
                 json.dumps({"position_id": position_id, "error": error[:160]},
                            separators=(",", ":")), at_utc),
            )

    def mark_live_redeem_completed(
        self, position_id: str, tx_hash: str, completed_at_utc: str, *, per_share: Decimal = Decimal("1"),
    ) -> None:
        if per_share not in (Decimal("1"), Decimal("0.5")):
            raise ValueError("a share is paid either one dollar or half a dollar")
        if not position_id or not tx_hash or not completed_at_utc:
            raise ValueError("LIVE redemption transaction hash and timestamp are required")
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT redeem_status FROM live_position_metadata WHERE position_id=?",
                (position_id,),
            ).fetchone()
            if row is None:
                raise ValueError("LIVE redemption position does not exist")
            if str(row["redeem_status"]) != "submitting":
                raise RuntimeError("LIVE redemption is not in the submitting state")
            position = conn.execute(
                "SELECT filled_shares FROM positions WHERE id=?", (position_id,)
            ).fetchone()
            if position is None:
                raise ValueError("LIVE redemption position is missing")
            payout = Decimal(str(position["filled_shares"] or "0")) * per_share
            conn.execute(
                """UPDATE live_position_metadata SET redeem_status='redeemed',
                   redeem_tx_hash=?,updated_at_utc=? WHERE position_id=?""",
                (tx_hash, completed_at_utc, position_id),
            )
            conn.execute(
                """UPDATE positions SET status='closed',closed_at_utc=?,updated_at_utc=?
                   WHERE id=?""",
                (completed_at_utc, completed_at_utc, position_id),
            )
            conn.execute(
                """INSERT OR IGNORE INTO capital_ledger
                   (event_type,amount,currency,external_ref,created_at_utc)
                   VALUES ('settlement',?,'USDC',?,?)""",
                (str(payout), "live-redeem:" + position_id, completed_at_utc),
            )
            conn.execute(
                """INSERT OR IGNORE INTO operations
                   (match_name,description,type,status,amount,timestamp_utc,external_id)
                   SELECT match_name,?,?,'confirmed',?,?,? FROM positions WHERE id=?""",
                ("REDEEM", "REDEEM", str(payout), completed_at_utc, "live-redeem:" + position_id, position_id),
            )
            conn.execute(
                "INSERT INTO audit_log(event_type,detail,created_at_utc) VALUES (?,?,?)",
                ("live_redeem_completed",
                 json.dumps({"position_id": position_id, "tx_hash": tx_hash},
                            separators=(",", ":")), completed_at_utc),
            )
            conn.execute(
                """INSERT OR IGNORE INTO telegram_outbox
                   (event_id,message,status,attempts,next_attempt_at_utc,created_at_utc)
                   VALUES (?,?, 'pending',0,?,?)""",
                (f"live-redeem:v1:{position_id}",
                 self._position_end_message(conn, position_id, payout, completed_at_utc, half=per_share < 1),
                 completed_at_utc, completed_at_utc),
            )

    def note_position_check(self, position_id: str, needed: bool, at_utc: str) -> bool:
        """Remember that a position is "de verificat" (shares gone, result unknown) or fine again."""
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """SELECT event_type FROM audit_log
                   WHERE event_type IN ('live_position_check_needed','live_position_check_cleared')
                     AND json_extract(detail,'$.position_id')=? ORDER BY id DESC LIMIT 1""", (position_id,),
            ).fetchone()
            if (row is not None and row["event_type"] == "live_position_check_needed") == needed:
                return False
            conn.execute(
                "INSERT INTO audit_log(event_type,detail,created_at_utc) VALUES (?,?,?)",
                ("live_position_check_needed" if needed else "live_position_check_cleared",
                 json.dumps({"position_id": position_id}, separators=(",", ":")), at_utc),
            )
        return True

    def mark_live_redeem_reconciled(
        self, position_id: str, outcome: str, reconciled_at_utc: str,
        tx_hash: str | None = None, *, outside: bool = False, per_share: Decimal = Decimal("1"),
    ) -> None:
        """Resolve an ambiguous relayer result only after external proof.

        ``outside``: the owner redeemed the position without the bot, so none was in progress.
        """
        if per_share not in (Decimal("1"), Decimal("0.5")):
            raise ValueError("a share is paid either one dollar or half a dollar")
        if outcome not in {"redeemed", "not_started", "lost"}:
            raise ValueError("invalid LIVE redemption reconciliation outcome")
        if not position_id or not reconciled_at_utc or (outcome == "redeemed" and not tx_hash):
            raise ValueError("LIVE redemption reconciliation evidence is incomplete")
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT redeem_status FROM live_position_metadata WHERE position_id=?",
                (position_id,),
            ).fetchone()
            if row is None:
                raise ValueError("LIVE redemption position does not exist")
            if str(row["redeem_status"]) != ("not_started" if outside else "reconciliation_required"):
                raise RuntimeError("LIVE redemption does not require reconciliation")
            if outcome in {"redeemed", "lost"}:
                position = conn.execute(
                    "SELECT filled_shares FROM positions WHERE id=?", (position_id,)
                ).fetchone()
                if position is None:
                    raise ValueError("LIVE redemption position is missing")
                conn.execute(
                    """UPDATE positions SET status='closed',closed_at_utc=?,updated_at_utc=?
                       WHERE id=?""",
                    (reconciled_at_utc, reconciled_at_utc, position_id),
                )
                if outcome == "redeemed":
                    payout = Decimal(str(position["filled_shares"] or "0")) * per_share
                    conn.execute(
                        """INSERT OR IGNORE INTO capital_ledger
                           (event_type,amount,currency,external_ref,created_at_utc)
                           VALUES ('settlement',?,'USDC',?,?)""",
                        (str(payout), "live-redeem:" + position_id, reconciled_at_utc),
                    )
                    conn.execute(
                        """INSERT OR IGNORE INTO operations
                           (match_name,description,type,status,amount,timestamp_utc,external_id)
                           SELECT match_name,'REDEEM','REDEEM','confirmed',?,?,? FROM positions WHERE id=?""",
                        (str(payout), reconciled_at_utc, "live-redeem:" + position_id, position_id),
                    )
            conn.execute(
                """UPDATE live_position_metadata SET redeem_status=?,redeem_tx_hash=?,
                   updated_at_utc=? WHERE position_id=?""",
                (outcome, tx_hash if outcome == "redeemed" else None,
                 reconciled_at_utc, position_id),
            )
            conn.execute(
                "INSERT INTO audit_log(event_type,detail,created_at_utc) VALUES (?,?,?)",
                ("live_redeem_reconciled",
                 json.dumps({"position_id": position_id, "outcome": outcome, "outside": outside,
                             "tx_hash": tx_hash}, separators=(",", ":")), reconciled_at_utc),
            )
            if outcome == "redeemed":
                conn.execute(
                    """INSERT OR IGNORE INTO telegram_outbox
                       (event_id,message,status,attempts,next_attempt_at_utc,created_at_utc)
                       VALUES (?,?, 'pending',0,?,?)""",
                    (f"live-redeem:v1:{position_id}",
                     self._position_end_message(conn, position_id, payout, reconciled_at_utc, half=per_share < 1),
                     reconciled_at_utc, reconciled_at_utc),
                )

    def mark_live_position_lost(self, position_id: str, at_utc: str) -> None:
        if not position_id or not at_utc:
            raise ValueError("LIVE position and timestamp are required")
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT redeem_status FROM live_position_metadata WHERE position_id=?",
                (position_id,),
            ).fetchone()
            if row is None:
                raise ValueError("LIVE position does not exist")
            if str(row["redeem_status"]) not in {"not_started", "lost"}:
                raise RuntimeError("LIVE position redemption is already in progress or terminal")
            conn.execute(
                """UPDATE live_position_metadata SET redeem_status='lost',
                   updated_at_utc=? WHERE position_id=?""",
                (at_utc, position_id),
            )
            conn.execute(
                """UPDATE positions SET status='closed',closed_at_utc=?,updated_at_utc=?
                   WHERE id=?""",
                (at_utc, at_utc, position_id),
            )
            conn.execute(
                """INSERT OR IGNORE INTO operations
                   (match_name,description,type,status,amount,timestamp_utc,external_id)
                   SELECT match_name,?,?,'confirmed',?,?,? FROM positions WHERE id=?""",
                ("LOST", "LOST", "0", at_utc, "live-lost:" + position_id, position_id),
            )
            conn.execute(
                "INSERT INTO audit_log(event_type,detail,created_at_utc) VALUES (?,?,?)",
                ("live_position_lost",
                 json.dumps({"position_id": position_id}, separators=(",", ":")), at_utc),
            )
            conn.execute(
                """INSERT OR IGNORE INTO telegram_outbox
                   (event_id,message,status,attempts,next_attempt_at_utc,created_at_utc)
                   VALUES (?,?,'pending',0,?,?)""",
                (notifications.notify_id("sell_filled", f"lost:{position_id}"),
                 self._position_end_message(conn, position_id, None, at_utc), at_utc, at_utc),
            )

    def prune_match_feed(self, before_utc: str, limit: int = 2000) -> int:
        """Delete one small batch of old match history; matches with an open position keep theirs."""
        with self.connection() as conn:
            return conn.execute(
                """DELETE FROM match_feed_snapshots WHERE id IN (
                       SELECT f.id FROM match_feed_snapshots f
                       WHERE f.received_at_utc<? AND f.source_match_id NOT IN (
                           SELECT m.source_match_id FROM live_position_metadata m
                           JOIN positions p ON p.id=m.position_id
                           WHERE p.status IN ('pending_entry','open','partially_filled','closing'))
                       LIMIT ?)""", (before_utc, limit),
            ).rowcount

    def prune_finished_matches(self, before_utc: str, now_utc: str) -> int:
        """Take finished matches off the list; one with shares or an order stays. Bets and their history are other tables."""
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            gone = []
            for row in conn.execute(
                    "SELECT source_match_id,payload_json FROM selected_matches WHERE received_at_utc<?", (before_utc,)).fetchall():
                match = json.loads(row["payload_json"])
                finished = (str(match.get("status") or "").casefold().replace("-", "_") in FINISHED_STATUSES
                            or str(match.get("status_short") or "").upper() in FINISHED_SHORTS)
                if finished and not self._match_is_held(conn, str(row["source_match_id"])):
                    gone.append((row["source_match_id"],))
            conn.executemany("DELETE FROM selected_matches WHERE source_match_id=?", gone)
            conn.executemany("DELETE FROM match_eligibility WHERE source_match_id=?", gone)
            if gone:
                conn.execute("INSERT INTO audit_log(event_type, detail, created_at_utc) VALUES (?,?,?)",
                             ("finished_matches_removed", str(len(gone)), now_utc))
        return len(gone)

    def live_open_matches(self) -> list[dict[str, Any]]:
        """Return persisted source snapshots for live positions, even after queue removal."""
        with self.connection() as conn:
            rows = conn.execute(
                """SELECT
                       COALESCE(
                           (SELECT f.payload_json FROM match_feed_snapshots f
                            WHERE f.source='aloha' AND f.source_match_id=m.source_match_id
                            ORDER BY f.received_at_utc DESC LIMIT 1),
                           m.match_payload_json
                       ) AS match_payload_json,
                       e.state AS eligibility_state,e.reason AS eligibility_reason,
                       e.goal_detected_at_utc
                   FROM live_position_metadata m
                   JOIN positions p ON p.id=m.position_id
                   LEFT JOIN match_eligibility e ON e.source_match_id=m.source_match_id
                   WHERE p.status IN ('pending_entry','open','partially_filled','closing')
                   ORDER BY p.created_at_utc"""
            ).fetchall()
        matches: list[dict[str, Any]] = []
        for row in rows:
            try:
                payload = json.loads(row["match_payload_json"])
                if isinstance(payload, dict) and payload.get("source_match_id"):
                    payload["eligibility_state"] = row["eligibility_state"] or "eligible"
                    payload["eligibility_reason"] = row["eligibility_reason"]
                    payload["goal_detected_at_utc"] = row["goal_detected_at_utc"]
                    payload["purchase_suspended"] = payload["eligibility_state"] == "goal_pending"
                    matches.append(payload)
            except (TypeError, ValueError):
                continue
        return matches

    def prepare_live_buy_intent(
        self, *, idempotency_key: str, source_match_id: str, match_name: str,
        market: str, market_id: str, condition_id: str, asset_id: str,
        match_payload: dict[str, Any], request: dict[str, Any], now_utc: str, bot_id: str,
    ) -> dict[str, Any]:
        """Atomically persist one LIVE BUY intent of one bot before any network submission.

        Checked again here, inside the transaction: the bot is on, has no other bet, has the money, and
        nobody holds this match (live_position_metadata.source_match_id is UNIQUE)."""
        required = (idempotency_key, source_match_id, match_name, market,
                    market_id, condition_id, asset_id, now_utc, bot_id)
        if any(not isinstance(value, str) or not value.strip() for value in required):
            raise ValueError("LIVE buy intent is missing a required identifier")
        if not isinstance(match_payload, dict) or not isinstance(request, dict):
            raise ValueError("LIVE buy intent payloads must be objects")
        position_id, order_id = str(uuid.uuid4()), str(uuid.uuid4())
        payload_json = json.dumps(match_payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        request_json = json.dumps(request, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT id,position_id,status FROM orders WHERE idempotency_key=?",
                (idempotency_key,),
            ).fetchone()
            if existing:
                return {"created": False, "order_id": str(existing["id"]),
                        "position_id": str(existing["position_id"]), "status": str(existing["status"])}
            previous_match = conn.execute(
                "SELECT position_id FROM live_position_metadata WHERE source_match_id=?",
                (source_match_id,),
            ).fetchone()
            if previous_match:
                return {"created": False, "position_id": str(previous_match["position_id"]),
                        "reason": "match_already_traded"}
            bot = conn.execute("SELECT state FROM live_engine_control WHERE id=1").fetchone()
            if not bot or str(bot["state"]) != "running":
                raise RuntimeError("LIVE engine is not explicitly armed")
            owner = conn.execute("SELECT enabled FROM bots WHERE id=?", (bot_id,)).fetchone()
            if owner is None or not owner["enabled"]:
                raise RuntimeError("this bot is switched off")
            active = conn.execute(
                """SELECT id FROM positions WHERE bot_id=?
                   AND status IN ('pending_entry','open','partially_filled','closing')
                   LIMIT 1""", (bot_id,)
            ).fetchone()
            if active:
                raise RuntimeError("this bot already has a bet or an order")
            if bots.order_cost(request) > bots.money(conn)[bot_id]["free"]:
                raise RuntimeError("this bot does not have the money")
            eligibility = conn.execute(
                "SELECT state FROM match_eligibility WHERE source_match_id=?",
                (source_match_id,),
            ).fetchone()
            if eligibility is None or str(eligibility["state"]) != "eligible":
                raise RuntimeError("match is not eligible for a new LIVE entry")
            conn.execute(
                """INSERT INTO positions
                   (id,source_match_id,match_name,market,status,created_at_utc,updated_at_utc,bot_id)
                   VALUES (?,?,?,?, 'pending_entry',?,?,?)""",
                (position_id, source_match_id, match_name, market, now_utc, now_utc, bot_id),
            )
            conn.execute(
                """INSERT INTO live_position_metadata
                   (position_id,source_match_id,market_id,condition_id,asset_id,
                    match_payload_json,updated_at_utc)
                   VALUES (?,?,?,?,?,?,?)""",
                (position_id, source_match_id, market_id, condition_id, asset_id,
                 payload_json, now_utc),
            )
            conn.execute(
                """INSERT INTO orders
                   (id,idempotency_key,position_id,match_id,market,side,status,
                    created_at_utc,updated_at_utc)
                   VALUES (?,?,?,?,?,'BUY','pending_submit',?,?)""",
                (order_id, idempotency_key, position_id, source_match_id, market, now_utc, now_utc),
            )
            conn.execute(
                """INSERT INTO live_order_metadata
                   (order_id,request_json,reconcile_status,updated_at_utc)
                   VALUES (?,?,'pending',?)""",
                (order_id, request_json, now_utc),
            )
            conn.execute(
                "INSERT INTO audit_log(event_type,detail,created_at_utc) VALUES (?,?,?)",
                ("live_buy_intent_created", json.dumps(
                    {"order_id": order_id, "position_id": position_id, "bot": bot_id,
                     "source_match_id": source_match_id, "idempotency_key": idempotency_key},
                    separators=(",", ":")), now_utc),
            )
        return {"created": True, "order_id": order_id, "position_id": position_id,
                "status": "pending_submit"}

    def prepare_live_sell_intent(
        self, *, idempotency_key: str, position_id: str, request: dict[str, Any],
        now_utc: str, allow_stopping: bool = False,
    ) -> dict[str, Any]:
        """Persist a SELL intent against an existing open position before posting it."""
        from decimal import Decimal, InvalidOperation

        if not idempotency_key or not position_id or not now_utc or not isinstance(request, dict):
            raise ValueError("LIVE sell intent is missing required fields")
        if str(request.get("side") or "").upper() != "SELL":
            raise ValueError("LIVE sell request must have side SELL")
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT id,position_id,status FROM orders WHERE idempotency_key=?",
                (idempotency_key,),
            ).fetchone()
            if existing:
                return {"created": False, "order_id": str(existing["id"]),
                        "position_id": str(existing["position_id"]), "status": str(existing["status"])}
            live_state = conn.execute(
                "SELECT state FROM live_engine_control WHERE id=1"
            ).fetchone()
            current_state = str(live_state["state"]) if live_state else "stopped"
            if current_state != "running" and not (allow_stopping and current_state == "stopping"):
                raise RuntimeError("LIVE SELL requires running state unless it is an explicit STOP exit")
            position = conn.execute(
                """SELECT p.status,p.filled_shares,pm.asset_id
                   FROM positions p JOIN live_position_metadata pm ON pm.position_id=p.id
                   WHERE p.id=?""", (position_id,)
            ).fetchone()
            if not position or position["status"] not in {"open", "partially_filled"}:
                raise RuntimeError("LIVE position is not open for a sell")
            try:
                available = Decimal(str(position["filled_shares"] or "0"))
                requested = Decimal(str(request.get("size", request.get("shares"))))
            except (InvalidOperation, TypeError, ValueError):
                raise ValueError("LIVE sell shares are invalid")
            if not available.is_finite() or not requested.is_finite() or requested <= 0 or requested > available:
                raise ValueError("LIVE sell shares exceed available position")
            if str(request.get("asset_id") or "") != str(position["asset_id"]):
                raise ValueError("LIVE sell asset does not match the persisted position")
            pending = conn.execute(
                """SELECT COUNT(*) FROM orders WHERE position_id=? AND side='SELL'
                   AND status IN ('pending_submit','submitted','submission_unknown','partially_filled')""",
                (position_id,),
            ).fetchone()[0]
            if pending:
                raise RuntimeError("a LIVE sell order is already pending for this position")
            order_id = str(uuid.uuid4())
            source_match_id = conn.execute(
                "SELECT source_match_id FROM live_position_metadata WHERE position_id=?",
                (position_id,),
            ).fetchone()["source_match_id"]
            conn.execute(
                """INSERT INTO orders
                   (id,idempotency_key,position_id,match_id,market,side,status,
                    requested_shares,created_at_utc,updated_at_utc)
                   VALUES (?,?,?,?,?,'SELL','pending_submit',?,?,?)""",
                (order_id, idempotency_key, position_id, source_match_id,
                 "Over 0.5 Goals YES", str(requested), now_utc, now_utc),
            )
            conn.execute(
                """INSERT INTO live_order_metadata
                   (order_id,request_json,reconcile_status,updated_at_utc)
                   VALUES (?,?,'pending',?)""",
                (order_id, json.dumps(request, separators=(",", ":"), sort_keys=True), now_utc),
            )
            conn.execute(
                "INSERT INTO audit_log(event_type,detail,created_at_utc) VALUES (?,?,?)",
                ("live_sell_intent_created", json.dumps(
                    {"order_id": order_id, "position_id": position_id,
                     "idempotency_key": idempotency_key}, separators=(",", ":")), now_utc),
            )
        return {"created": True, "order_id": order_id, "position_id": position_id,
                "status": "pending_submit"}

    def mark_live_order_submission_started(
        self, order_id: str, started_at_utc: str, *, allow_stopping: bool = False,
    ) -> None:
        """Persist the transition immediately before POST; a crash afterward is ambiguous."""
        if not order_id or not started_at_utc:
            raise ValueError("LIVE order ID and submission timestamp are required")
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT status,side FROM orders WHERE id=?", (order_id,)
            ).fetchone()
            if row is None:
                raise ValueError("LIVE order intent does not exist")
            if str(row["status"]) != "pending_submit":
                raise RuntimeError("LIVE order is not in the pending_submit state")
            live_state = conn.execute(
                "SELECT state FROM live_engine_control WHERE id=1"
            ).fetchone()
            live_state = str(live_state["state"]) if live_state else "stopped"
            side = str(row["side"]).upper()
            if side == "BUY" and live_state != "running":
                raise RuntimeError("LIVE BUY blocked because explicit START is no longer active")
            if side == "SELL" and live_state != "running" and not (
                allow_stopping and live_state == "stopping"
            ):
                raise RuntimeError("LIVE SELL blocked outside running state unless it is a STOP exit")
            if side == "BUY":
                eligibility = conn.execute(
                    """SELECT e.state FROM match_eligibility e
                       JOIN orders o ON o.match_id=e.source_match_id
                       WHERE o.id=?""",
                    (order_id,),
                ).fetchone()
                if eligibility is None or str(eligibility["state"]) != "eligible":
                    raise RuntimeError("LIVE BUY blocked because match eligibility changed before POST")
                snapshot = conn.execute(
                    """SELECT s.payload_json,o.match_id FROM selected_matches s
                       JOIN orders o ON o.match_id=s.source_match_id WHERE o.id=?""",
                    (order_id,),
                ).fetchone()
                if snapshot is None:
                    raise RuntimeError("LIVE BUY blocked because the latest Aloha match snapshot is missing")
                try:
                    match = json.loads(snapshot["payload_json"])
                    source = match.get("source") if isinstance(match, dict) else None
                    score = match.get("score") if isinstance(match, dict) else None
                    cards = match.get("cards") if isinstance(match, dict) else None
                    source_id = str(match.get("source_match_id") or "")
                    fixture_id = str((source or {}).get("fixture_id") or "")
                    home_score, away_score = int(score["home"]), int(score["away"])
                    home_red, away_red = int(cards["home_red"]), int(cards["away_red"])
                    minute = match_minute(match)
                    updated = datetime.fromisoformat(
                        str(match.get("updated_at_utc") or "").replace("Z", "+00:00")
                    )
                    started = datetime.fromisoformat(started_at_utc.replace("Z", "+00:00"))
                    if updated.tzinfo is None or started.tzinfo is None:
                        raise ValueError("match timestamps must include a timezone")
                    age_seconds = (
                        started.astimezone(timezone.utc) - updated.astimezone(timezone.utc)
                    ).total_seconds()
                    from .paper import match_max_age, match_under_way
                    first_minute, minute_limit = conn.execute(
                        "SELECT min_minute,exclude_minute FROM bot_settings WHERE id=1").fetchone()
                    valid_snapshot = (
                        source_id == str(snapshot["match_id"])
                        and bool(source_id) and fixture_id == source_id
                        and match_under_way(match)
                        and home_score == 0 and away_score == 0
                        and home_red == 0 and away_red == 0
                        and first_minute <= minute < minute_limit
                        and -5 <= age_seconds <= match_max_age(match)
                    )
                except (KeyError, TypeError, ValueError, AttributeError):
                    valid_snapshot = False
                if not valid_snapshot:
                    raise RuntimeError(
                        "LIVE BUY blocked because the latest match is no longer 0-0, "
                        "red-card-free, inside the chosen minutes, live, and fresh"
                    )
            if side == "SELL" and live_state not in {"running", "stopping"}:
                raise RuntimeError("LIVE SELL blocked because the engine is stopped")
            conn.execute(
                "UPDATE orders SET status='submitting',updated_at_utc=? WHERE id=?",
                (started_at_utc, order_id),
            )
            conn.execute(
                """UPDATE live_order_metadata SET reconcile_status='reconciliation_required',
                   submitted_at_utc=?,updated_at_utc=? WHERE order_id=?""",
                (started_at_utc, started_at_utc, order_id),
            )
            conn.execute(
                "INSERT INTO audit_log(event_type,detail,created_at_utc) VALUES (?,?,?)",
                ("live_order_submission_started",
                 json.dumps({"order_id": order_id}, separators=(",", ":")), started_at_utc),
            )

    @staticmethod
    def _order_problem_message(conn: sqlite3.Connection, order_id: str, status: str, reason: str) -> str:
        row = conn.execute(
            """SELECT o.side,o.match_id,o.position_id,p.match_name,m.request_json FROM orders o
               JOIN live_order_metadata m ON m.order_id=o.id
               LEFT JOIN positions p ON p.id=o.position_id WHERE o.id=?""", (order_id,),
        ).fetchone()
        side, name = str(row["side"]).upper(), row["match_name"]
        bot = Database._bot_name(conn, str(row["position_id"]))
        if status == "submission_unknown":
            request = json.loads(row["request_json"] or "{}")
            return telegram_texts.order_uncertain(
                side, name, reason, shares=request.get("size"), price=request.get("price"), bot=bot)
        # The attempts are counted from the last START, like the engine does.
        attempt = conn.execute(
            """SELECT COUNT(*) FROM orders o JOIN positions p ON p.id=o.position_id
               WHERE o.match_id=? AND o.side='BUY' AND o.status='rejected'
               AND p.bot_id IS (SELECT bot_id FROM positions WHERE id=?) AND o.created_at_utc>=COALESCE((SELECT MAX(created_at_utc) FROM audit_log
                                             WHERE event_type='live_bot_started'),'')""",
            (row["match_id"], row["position_id"]),
        ).fetchone()[0]
        return telegram_texts.order_rejected(side, name, reason, attempt=max(1, int(attempt)), bot=bot)

    @staticmethod
    def _position_end_message(
        conn: sqlite3.Connection, position_id: str, payout: Decimal | None, at_utc: str, *, half: bool = False,
    ) -> str:
        """Won (with the payout), paid half or lost (None): the result of the whole position."""
        row = conn.execute(
            """SELECT p.match_name,m.original_invested,m.sell_proceeds,m.sell_fees FROM positions p
               JOIN live_position_metadata m ON m.position_id=p.id WHERE p.id=?""", (position_id,),
        ).fetchone()
        invested, proceeds, fees = (Decimal(str(row[key] or "0"))
                                    for key in ("original_invested", "sell_proceeds", "sell_fees"))
        name, bot = str(row["match_name"] or "Meci"), Database._bot_name(conn, position_id)
        if payout is None:
            return telegram_texts.position_lost(name, invested, proceeds - fees, at_utc, bot)
        return (telegram_texts.position_half if half else telegram_texts.position_won)(
            name, payout, invested, proceeds - fees, at_utc, Database._expected_balance(conn), bot)

    def bot_name_for(self, identity: str) -> str | None:
        """The bot behind a position or an order; None for anything else."""
        with self.connection() as conn:
            row = conn.execute("SELECT position_id FROM orders WHERE id=?", (identity,)).fetchone()
            return self._bot_name(conn, str(row["position_id"]) if row else identity)

    def match_name_for(self, identity: str) -> str | None:
        """The match behind a position, order or AlohaScan match ID; None for any other identity."""
        with self.connection() as conn:
            row = conn.execute(
                """SELECT match_name FROM positions WHERE id=:id
                   UNION ALL SELECT p.match_name FROM orders o JOIN positions p ON p.id=o.position_id WHERE o.id=:id
                   LIMIT 1""", {"id": identity},
            ).fetchone()
            if row is not None:
                return str(row["match_name"])
            row = conn.execute(
                "SELECT payload_json FROM selected_matches WHERE source_match_id=?", (identity,)
            ).fetchone()
        if row is None:
            return None
        match = json.loads(row["payload_json"])
        return " vs ".join(str((match.get(side) or {}).get("name") or "?") for side in ("home_team", "away_team"))

    def mark_live_order_submission(
        self, order_id: str, *, status: str, exchange_order_id: str | None,
        response: dict[str, Any] | None, submitted_at_utc: str,
        error: str | None = None, outcome_unknown: bool = False,
    ) -> None:
        """Persist post_order outcome; unknown outcomes require reconciliation, never retry."""
        if status not in {"submitted", "rejected", "submission_unknown"}:
            raise ValueError("invalid LIVE order submission status")
        response_json = json.dumps(response, separators=(",", ":"), sort_keys=True) if response is not None else None
        reconcile = "reconciliation_required" if outcome_unknown else (
            "no_fill" if status == "rejected" else "pending"
        )
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT position_id,side FROM orders WHERE id=?", (order_id,)
            ).fetchone()
            if row is None:
                raise ValueError("LIVE order intent does not exist")
            conn.execute(
                """UPDATE orders SET status=?,exchange_order_id=COALESCE(?,exchange_order_id),
                   updated_at_utc=? WHERE id=?""",
                (status, exchange_order_id, submitted_at_utc, order_id),
            )
            conn.execute(
                """UPDATE live_order_metadata SET response_json=?,reconcile_status=?,
                   last_error=?,submitted_at_utc=?,updated_at_utc=? WHERE order_id=?""",
                (response_json, reconcile, error[:500] if error else None,
                 submitted_at_utc, submitted_at_utc, order_id),
            )
            if outcome_unknown and str(row["side"]) == "BUY" and row["position_id"]:
                conn.execute(
                    "UPDATE positions SET status='pending_entry',updated_at_utc=? WHERE id=?",
                    (submitted_at_utc, row["position_id"]),
                )
            elif status == "rejected" and str(row["side"]) == "BUY" and row["position_id"]:
                position_id = str(row["position_id"])
                other_pending = conn.execute(
                    """SELECT COUNT(*) FROM orders o
                       JOIN live_order_metadata m ON m.order_id=o.id
                       WHERE o.position_id=? AND o.id<>?
                         AND (m.reconcile_status IN ('pending','reconciliation_required')
                              OR o.status IN ('pending_submit','submitted','submission_unknown','partially_filled'))""",
                    (position_id, order_id),
                ).fetchone()[0]
                any_fills = conn.execute(
                    "SELECT COUNT(*) FROM order_fills WHERE order_id IN (SELECT id FROM orders WHERE position_id=?)",
                    (position_id,),
                ).fetchone()[0]
                if not other_pending and not any_fills:
                    conn.execute(
                        """UPDATE positions SET status='closed',closed_at_utc=?,updated_at_utc=?
                           WHERE id=? AND status='pending_entry'""",
                        (submitted_at_utc, submitted_at_utc, position_id),
                    )
                    self._release_unfilled_match(conn, position_id)
            if status in {"rejected", "submission_unknown"}:
                event_id = f"live-error:v1:{order_id}:{status}"
                if status == "rejected" and str(row["side"]) == "SELL":
                    # A SELL is retried: one alert per position and hour.
                    event_id = f"live-error:v1:{row['position_id']}:{submitted_at_utc[:13]}:{status}"
                reason = str((response or {}).get("message") or error or "necunoscut")[:300]
                message = self._order_problem_message(conn, order_id, status, reason)
                conn.execute(
                    """INSERT OR IGNORE INTO telegram_outbox
                       (event_id,message,status,attempts,next_attempt_at_utc,created_at_utc)
                       VALUES (?,?,'pending',0,?,?)""",
                    (event_id, message, submitted_at_utc, submitted_at_utc),
                )

    def paper_open_matches(self) -> list[dict[str, Any]]:
        """Return persisted entry snapshots for open PAPER positions."""
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT match_payload_json FROM paper_positions WHERE status='open' ORDER BY created_at_utc"
            ).fetchall()
        matches = []
        for row in rows:
            try:
                payload = json.loads(row["match_payload_json"])
                if isinstance(payload, dict) and payload.get("source_match_id"):
                    matches.append(payload)
            except (TypeError, ValueError):
                continue
        return matches

    @staticmethod
    def _match_is_held(conn: Any, source_match_id: str) -> bool:
        """The bot has shares, a waiting order or an order it is not sure about on this match."""
        return conn.execute(
            """SELECT 1 FROM positions WHERE source_match_id=?
                 AND status IN ('pending_entry','open','partially_filled','closing')
               UNION ALL
               SELECT 1 FROM orders o LEFT JOIN live_order_metadata m ON m.order_id=o.id
                WHERE o.match_id=? AND (m.reconcile_status IN ('pending','reconciliation_required')
                  OR o.status IN ('pending_submit','submitting','submitted','submission_unknown','partially_filled'))
               LIMIT 1""", (source_match_id, source_match_id)).fetchone() is not None

    def held_match_ids(self) -> list[str]:
        """The listed matches with shares or an order: they stay until the money is out."""
        with self.connection() as conn:
            rows = conn.execute(
                """SELECT source_match_id AS id FROM positions
                    WHERE status IN ('pending_entry','open','partially_filled','closing')
                   UNION SELECT match_id FROM orders ORDER BY id""").fetchall()
            listed = {str(row[0]) for row in conn.execute("SELECT source_match_id FROM selected_matches")}
            return [str(row["id"]) for row in rows if str(row["id"]) in listed and self._match_is_held(conn, str(row["id"]))]

    def remove_selected_match(self, source_match_id: str, removed_at: str, *, provisional: bool = False) -> bool | None:
        """True = removed, False = not here. ``provisional`` (AlohaScan's own rotation) never touches a held match: None."""
        with self.connection() as conn:
            if provisional:
                # One transaction with the delete: a BUY prepared meanwhile is seen here or fails its own check.
                conn.execute("BEGIN IMMEDIATE")
                if self._match_is_held(conn, source_match_id):
                    return None
            cursor = conn.execute("DELETE FROM selected_matches WHERE source_match_id=?", (source_match_id,))
            removed = cursor.rowcount > 0
            if removed:
                conn.execute("DELETE FROM match_eligibility WHERE source_match_id=?", (source_match_id,))
                conn.execute(
                    "INSERT INTO audit_log(event_type, detail, created_at_utc) VALUES (?,?,?)",
                    ("aloha_match_removed", source_match_id, removed_at),
                )
        return removed

    def get_telegram_update_offset(self) -> int:
        with self.connection() as conn:
            row = conn.execute(
                "SELECT detail FROM service_checks WHERE service='telegram_updates'"
            ).fetchone()
        try:
            return max(0, int(row["detail"])) if row else 0
        except (TypeError, ValueError):
            return 0

    def set_telegram_update_offset(self, offset: int, checked_at_utc: str) -> None:
        value = max(0, int(offset))
        with self.connection() as conn:
            conn.execute(
                """INSERT INTO service_checks(service,status,checked_at_utc,detail)
                   VALUES('telegram_updates','connected',?,?)
                   ON CONFLICT(service) DO UPDATE SET
                   status=excluded.status,checked_at_utc=excluded.checked_at_utc,
                   detail=excluded.detail""",
                (checked_at_utc, str(value)),
            )

    def enqueue_telegram_notification(self, event_id: str, message: str, created_at: str) -> bool:
        # Explicit allowlist: only events known to the notification catalogue are queued.
        if not event_id or not message or notifications.option_for(event_id) == notifications.UNKNOWN:
            return False
        with self.connection() as conn:
            cursor = conn.execute(
                """INSERT OR IGNORE INTO telegram_outbox
                   (event_id,message,status,attempts,next_attempt_at_utc,created_at_utc)
                   VALUES (?,?,'pending',0,?,?)""",
                (event_id[:240], message[:4000], created_at, created_at),
            )
        return cursor.rowcount == 1

    @staticmethod
    def _notification_settings(conn: sqlite3.Connection) -> dict[str, bool]:
        saved = {row["option_key"]: bool(row["enabled"]) for row in conn.execute(
            "SELECT option_key,enabled FROM notification_settings"
        ).fetchall()}
        return {key: saved.get(key, True) for key in (notifications.MASTER, *notifications.KEYS)}

    def get_notification_settings(self) -> dict[str, bool]:
        with self.connection() as conn:
            return self._notification_settings(conn)

    def update_notification_settings(self, changes: dict[str, bool], updated_at_utc: str) -> dict[str, bool]:
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.executemany(
                """INSERT INTO notification_settings(option_key,enabled,updated_at_utc) VALUES(?,?,?)
                   ON CONFLICT(option_key) DO UPDATE SET
                   enabled=excluded.enabled,updated_at_utc=excluded.updated_at_utc""",
                [(key, int(value), updated_at_utc) for key, value in changes.items()],
            )
            conn.execute(
                "INSERT INTO audit_log(event_type,detail,created_at_utc) VALUES (?,?,?)",
                ("notification_settings_updated",
                 json.dumps(changes, sort_keys=True, separators=(",", ":")), updated_at_utc),
            )
            return self._notification_settings(conn)

    def get_monitor_state(self, name: str) -> dict[str, Any]:
        with self.connection() as conn:
            row = conn.execute("SELECT state_json FROM monitor_state WHERE name=?", (name,)).fetchone()
        try:
            state = json.loads(row["state_json"]) if row else {}
        except ValueError:
            state = {}
        return state if isinstance(state, dict) else {}

    def save_monitor_state(self, name: str, state: dict[str, Any]) -> None:
        with self.connection() as conn:
            conn.execute(
                """INSERT INTO monitor_state(name,state_json) VALUES(?,?)
                   ON CONFLICT(name) DO UPDATE SET state_json=excluded.state_json""",
                (name, json.dumps(state, separators=(",", ":"))),
            )

    @staticmethod
    def _expected_balance(conn: sqlite3.Connection) -> Decimal | None:
        """What the wallet should hold now: the last calm reading plus what was booked since."""
        row = conn.execute("SELECT state_json FROM monitor_state WHERE name='health_monitor'").fetchone()
        try:
            base = json.loads(row["state_json"])["balance"]
            return Decimal(base["wallet"]) + Database._booked_cash(conn) - Decimal(base["booked"])
        except (TypeError, KeyError, ValueError, ArithmeticError):
            return None

    def booked_cash_total(self) -> Decimal:
        """Every wallet movement the bot knows about: fills, fees, redemptions, withdrawals."""
        with self.connection() as conn:
            return self._booked_cash(conn)

    @staticmethod
    def _booked_cash(conn: sqlite3.Connection) -> Decimal:
        total = sum((Decimal(str(row["amount"])) for row in conn.execute(
            "SELECT amount FROM capital_ledger"
        ).fetchall()), Decimal("0"))
        if conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='withdrawal_transfers'"
        ).fetchone():
            # The money left the wallet once there is a transaction hash, whatever came after.
            total -= sum((Decimal(str(row["amount_usdc"])) for row in conn.execute(
                "SELECT amount_usdc FROM withdrawal_transfers WHERE tx_hash IS NOT NULL"
            ).fetchall()), Decimal("0"))
        return total

    def recover_telegram_outbox(self) -> int:
        with self.connection() as conn:
            cursor = conn.execute(
                "UPDATE telegram_outbox SET status='pending' WHERE status='sending'"
            )
        return cursor.rowcount

    def claim_telegram_notifications(self, now_utc: str, limit: int = 10) -> list[dict[str, Any]]:
        claimed = []
        with self.connection() as conn:
            # The one gate before delivery: unknown events never leave, and the dashboard
            # switches are read here, so a change applies at once to messages already queued.
            settings = self._notification_settings(conn)
            rows = []
            for row in conn.execute(
                """SELECT id,event_id,message,attempts,next_attempt_at_utc FROM telegram_outbox
                   WHERE status='pending' ORDER BY id"""
            ).fetchall():
                if notifications.allowed(row["event_id"], settings):
                    if row["next_attempt_at_utc"] <= now_utc and len(rows) < max(1, min(int(limit), 50)):
                        rows.append(row)
                    continue
                known = notifications.option_for(row["event_id"]) != notifications.UNKNOWN
                conn.execute(
                    "UPDATE telegram_outbox SET status='failed',last_error=? WHERE id=?",
                    ("disabled_in_notification_settings" if known
                     else "suppressed_by_transaction_only_notification_policy", row["id"]),
                )
            for row in rows:
                cursor = conn.execute(
                    """UPDATE telegram_outbox SET status='sending',attempts=attempts+1
                       WHERE id=? AND status='pending'""",
                    (row["id"],),
                )
                if cursor.rowcount == 1:
                    claimed.append({
                        "id": row["id"], "event_id": row["event_id"],
                        "message": row["message"], "attempts": row["attempts"] + 1,
                    })
        return claimed

    def mark_telegram_notification_sent(
        self, notification_id: int, sent_at: str, message_id: str | None = None
    ) -> None:
        with self.connection() as conn:
            conn.execute(
                """UPDATE telegram_outbox SET status='sent',sent_at_utc=?,
                   telegram_message_id=?,last_error=NULL WHERE id=? AND status='sending'""",
                (sent_at, message_id, notification_id),
            )

    def retry_telegram_notification(
        self, notification_id: int, next_attempt_at: str, error: str,
        permanent: bool = False,
    ) -> None:
        with self.connection() as conn:
            conn.execute(
                """UPDATE telegram_outbox SET status=?,next_attempt_at_utc=?,last_error=?
                   WHERE id=? AND status='sending'""",
                ("failed" if permanent else "pending", next_attempt_at, error[:500], notification_id),
            )

    def telegram_outbox_counts(self) -> dict[str, int]:
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT status,COUNT(*) AS count FROM telegram_outbox GROUP BY status"
            ).fetchall()
        counts = {"pending": 0, "sending": 0, "sent": 0, "failed": 0}
        counts.update({str(row["status"]): int(row["count"]) for row in rows})
        return counts

    def get_bot_settings(self) -> dict[str, Any]:
        with self.connection() as conn:
            row = conn.execute(
                """SELECT buy_steps_x100,min_sell_price_cents_x100,stake_mode,stake_amount_usdc,
                          exclude_minute,min_minute,updated_at_utc
                   FROM bot_settings WHERE id=1"""
            ).fetchone()
        if row is None:
            return {
                "buy_steps_x100": list(price_steps.DEFAULT_X100),
                "min_sell_price_cents_x100": 9900, "min_sell_price_cents_exact": "99.00",
                "stake_mode": "fixed", "stake_amount_usdc": 100, "exclude_minute": 70, "min_minute": 15,
                "updated_at_utc": None,
            }
        sell_x100 = int(row["min_sell_price_cents_x100"])
        return {
            "buy_steps_x100": json.loads(row["buy_steps_x100"]),
            "min_sell_price_cents_x100": sell_x100,
            "min_sell_price_cents_exact": f"{sell_x100 // 100}.{sell_x100 % 100:02d}",
            "stake_mode": str(row["stake_mode"]),
            "stake_amount_usdc": int(row["stake_amount_usdc"]),
            "exclude_minute": int(row["exclude_minute"]),
            "min_minute": int(row["min_minute"]),
            "updated_at_utc": row["updated_at_utc"],
        }

    def update_bot_settings(
        self, updated_at_utc: str, *,
        stake_mode: str | None = None, stake_amount_usdc: int | None = None,
        buy_steps_x100: list[int] | None = None,
        min_sell_price_cents_x100: int | None = None,
        exclude_minute: int | None = None,
        min_minute: int | None = None,
    ) -> dict[str, Any]:
        current = self.get_bot_settings()
        steps = price_steps.checked(current["buy_steps_x100"] if buy_steps_x100 is None else buy_steps_x100)
        min_sell_x100 = current["min_sell_price_cents_x100"] if min_sell_price_cents_x100 is None else min_sell_price_cents_x100
        if isinstance(min_sell_x100, bool) or not isinstance(min_sell_x100, int) or not 8000 <= min_sell_x100 <= 9999:
            raise ValueError("min_sell_price_cents_x100 must be between 8000 and 9999.")
        if (buy_steps_x100 is not None or min_sell_price_cents_x100 is not None) and max(steps) >= min_sell_x100:
            raise ValueError("every BUY price must be lower than the SELL price.")
        mode = current["stake_mode"] if stake_mode is None else stake_mode
        amount = current["stake_amount_usdc"] if stake_amount_usdc is None else stake_amount_usdc
        if mode not in ("fixed", "unlimited"):
            raise ValueError("stake_mode must be fixed or unlimited.")
        if isinstance(amount, bool) or not isinstance(amount, int) or not 1 <= amount <= 5000:
            raise ValueError("stake_amount_usdc must be an integer between 1 and 5000.")
        minute_limit = current["exclude_minute"] if exclude_minute is None else exclude_minute
        if isinstance(minute_limit, bool) or not isinstance(minute_limit, int) or not 1 <= minute_limit <= 90:
            raise ValueError("exclude_minute must be an integer between 1 and 90.")
        first_minute = current["min_minute"] if min_minute is None else min_minute
        if isinstance(first_minute, bool) or not isinstance(first_minute, int) or not 1 <= first_minute <= 60:
            raise ValueError("min_minute must be an integer between 1 and 60.")
        if (exclude_minute is not None or min_minute is not None) and first_minute >= minute_limit:
            raise ValueError("min_minute must be lower than exclude_minute.")
        with self.connection() as conn:
            conn.execute(
                """UPDATE bot_settings SET buy_steps_x100=?,
                   min_sell_price_cents_x100=?,stake_mode=?,stake_amount_usdc=?,
                   exclude_minute=?,min_minute=?,updated_at_utc=? WHERE id=1""",
                (json.dumps(steps), min_sell_x100, mode, amount, minute_limit, first_minute, updated_at_utc),
            )
            if minute_limit != current["exclude_minute"]:
                self._apply_exclude_minute(conn, minute_limit, updated_at_utc)
            detail = {
                "buy_steps_x100": list(steps),
                "min_sell_price_cents_x100": min_sell_x100,
                "min_sell_price_cents_exact": f"{min_sell_x100 // 100}.{min_sell_x100 % 100:02d}",
                "stake_mode": mode,
                "stake_amount_usdc": amount,
                "exclude_minute": minute_limit,
                "min_minute": first_minute,
            }
            conn.execute(
                "INSERT INTO audit_log(event_type, detail, created_at_utc) VALUES (?,?,?)",
                ("bot_setting_updated", json.dumps(detail, separators=(",", ":")), updated_at_utc),
            )
        return {**detail, "updated_at_utc": updated_at_utc}

    @staticmethod
    def _apply_exclude_minute(conn: Any, minute_limit: int, now_utc: str) -> None:
        """Apply a new exclusion minute to the queue at once, in both directions.

        A lower minute drops eligible fixtures. A higher one brings back only those
        dropped for the minute alone, and only if they are eligible on their latest data.
        """
        rows = conn.execute(
            """SELECT s.source_match_id,s.payload_json,e.state,e.reason,e.goal_detected_at_utc
               FROM selected_matches s JOIN match_eligibility e ON e.source_match_id=s.source_match_id
               WHERE e.state='eligible' OR (e.state='disqualified' AND e.reason='minute_limit_exceeded')"""
        ).fetchall()
        for row in rows:
            previous = dict(row) if row["state"] == "eligible" else None
            result = advance_eligibility(
                json.loads(row["payload_json"]), previous, now_utc, max_match_minute=minute_limit,
            )
            if previous is None and result["state"] != "eligible":
                continue
            if previous is not None and result.get("reason") != "minute_limit_exceeded":
                continue
            conn.execute(
                """UPDATE match_eligibility SET state=?,reason=?,goal_detected_at_utc=?,updated_at_utc=?
                   WHERE source_match_id=?""",
                (result["state"], result.get("reason"), result.get("goal_detected_at_utc"),
                 now_utc, row["source_match_id"]),
            )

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
            "lambda_total": payload.get("lambda_total"),
            "action": payload.get("action"),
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
            open_bets = conn.execute(
                """SELECT p.id, p.source_match_id, p.status, p.match_name, p.market, p.average_entry_price,
                          p.filled_shares, p.invested, p.entry_minute, p.bot_id, b.name AS bot
                   FROM positions p LEFT JOIN bots b ON b.id=p.bot_id
                   WHERE p.status IN ('pending_entry','open','partially_filled','closing')
                   ORDER BY b.place, p.updated_at_utc DESC"""
            ).fetchall()
            operations = conn.execute(
                """SELECT match_name, description, type, status, amount, net_profit, timestamp_utc,
                          external_id,
                          (SELECT f.fee FROM order_fills f WHERE operations.external_id LIKE 'live-fill:%'
                             AND f.exchange_fill_id=substr(operations.external_id,11)) AS fee
                   FROM operations ORDER BY timestamp_utc DESC LIMIT ?""", (OPERATIONS_SHOWN,)
            ).fetchall()
            bets = {row["external_id"]: self._operation_position(conn, row["external_id"]) for row in operations}
            known_bets = {bet for bet in bets.values() if bet}
            bet_bots = {bet: self._bot_name(conn, bet) for bet in known_bets}  # None = before the bots existed
            bet_teams = {bet: teams for bet in known_bets if (teams := self._bet_teams(conn, bet))}
            profits = {row["external_id"]: self._live_operation_profit(conn, row) for row in operations}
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
            "aloha_api": "waiting",   # Becomes connected only after the first authenticated batch is accepted.
            "telegram": "not_configured",
        }
        for name, default_status in defaults.items():
            row = checks.get(name)
            services[name] = {
                "status": row["status"] if row else default_status,
                "checked_at_utc": row["checked_at_utc"] if row else None,
            }
        sqlite_row = checks.get("sqlite")
        services["sqlite"] = {
            "status": sqlite_row["status"] if sqlite_row else "connected",
            "checked_at_utc": sqlite_row["checked_at_utc"] if sqlite_row else None,
        }
        selected = [
            self._dashboard_match(
                json.loads(row["payload_json"]), row["selection_order"],
                row["eligibility_state"], row["eligibility_reason"], row["goal_detected_at_utc"],
            )
            for row in match_rows
        ]
        finished_statuses = ("ft", "aet", "pen", "full_time", "finished", "cancelled", "canceled", "abandoned")
        finished_shorts = ("FT", "AET", "PEN", "CANC", "ABD", "AWD", "WO")
        bet_ids = {str(row["source_match_id"]) for row in open_bets}
        bet_matches = []  # the matches with a bet or a BUY order, one per bot: never among those to choose from
        for row in open_bets:
            match = next((item for item in selected if str(item.get("source_match_id")) == str(row["source_match_id"])), None)
            filled = float(row["filled_shares"] or 0) > 0 and row["average_entry_price"] is not None
            bet_matches.append({
                # A match taken off the list by hand keeps at least its name on the screen.
                **(match or {"source_match_id": row["source_match_id"], "home": {"name": str(row["match_name"]).split(" vs ")[0]},
                             "away": {"name": str(row["match_name"]).split(" vs ")[-1]}, "status": "unknown"}),
                "listed": match is not None, "position_id": row["id"], "bot_id": row["bot_id"], "bot": row["bot"],
                "bought_cents": round(float(row["average_entry_price"]) * 100, 2) if filled else None})
        active_position = {key: open_bets[0][key] for key in open_bets[0].keys()} if open_bets else None  # the old page
        if active_position:
            first = bet_matches[0]
            active_position.update({
                "home_team": first.get("home"), "away_team": first.get("away"), "red_cards": first.get("red_cards"),
                "score": first.get("score"), "minute": first.get("minute"), "status_short": first.get("status_short")})
        visible = [
            match for match in selected
            if str(match.get("source_match_id")) not in bet_ids
            and match.get("eligibility_state") != "disqualified"
            and str(match.get("status", "")).lower().replace("-", "_") not in finished_statuses
            and str(match.get("status_short", "")).upper() not in finished_shorts
            and within_selection_window(match)
        ]
        visible.sort(key=entry_rank)  # the order in which the bot looks at them
        next_match = visible[0] if visible else None
        return {
            "bot": {"state": bot["state"], "can_start": False,
                    "can_stop": False, "message": bot["message"]},
            "capital": {"currency": capital["currency"], "available": capital["available"],
                        "locked": capital["locked"], "net_profit": capital["net_profit"]},
            "active_position": active_position,
            "bet_matches": bet_matches,
            "next_match": next_match,
            "selected_matches": visible,
            "operations": [
                {"match_name": row["match_name"], "description": row["description"], "type": row["type"],
                 "bot": bet_bots.get(bets[row["external_id"]]), "bet": bets[row["external_id"]], "status": row["status"], "amount": row["amount"],
                 "net_profit": row["net_profit"] if profits.get(row["external_id"]) is None
                 else profits[row["external_id"]],
                 "fee": row["fee"] if Decimal(row["fee"] or "0") > 0 else None,
                 "timestamp_utc": row["timestamp_utc"]} for row in operations
            ],
            "bet_teams": bet_teams,
            "connectivity": services,
            "bot_settings": self.get_bot_settings(),
        }

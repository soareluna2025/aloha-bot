"""The correction script on a copy of the real purchases of 29-30 December 2026. No network."""
from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import sqlite3
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from backend.app.db import Database

SPEC = importlib.util.spec_from_file_location(
    "fix_old_results", Path(__file__).resolve().parents[2] / "scripts" / "fix-old-results.py")
fix = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fix)

AT = "2026-12-29T20:21:05Z"
# id, match, shares, price, fee as saved, post_only, result
REAL = ((fix.LOST_POSITION, "Watford vs Wolves", "49.57", "0.85", "0.00000", False, "gone"),
        ("norwich", "Norwich vs Charlton", "42.94", "0.88", "0.00000", False, "sold"),
        ("ironi", "Ironi Kiryat Shmona vs Hapoel Katamon", "34.56", "0.86", "0.00000", False, "sold"),
        ("palace", "Crystal Palace vs Bournemouth", "27.76", "0.93", "0.00000", False, "sold"),
        ("johnstone", "ST Johnstone vs Heart Of Midlothian", "37.77", "0.712", "0.00000", False, "lost"),
        ("stockport", "Stockport County vs Huddersfield", "38.82", "0.89", "0", True, "sold"))
RULE = {"supported": True, "rate": "0.05", "exponent": "1", "taker_only": True}


class FixOldResultsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "bot.sqlite3"
        self.db = Database(self.path)
        self.db.initialize()
        for key, name, shares, price, fee, post_only, result in REAL:
            with self.db.connection() as conn:
                conn.execute("INSERT INTO positions(id,source_match_id,match_name,market,status,created_at_utc,updated_at_utc) "
                             "VALUES(?,?,?,'m','pending_entry',?,?)", (key, key, name, AT, AT))
                conn.execute("INSERT INTO live_position_metadata(position_id,source_match_id,market_id,condition_id,asset_id,updated_at_utc) "
                             "VALUES(?,?,?,'c','a',?)", (key, key, "market-" + key, AT))
            self.trade(key, "BUY", shares, price, fee, post_only)
            if result == "sold":
                self.trade(key, "SELL", shares, "0.99", "0", False)
            elif result == "lost":
                self.db.mark_live_position_lost(key, AT)
            else:
                self.db.align_live_position_shares(key, Decimal("0"), "2026-12-30T01:06:23Z")
        self.db.save_monitor_state("health_monitor", {"incidents": {}, "balance": {
            "wallet": "50", "booked": str(self.db.booked_cash_total())}})
        self.markets = {"market-" + fix.LOST_POSITION: {"fee": RULE, "resolved": True, "yes": "0"}}

    def trade(self, key, side, shares, price, fee, post_only):
        order = f"{key}-{side}"
        with self.db.connection() as conn:
            conn.execute("INSERT INTO orders(id,idempotency_key,position_id,market,side,status,created_at_utc,updated_at_utc) "
                         "VALUES(?,?,?,'m',?,'submitted',?,?)", (order, order, key, side, AT, AT))
            conn.execute("INSERT INTO live_order_metadata(order_id,request_json,updated_at_utc) VALUES(?,?,?)",
                         (order, json.dumps({"post_only": post_only}), AT))
        self.db.record_live_order_fills(order, [{"trade_id": "t-" + order, "side": side, "shares": shares, "price": price,
                                                 "fee": fee, "filled_at_utc": AT}], AT, terminal_status="filled")

    def run_script(self, *arguments):
        facts = lambda market_id: self.markets.get(market_id) or {"fee": RULE, "resolved": True, "yes": "1"}
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = fix.main(["--baza", str(self.path), *arguments], facts=facts)
        return code, output.getvalue()

    def content(self):
        with contextlib.closing(sqlite3.connect(self.path)) as conn:
            return hashlib.sha256("\n".join(conn.iterdump()).encode()).hexdigest()

    def one(self, query, *values):
        with self.db.connection() as conn:
            return conn.execute(query, values).fetchone()[0]

    def backups(self):
        return list(self.path.parent.glob("*inainte-de-corectie*"))

    def test_by_default_it_only_shows(self):
        before = self.content()
        code, text = self.run_script()
        self.assertEqual(code, 0)
        self.assertIn("PIERDUT  Watford vs Wolves: 49.57 shares", text)
        for fee in ("0.22672", "0.31601", "0.20805", "0.09036", "0.38725", "Total comisioane: 1.23 $"):
            self.assertIn(fee, text)
        self.assertNotIn("Stockport", text)   # it rested in the market: no fee
        self.assertEqual((self.content(), self.backups()), (before, []))

    def test_aplica_makes_a_backup_and_writes_once(self):
        before, booked = self.content(), self.db.booked_cash_total()
        code, text = self.run_script("--aplica")
        self.assertEqual(code, 0, text)
        with contextlib.closing(sqlite3.connect(self.backups()[0])) as conn:
            self.assertEqual(hashlib.sha256("\n".join(conn.iterdump()).encode()).hexdigest(), before)
        lost = fix.LOST_POSITION
        self.assertEqual(self.one("SELECT redeem_status FROM live_position_metadata WHERE position_id=?", lost), "lost")
        self.assertEqual(self.one("SELECT filled_shares FROM positions WHERE id=?", lost), "49.57")
        self.assertEqual(self.one("SELECT closed_at_utc FROM positions WHERE id=?", lost), "2026-12-30T01:06:23Z")
        self.assertEqual(Decimal(self.one("SELECT invested FROM positions WHERE id=?", lost)), Decimal("42.45051"))
        with self.db.connection() as conn:
            loss = conn.execute("SELECT * FROM operations WHERE external_id=?", ("live-lost:" + lost,)).fetchone()
            self.assertEqual(self.db._live_operation_profit(conn, loss), "-42.45")
        self.assertEqual(booked - self.db.booked_cash_total(), Decimal("1.22839"))
        base = self.db.get_monitor_state("health_monitor")["balance"]   # no false "SOLD SCHIMBAT" afterwards
        self.assertEqual((base["wallet"], Decimal(base["booked"])), ("50", self.db.booked_cash_total()))
        after = self.content()
        self.assertIn("Nimic de corectat", self.run_script("--aplica")[1])
        self.assertEqual(self.content(), after)

    def test_nothing_is_written_while_the_bot_works(self):
        with self.db.connection() as conn:
            conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
        before = self.content()
        code, text = self.run_script("--aplica")
        self.assertEqual((code, self.content(), self.backups()), (1, before, []))
        self.assertIn("STOP", text)

    def test_what_polymarket_does_not_confirm_stays_untouched(self):
        self.markets["market-" + fix.LOST_POSITION] = {"fee": {"supported": False}, "resolved": True, "yes": "0.5"}
        code, text = self.run_script("--aplica")
        self.assertEqual(code, 0)
        self.assertIn("NEATINS  Watford vs Wolves: Polymarket nu confirmă pierderea", text)
        self.assertEqual(self.one("SELECT redeem_status FROM live_position_metadata WHERE position_id=?", fix.LOST_POSITION), "not_started")
        self.assertEqual(self.one("SELECT fee FROM order_fills WHERE order_id=?", fix.LOST_POSITION + "-BUY"), "0.00000")

    def test_a_failure_in_the_middle_writes_nothing(self):
        with self.db.connection() as conn:   # the ledger row is already there: the insert fails
            conn.execute("INSERT INTO capital_ledger(event_type,amount,external_ref,created_at_utc) VALUES('fee','-1','live-fill-fee:t-johnstone-BUY',?)", (AT,))
        before = self.content()
        with self.assertRaises(sqlite3.IntegrityError):
            self.run_script("--aplica")
        self.assertEqual(self.content(), before)


if __name__ == "__main__":
    unittest.main()

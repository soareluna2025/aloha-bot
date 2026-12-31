import tempfile
import unittest
from pathlib import Path

from backend.app.db import Database
from backend.tests.boti import ready

STAMP = "2026-12-22T12:00:00Z"


class HistoryProfitTests(unittest.TestCase):
    def _bought(self, db):
        ready(db)
        with db.connection() as conn:
            conn.execute("UPDATE live_engine_control SET state='running' WHERE id=1")
            conn.execute(
                """INSERT INTO selected_matches
                   (source_match_id,selection_order,payload_json,source_updated_at_utc,received_at_utc)
                   VALUES ('1',1,'{"source_match_id":"1"}',?,?)""", (STAMP, STAMP))
            conn.execute(
                "INSERT INTO match_eligibility (source_match_id,state,updated_at_utc) VALUES ('1','eligible',?)",
                (STAMP,))
        intent = db.prepare_live_buy_intent(
            bot_id="A", idempotency_key="live-buy:history", source_match_id="1", match_name="A vs B",
            market="Over 0.5 Goals YES", market_id="m", condition_id="c", asset_id="a",
            match_payload={"source_match_id": "1"}, request={"side": "BUY"}, now_utc=STAMP,
        )
        db.mark_live_order_submission(
            intent["order_id"], status="submitted", exchange_order_id="x",
            response={"accepted": True}, submitted_at_utc=STAMP,
        )
        db.record_live_order_fills(
            intent["order_id"],
            [{"trade_id": "b1", "side": "BUY", "shares": "10", "price": "0.8", "fee": "0",
              "filled_at_utc": STAMP}], STAMP,
        )
        return db.live_open_positions()[0]["id"]

    def test_a_bet_keeps_its_teams_after_the_match_is_gone(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Database(Path(folder) / "t.sqlite3")
            db.initialize()
            position_id = self._bought(db)
            self.assertEqual(db.dashboard()["bet_teams"], {})  # no teams known: the page uses the name of the match
            for payload, teams in (
                ('{"home_team":{"name":"A","logo":"https://x.test/a.png"},"away_team":{"name":"B"}}',
                 {position_id: {"home": {"name": "A", "logo": "https://x.test/a.png"}, "away": {"name": "B", "logo": None}}}),
                ('{"home":"A","away":"B"}', {position_id: {"home": {"name": "A", "logo": None}, "away": {"name": "B", "logo": None}}}),
                ("nu e json", {}), ("[]", {}),
            ):
                with db.connection() as conn:
                    conn.execute("UPDATE live_position_metadata SET match_payload_json=?", (payload,))
                    conn.execute("DELETE FROM selected_matches")
                self.assertEqual(db.dashboard()["bet_teams"], teams)

    def test_lost_position_shows_the_money_lost(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Database(Path(folder) / "t.sqlite3")
            db.initialize()
            position_id = self._bought(db)
            db.mark_live_position_lost(position_id, "2026-12-22T14:00:00Z")
            results = {row["type"]: row["net_profit"] for row in db.dashboard()["operations"]}
        self.assertEqual(results["LOST"], "-8.00")
        self.assertIsNone(results["BUY"])


    def test_the_fee_of_an_operation_is_given_only_when_there_is_one(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Database(Path(folder) / "t.sqlite3")
            db.initialize()
            position_id = self._bought(db)
            sell = db.prepare_live_sell_intent(
                idempotency_key="live-sell:history", position_id=position_id, now_utc=STAMP,
                request={"side": "SELL", "asset_id": "a", "size": "10"})
            db.mark_live_order_submission(
                sell["order_id"], status="submitted", exchange_order_id="y",
                response={"accepted": True}, submitted_at_utc=STAMP)
            db.record_live_order_fills(
                sell["order_id"],
                [{"trade_id": "s1", "side": "SELL", "shares": "10", "price": "0.9", "fee": "0.02",
                  "filled_at_utc": "2026-12-22T13:00:00Z"}], "2026-12-22T13:00:00Z")
            rows = {row["type"]: row for row in db.dashboard()["operations"]}
        self.assertEqual({row["bet"] for row in rows.values()}, {position_id})
        self.assertIsNone(rows["BUY"]["fee"])
        self.assertEqual((rows["SELL"]["fee"], rows["SELL"]["net_profit"]), ("0.02", "0.98"))


if __name__ == "__main__":
    unittest.main()

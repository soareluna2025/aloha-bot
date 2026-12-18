import unittest

from backend.app.bot_control import bot_dashboard_status, polymarket_account_readiness


def ready_account():
    return {
        "connector_enabled": True,
        "identity": {
            "signer_address": "0x" + "1" * 40,
            "wallet_type": "deposit_wallet",
            "identity_status": "verified",
        },
        "connection": {"status": "connected", "authenticated": True},
        "authentication": {"clob_credentials": "configured", "session_key": "active"},
        "account_data": {
            "balance": {"status": "synced", "asset": "pUSD", "total": "100", "available": "90", "allowance": "90"},
            "positions": {"status": "synced", "count": 0, "items": []},
            "open_orders": {"status": "synced", "count": 0, "items": []},
            "activity": {"status": "synced", "count": 0, "items": []},
        },
        "permissions": {
            "read_account": True, "read_balance": True, "read_positions": True,
            "read_orders": True, "read_activity": True, "place_orders": True,
            "cancel_orders": True,
        },
        "safety": {"real_order_execution_enabled": True, "fund_transfers_enabled": False},
    }


class PolymarketReadinessTests(unittest.TestCase):
    def test_owner_signer_deposit_wallet_does_not_require_session_key(self):
        account = ready_account()
        account["authentication"]["session_key"] = "not_required"
        ready, blockers = polymarket_account_readiness(account)
        self.assertTrue(ready)
        self.assertEqual(blockers, [])

    def test_non_deposit_wallet_type_blocks_start(self):
        account = ready_account()
        account["identity"]["wallet_type"] = "POLY_PROXY"
        ready, blockers = polymarket_account_readiness(account)
        self.assertFalse(ready)
        self.assertIn("polymarket_identity_unverified", blockers)

    def test_scaffold_account_is_not_ready(self):
        ready, blockers = polymarket_account_readiness({
            "connector_enabled": False,
            "connection": {"status": "not_connected", "authenticated": False},
            "account_data": {},
            "permissions": {},
            "safety": {"real_order_execution_enabled": False, "fund_transfers_enabled": False},
        })
        self.assertFalse(ready)
        self.assertIn("polymarket_connector_disabled", blockers)
        self.assertIn("polymarket_not_authenticated", blockers)
        self.assertIn("real_order_execution_not_enabled", blockers)

    def test_fully_connected_account_passes_account_gate(self):
        ready, blockers = polymarket_account_readiness(ready_account())
        self.assertTrue(ready)
        self.assertEqual(blockers, [])

    def test_unverified_allowance_or_transfer_permission_blocks_start(self):
        account = ready_account()
        account["account_data"]["balance"]["allowance"] = None
        account["safety"]["fund_transfers_enabled"] = True
        ready, blockers = polymarket_account_readiness(account)
        self.assertFalse(ready)
        self.assertIn("polymarket_allowance_unverified", blockers)
        self.assertIn("fund_transfers_must_remain_disabled", blockers)

    def test_zero_available_balance_blocks_start(self):
        account = ready_account()
        account["account_data"]["balance"]["available"] = "0"
        ready, blockers = polymarket_account_readiness(account)
        self.assertFalse(ready)
        self.assertIn("polymarket_available_balance_empty", blockers)

    def test_invalid_signer_address_blocks_start(self):
        account = ready_account()
        account["identity"]["signer_address"] = "0xc9a3...741c"
        ready, blockers = polymarket_account_readiness(account)
        self.assertFalse(ready)
        self.assertIn("polymarket_identity_unverified", blockers)

    def test_pending_entry_is_kept_active_for_stop_and_dashboard(self):
        class FakeDatabase:
            def connection(self):
                from contextlib import contextmanager
                import sqlite3

                @contextmanager
                def connect():
                    conn = sqlite3.connect(":memory:")
                    conn.row_factory = sqlite3.Row
                    conn.execute("CREATE TABLE live_engine_control (id INTEGER, state TEXT, message TEXT)")
                    conn.execute("INSERT INTO live_engine_control VALUES (1, 'running', 'LIVE')")
                    conn.execute("CREATE TABLE positions (id TEXT, status TEXT)")
                    conn.execute("INSERT INTO positions VALUES ('pos-1', 'pending_entry')")
                    conn.execute("CREATE TABLE live_position_metadata (position_id TEXT)")
                    conn.execute("INSERT INTO live_position_metadata VALUES ('pos-1')")
                    try:
                        yield conn
                    finally:
                        conn.close()
                return connect()

        status = bot_dashboard_status(FakeDatabase(), ready_account(), engine_available=True)
        self.assertTrue(status["position_open"])
        self.assertTrue(status["can_stop"])

    def test_stopped_live_position_can_resume_without_free_collateral(self):
        class FakeDatabase:
            def connection(self):
                from contextlib import contextmanager
                import sqlite3

                @contextmanager
                def connect():
                    conn = sqlite3.connect(":memory:")
                    conn.row_factory = sqlite3.Row
                    conn.execute("CREATE TABLE live_engine_control (id INTEGER, state TEXT, message TEXT)")
                    conn.execute("INSERT INTO live_engine_control VALUES (1, 'stopped', 'Stopped')")
                    conn.execute("CREATE TABLE positions (id TEXT, status TEXT)")
                    conn.execute("CREATE TABLE live_position_metadata (position_id TEXT)")
                    conn.execute("INSERT INTO positions VALUES ('pos-1', 'pending_entry')")
                    conn.execute("INSERT INTO live_position_metadata VALUES ('pos-1')")
                    try:
                        yield conn
                    finally:
                        conn.close()
                return connect()

        account = ready_account()
        account["account_data"]["balance"]["total"] = "0"
        account["account_data"]["balance"]["available"] = "0"
        account["account_data"]["balance"]["allowance"] = None
        status = bot_dashboard_status(FakeDatabase(), account, engine_available=True)
        self.assertTrue(status["account_ready"])
        self.assertTrue(status["position_open"])
        self.assertTrue(status["can_start"])
        self.assertFalse(status["can_stop"])

    def test_paper_position_does_not_allow_live_start_without_collateral(self):
        class FakeDatabase:
            def connection(self):
                from contextlib import contextmanager
                import sqlite3

                @contextmanager
                def connect():
                    conn = sqlite3.connect(":memory:")
                    conn.row_factory = sqlite3.Row
                    conn.execute("CREATE TABLE live_engine_control (id INTEGER, state TEXT, message TEXT)")
                    conn.execute("INSERT INTO live_engine_control VALUES (1, 'stopped', 'Stopped')")
                    conn.execute("CREATE TABLE positions (id TEXT, status TEXT)")
                    conn.execute("INSERT INTO positions VALUES ('paper-1', 'open')")
                    conn.execute("CREATE TABLE live_position_metadata (position_id TEXT)")
                    try:
                        yield conn
                    finally:
                        conn.close()
                return connect()

        account = ready_account()
        account["account_data"]["balance"]["total"] = "0"
        account["account_data"]["balance"]["available"] = "0"
        account["account_data"]["balance"]["allowance"] = None
        status = bot_dashboard_status(FakeDatabase(), account, engine_available=True)
        self.assertFalse(status["account_ready"])
        self.assertFalse(status["can_start"])
        self.assertFalse(status["position_open"])

    def test_missing_live_control_row_disables_start(self):
        class FakeDatabase:
            def connection(self):
                from contextlib import contextmanager
                import sqlite3

                @contextmanager
                def connect():
                    conn = sqlite3.connect(":memory:")
                    conn.row_factory = sqlite3.Row
                    conn.execute("CREATE TABLE live_engine_control (id INTEGER, state TEXT, message TEXT)")
                    conn.execute("CREATE TABLE positions (id TEXT, status TEXT)")
                    conn.execute("CREATE TABLE live_position_metadata (position_id TEXT)")
                    try:
                        yield conn
                    finally:
                        conn.close()
                return connect()

        status = bot_dashboard_status(FakeDatabase(), ready_account(), engine_available=True)
        self.assertFalse(status["can_start"])
        self.assertIn("live_engine_control_missing", status["start_blockers"])

    def test_start_requires_integrated_engine_and_explicit_live_state(self):
        class FakeDatabase:
            def connection(self):
                from contextlib import contextmanager
                import sqlite3

                @contextmanager
                def connect():
                    conn = sqlite3.connect(":memory:")
                    conn.row_factory = sqlite3.Row
                    conn.execute("CREATE TABLE live_engine_control (id INTEGER, state TEXT, message TEXT)")
                    conn.execute("INSERT INTO live_engine_control VALUES (1, 'stopped', 'Oprit')")
                    conn.execute("CREATE TABLE positions (id TEXT, status TEXT)")
                    conn.execute("CREATE TABLE live_position_metadata (position_id TEXT)")
                    try:
                        yield conn
                    finally:
                        conn.close()
                return connect()

        database = FakeDatabase()
        status = bot_dashboard_status(database, ready_account(), engine_available=False)
        self.assertFalse(status["can_start"])
        self.assertIn("trading_engine_not_implemented", status["start_blockers"])
        self.assertTrue(status["account_ready"])
        enabled = bot_dashboard_status(database, ready_account(), engine_available=True)
        self.assertTrue(enabled["can_start"])
        self.assertEqual(enabled["state"], "stopped")


if __name__ == "__main__":
    unittest.main()

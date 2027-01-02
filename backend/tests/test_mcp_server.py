"""The read-only MCP server: authentication, protocol, limits, secrecy and that it cannot write."""
import hashlib
import importlib.util
import json
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from backend.app import bots
from backend.app.db import Database
from backend.tests.boti import ready

SPEC = importlib.util.spec_from_file_location("aloha_mcp", Path(__file__).resolve().parents[2] / "mcp" / "aloha_mcp.py")
mcp = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mcp)
TOKEN = "test-token-for-the-mcp-server"


class McpServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Database(Path(self.tmp.name) / "a.sqlite3")
        self.db.initialize()
        for item in (patch.object(mcp, "DB", str(self.db.path)), patch.object(mcp, "HEALTH", "http://127.0.0.1:9/"),
                     patch.object(mcp, "TOKEN_SHA256", hashlib.sha256(TOKEN.encode()).hexdigest()),
                     patch.object(mcp.Handler, "log_message", lambda *_: None)):
            item.start()
            self.addCleanup(item.stop)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), mcp.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def post(self, body, token=TOKEN, path="/mcp", raw=None):
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.server.server_address[1]}{path}", data=raw if raw is not None else json.dumps(body).encode(),
            headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + token} if token is not None else {})})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                data = response.read()
                return response.status, json.loads(data) if data else None
        except urllib.error.HTTPError as exc:
            exc.close()
            return exc.code, None

    def rpc(self, method, **params):
        return self.post({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})[1]

    def tool(self, name, **arguments):
        return self.rpc("tools/call", name=name, arguments=arguments)

    def test_the_bots_their_money_and_what_nobody_has(self):
        ready(self.db, "A", "B", amount="20")
        with self.db.connection() as conn:
            conn.execute("INSERT INTO monitor_state(name,state_json) VALUES('health_monitor',?)",
                         (json.dumps({"balance": {"wallet": "35", "booked": "0"},
                                      "money": {"base": "35", "held": "0", "why": None, "short": True}}),))
        seen = json.loads(self.tool("overview")["result"]["content"][0]["text"])
        self.assertEqual([(item["name"], item["enabled"], item["free_usdc"]) for item in seen["bots"]],
                         [("Bot A", True, "20"), ("Bot B", True, "20"), ("Bot C", False, "0")])
        self.assertEqual(seen["unallocated_usdc"], "-5")
        check = json.loads(self.tool("full_check")["result"]["content"][0]["text"])
        self.assertIn("contul nu acoperă banii boților: lipsesc 5", check["problems"])

    def test_the_program_of_each_bot(self):
        bots.set_program(self.db, "A", "16:00", "19:00", 3, True, "2027-01-01T10:00:00Z")
        seen = json.loads(self.tool("overview")["result"]["content"][0]["text"])
        self.assertEqual(seen["bots"][0]["program"], {
            "from": "16:00", "to": "19:00", "stop_after_wins": 3, "wins": 0, "waits_until_utc": "2027-01-01T15:00:00Z",
            "stops_at_utc": "2027-01-01T18:00:00Z", "stopped_why": None})
        self.assertNotIn("stake_mode", seen["settings"][0])

    def test_nothing_is_answered_without_the_token(self):
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        for token in (None, "", "wrong", TOKEN + "x"):
            self.assertEqual(self.post(body, token)[0], 401)
        with patch.object(mcp, "TOKEN_SHA256", ""):
            self.assertEqual(self.post(body, "")[0], 401)
            self.assertEqual(self.post(body)[0], 401)

    def test_the_handshake(self):
        self.assertEqual(self.rpc("initialize", protocolVersion="2025-06-18")["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(self.rpc("initialize", protocolVersion="1999")["result"]["protocolVersion"], mcp.PROTOCOLS[0])
        self.assertEqual(self.post({"jsonrpc": "2.0", "method": "notifications/initialized"}), (202, None))
        tools = self.rpc("tools/list")["result"]["tools"]
        self.assertEqual({item["name"] for item in tools}, set(mcp.TOOLS))
        self.assertTrue(all(item["annotations"]["readOnlyHint"] for item in tools))
        self.assertEqual(self.rpc("resources/list")["error"]["code"], -32601)

    def test_malformed_requests(self):
        self.assertEqual(self.post(None, raw=b"{")[0], 400)
        self.assertEqual(self.post(None, raw=b"x" * 70000)[0], 413)
        self.assertEqual(self.post({}, path="/other")[0], 404)
        self.assertEqual(self.post([1, "x"])[1][0]["error"]["code"], -32600)
        self.assertEqual(self.tool("shell")["error"]["code"], -32602)

    def test_every_tool_answers_on_an_empty_database(self):
        for name in mcp.TOOLS:
            result = self.tool(name)["result"]
            self.assertFalse(result["isError"], (name, result))
            json.loads(result["content"][0]["text"])

    def test_arguments_are_checked(self):
        for name, arguments in (("orders", {"limit": 0}), ("orders", {"limit": 10 ** 6}), ("orders", {"limit": "5"}),
                                ("orders", {"limit": True}), ("logs", {"service": "ssh"}), ("logs", {"service": "--file=/etc/shadow"}),
                                ("logs", {"minutes": "1; id"}), ("overview", {"path": "/etc"})):
            self.assertTrue(self.tool(name, **arguments)["result"]["isError"], (name, arguments))

    def test_the_database_cannot_be_changed(self):
        with mcp.database() as conn:
            with self.assertRaises(sqlite3.Error):
                conn.execute("UPDATE live_engine_control SET state='stopped'")

    def test_secrets_are_hidden(self):
        secret = "0x" + "ab" * 32
        self.db.enqueue_telegram_notification("live-stop:v1:x", f"bot123456789:AAabcdefghijklmnopqrstuvwxyz12345 {secret} "
                                              "Bearer abc.def password=hunter2", "2026-12-24T20:00:00Z")
        text = json.dumps(self.tool("messages"))
        for value in ("AAabcdefghijklmnopqrstuvwxyz12345", "ab" * 32, "abc.def", "hunter2"):
            self.assertNotIn(value, text)

    def test_the_check_finds_a_stuck_redemption(self):
        with self.db.connection() as conn:
            conn.execute("""INSERT INTO positions(id,match_name,market,status,created_at_utc,updated_at_utc)
                            VALUES('p','A vs B','m','open','2026-12-24T20:00:00Z','2026-12-24T20:00:00Z')""")
            conn.execute("""INSERT INTO live_position_metadata(position_id,source_match_id,market_id,condition_id,asset_id,
                            redeem_status,updated_at_utc) VALUES('p','1','m','c','a','reconciliation_required','x')""")
        report = json.loads(self.tool("full_check")["result"]["content"][0]["text"])
        self.assertFalse(report["ok"])
        self.assertIn("încasare blocată", report["problems"][0])

    def test_the_check_is_not_ok_with_an_unrecorded_loss(self):
        """Watford vs Wolves, 30 December 2026: closed with 49.57 shares and no result."""
        with self.db.connection() as conn:
            conn.execute("""INSERT INTO positions(id,match_name,market,status,filled_shares,created_at_utc,updated_at_utc)
                            VALUES('p','Watford vs Wolves','m','closed','0','2026-12-29T20:21:03Z','2026-12-30T01:06:23Z')""")
            conn.execute("""INSERT INTO live_position_metadata(position_id,source_match_id,market_id,condition_id,asset_id,
                            updated_at_utc) VALUES('p','1','m','c','a','x')""")
            conn.execute("""INSERT INTO orders(id,idempotency_key,position_id,market,side,status,created_at_utc,updated_at_utc)
                            VALUES('o','k','p','m','BUY','filled','x','x')""")
            conn.execute("""INSERT INTO order_fills(id,order_id,exchange_fill_id,side,shares,price,filled_at_utc)
                            VALUES('f','o','t','BUY','49.57','0.85','x')""")
        check = lambda: json.loads(self.tool("full_check")["result"]["content"][0]["text"])
        self.assertEqual((check()["ok"], "49.57 shares" in check()["problems"][0]), (False, True))
        with self.db.connection() as conn:
            conn.execute("UPDATE live_position_metadata SET redeem_status='lost'")
        self.assertTrue(check()["ok"])
        with self.db.connection() as conn:   # shares gone, result unknown: still open and "de verificat"
            conn.execute("UPDATE live_position_metadata SET redeem_status='not_started'")
            conn.execute("UPDATE positions SET status='open',filled_shares='49.57'")
        self.assertTrue(check()["ok"])
        self.db.note_position_check("p", True, "2026-12-30T01:06:23Z")
        self.assertIn("de verificat", check()["problems"][0])
        self.db.note_position_check("p", False, "2026-12-30T01:10:23Z")
        self.assertTrue(check()["ok"])


if __name__ == "__main__":
    unittest.main()

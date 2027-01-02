"""Test helper: the real screen, API, alarm, withdrawal and MCP over an account that the test moves by hand."""
from __future__ import annotations

import importlib.util
import json
import os
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from backend.app import bots, main, withdrawal
from backend.app.health_monitor import HealthMonitor
from backend.tests import test_three_bots
from backend.tests.test_withdrawal import RECIPIENT, SETTINGS, Bridge

SPEC = importlib.util.spec_from_file_location("aloha_mcp_money", Path(__file__).resolve().parents[2] / "mcp" / "aloha_mcp.py")
mcp = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mcp)


class MoneyWorld(test_three_bots.World):
    def api(self):
        self.reading = None
        for change in (patch.object(main, "DB", self.db), patch.object(main.LIVE_ENGINE, "database", self.db),
                       patch.object(main, "BOTS_MONEY", bots.Account()), patch.object(mcp, "DB", str(self.path)),
                       patch.object(main.PAPER, "status", return_value={}),
                       patch.object(main, "polymarket_account_status", side_effect=lambda: self.reading),
                       patch.object(main, "utc_now", side_effect=lambda: self.now),
                       patch.dict(os.environ, {"ALOHABOT_API_TOKEN": "t", "ALOHABOT_WITHDRAW_ADDRESS_EXODUS": RECIPIENT})):
            change.start()
            self.addCleanup(change.stop)
        self.client = TestClient(main.app, headers={"Authorization": "Bearer t"})

    def look(self, seconds=60, positions="wallet", orders="wallet"):
        """A new reading of the account; the shares come from another source, which may be late or missing (None)."""
        self.now += timedelta(seconds=seconds)

        def block(items):
            return ({"status": "not_synced", "count": None, "items": []} if items is None
                    else {"status": "synced", "count": len(items), "items": items})
        self.reading = {
            "connection": {"status": "connected", "authenticated": True, "checked_at_utc": self.stamp()}, "safety": {},
            "account_data": {"balance": {"status": "synced", "total": float(self.sdk.cash)},
                             "positions": block(self.sdk.positions if positions == "wallet" else positions),
                             "open_orders": block(self.waiting() if orders == "wallet" else orders)}}
        return self.shown()

    def shown(self):
        return main.dashboard_snapshot()

    def restart(self):
        """A new process: nothing in memory."""
        main.BOTS_MONEY.__init__()

    def give(self, bot, amount, direction="give"):
        with patch.object(main, "_bots_answer", AsyncMock(return_value={})):
            return self.client.post(f"/api/v1/bots/{bot}/money", json={"direction": direction, "amount": str(amount)})

    def monitor(self):
        return HealthMonitor(
            self.db, money=main.BOTS_MONEY, account_status=lambda: self.reading,
            polymarket_status=lambda: {"status": "connected"}, prices_status=lambda: {"status": "connected"},
            stream_connected=lambda: True, engine_state=lambda: "running", clock=lambda: self.now.timestamp())

    def telegram_says(self, event):
        with self.db.connection() as conn:
            return [row[0] for row in conn.execute(
                "SELECT message FROM telegram_outbox WHERE event_id LIKE ? ORDER BY id", (f"%{event}%",))]

    async def withdraw(self, reserve="0"):
        """The automatic withdrawal is due now. Returns (what it says, what left)."""
        before = self.withdrawn()
        withdrawal.save(self.db, dict(SETTINGS, reserve_usdc=str(reserve), interval_hours=1), self.now - timedelta(hours=1))
        said = await withdrawal.run_once(self.db, self.sdk, self.now, lambda *_: None, bridge_api=Bridge(),
                                         money=main.BOTS_MONEY)
        return said, self.withdrawn() - before

    def mcp(self):
        """What the MCP server tells about the money."""
        with mcp.database() as conn:
            return mcp.unallocated(conn)

    def cash_of_bots(self):
        with self.db.connection() as conn:
            return bots.total_free(conn)

    async def book(self, engine, seconds=15, passes=2):
        with patch.object(engine, "_bots_in_turn", return_value=[]):
            await self.step(engine, seconds, passes=passes)


def number(value):
    return Decimal(str(value))


def pretty(data):
    return json.dumps(data["split"], ensure_ascii=False)

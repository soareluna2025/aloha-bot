#!/usr/bin/env python3
"""Read-only live smoke test for Gamma -> Over 0.5 -> CLOB REST -> market WS.

This script uses synthetic Aloha fixture records built from public Gamma soccer
events. It never contacts AlohaScan, reads account data, or places orders.
"""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import websockets

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_ROOT))

from backend.app.polymarket import MARKET_WS, PolymarketService
from backend.app.polymarket_discovery import _soccer_events, discover_soccer_market


class FixtureDatabase:
    def __init__(self) -> None:
        self.matches: list[dict[str, Any]] = []

    def selected_matches(self) -> list[dict[str, Any]]:
        return self.matches


async def probe_market_websocket(asset_id: str) -> str:
    async with websockets.connect(
        MARKET_WS,
        ping_interval=None,
        open_timeout=12,
        close_timeout=5,
        max_size=2**20,
    ) as socket:
        await socket.send(json.dumps({
            "assets_ids": [asset_id],
            "type": "market",
            "custom_feature_enabled": True,
        }))
        deadline = asyncio.get_running_loop().time() + 15
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise TimeoutError("No market event arrived within 15 seconds.")
            message = await asyncio.wait_for(socket.recv(), timeout=remaining)
            if message == "PING":
                await socket.send("PONG")
                continue
            if message == "PONG":
                continue
            try:
                payload = json.loads(message)
            except (TypeError, ValueError):
                continue
            for event in payload if isinstance(payload, list) else [payload]:
                if isinstance(event, dict):
                    event_type = str(event.get("event_type") or "")
                    if event_type in {"book", "best_bid_ask", "price_change"}:
                        return event_type


async def run() -> None:
    with tempfile.TemporaryDirectory(prefix="aloha-poly-live-") as directory:
        database = FixtureDatabase()
        service = PolymarketService(Path(directory) / "smoke.sqlite3", database)
        try:
            events = await _soccer_events(service)
            if not events:
                raise RuntimeError("Gamma returned no active/upcoming soccer events.")

            now_ms = datetime.now(timezone.utc).timestamp() * 1000
            samples: dict[str, dict[str, Any]] = {}
            attempts_by_protocol: dict[str, int] = {}

            for protocol in ("v2", "v1"):
                protocol_events = [
                    item for item in events
                    if item.get("version") == protocol
                    or protocol in (item.get("market_versions") or [])
                ]
                protocol_events.sort(key=lambda item: abs(item["timestamp_ms"] - now_ms))
                attempts = 0

                for event in protocol_events[:100]:
                    attempts += 1
                    kickoff = datetime.fromtimestamp(
                        event["timestamp_ms"] / 1000, timezone.utc
                    ).isoformat().replace("+00:00", "Z")
                    fixture = {
                        "source_match_id": f"live-smoke-{protocol}-{event['id']}",
                        "home_team": {"name": event["home"]},
                        "away_team": {"name": event["away"]},
                        "kickoff_utc": kickoff,
                        "source": {"fixture_id": event["id"]},
                    }
                    database.matches = [fixture]
                    result = await discover_soccer_market(service, fixture)
                    if result.get("status") != "matched" or result.get("protocol_version") != protocol:
                        continue

                    book = await service.fetch_book(result)
                    if (
                        not isinstance(book, dict)
                        or not isinstance(book.get("bids"), list)
                        or not isinstance(book.get("asks"), list)
                    ):
                        raise RuntimeError(f"CLOB /book returned an unexpected {protocol} response shape.")

                    asset_id = str(result["yes_asset_id"])
                    ws_event = await probe_market_websocket(asset_id)
                    history = await service.fetch_history(result, "1d")
                    if not isinstance(history, dict) or not isinstance(history.get("data"), list):
                        raise RuntimeError(f"Data API v2 returned an unexpected {protocol} history response.")

                    samples[protocol] = {
                        "event_slug": result.get("event_slug"),
                        "market_question": result.get("question"),
                        "yes_asset_id_present": bool(asset_id),
                        "condition_id_present": bool(result.get("condition_id")),
                        "clob_book": "PASS",
                        "best_ask": book.get("best_ask"),
                        "market_websocket_event": ws_event,
                        "data_api_history": f"PASS ({len(history['data'])} points)",
                    }
                    break

                attempts_by_protocol[protocol] = attempts

            missing = sorted({"v1", "v2"} - set(samples))
            if missing:
                raise RuntimeError(
                    "No live supported full-match Over 0.5 sample found for protocol(s): "
                    + ", ".join(missing)
                )

            print(json.dumps({
                "result": "PASS",
                "gamma_soccer_events": len(events),
                "gamma_market_versions": sorted({
                    version
                    for item in events for version in (item.get("market_versions") or [])
                }),
                "gamma_v2_events": sum(
                    1 for item in events
                    if item.get("version") == "v2" or "v2" in (item.get("market_versions") or [])
                ),
                "events_checked_by_protocol": attempts_by_protocol,
                "live_samples": samples,
                "order_execution": "disabled",
            }, ensure_ascii=False))
        finally:
            await service.close()

if __name__ == "__main__":
    asyncio.run(run())

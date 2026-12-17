#!/usr/bin/env python3
"""Read-only live end-to-end smoke: Aloha ingestion -> Gamma -> CLOB -> WS -> Data API -> dashboard.

The selected fixture records are synthetic test payloads derived from public Gamma
soccer events. The script uses an isolated temporary SQLite database, never contacts
AlohaScan, never accesses wallet/account APIs and never places orders.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_ROOT))

from backend.app.polymarket import PolymarketService
from backend.app.polymarket_discovery import _soccer_events, discover_soccer_market


class FixtureDatabase:
    def __init__(self) -> None:
        self.matches: list[dict[str, Any]] = []

    def selected_matches(self) -> list[dict[str, Any]]:
        return self.matches


def kickoff_iso(timestamp_ms: float) -> str:
    return datetime.fromtimestamp(timestamp_ms / 1000, timezone.utc).isoformat().replace("+00:00", "Z")


async def find_live_sample(
    service: PolymarketService,
    events: list[dict[str, Any]],
    protocol: str,
    fixture_id: int,
    excluded_slugs: set[str] | None = None,
) -> dict[str, Any]:
    now_ms = datetime.now(timezone.utc).timestamp() * 1000
    excluded = excluded_slugs or set()
    protocol_events = [
        item for item in events
        if (item.get("version") == protocol or protocol in (item.get("market_versions") or []))
        and item.get("slug") not in excluded
    ]
    protocol_events.sort(key=lambda item: abs(item["timestamp_ms"] - now_ms))
    checked = 0

    for event in protocol_events[:150]:
        checked += 1
        fixture = {
            "source_match_id": str(fixture_id),
            "home_team": {"name": event["home"]},
            "away_team": {"name": event["away"]},
            "kickoff_utc": kickoff_iso(event["timestamp_ms"]),
            "source": {"fixture_id": fixture_id},
        }
        service.database.matches = [fixture]
        result = await discover_soccer_market(service, fixture)
        if result.get("status") != "matched" or result.get("protocol_version") != protocol:
            continue
        book = await service.fetch_book(result)
        if not isinstance(book, dict) or book.get("best_ask") is None:
            continue
        return {
            "fixture_id": fixture_id,
            "fixture": fixture,
            "event": event,
            "discovery": result,
            "preflight_book": book,
            "events_checked": checked,
        }
    raise RuntimeError(f"No live matched {protocol.upper()} Over 0.5 YES market with a usable CLOB ask was found.")


async def wait_for_websocket_quotes(service: Any, source_ids: list[str], timeout: float = 25.0) -> dict[str, dict[str, Any]]:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        states = {source_id: service.get_match_state(source_id) for source_id in source_ids}
        if all(
            state
            and state.get("status") == "matched"
            and state.get("quote_valid") is True
            and state.get("quote_connection") == "websocket"
            and state.get("over_05_yes_best_ask_cents_exact") is not None
            for state in states.values()
        ):
            return states
        await asyncio.sleep(0.25)
    raise TimeoutError("Aloha-Bot did not establish valid WebSocket-backed quotes for every live fixture.")


async def run() -> None:
    with tempfile.TemporaryDirectory(prefix="aloha-bot-live-e2e-") as directory:
        os.environ["ALOHABOT_DB_PATH"] = str(Path(directory) / "aloha-bot.sqlite3")
        os.environ["ALOHABOT_ALOHA_INGEST_TOKEN"] = "live-smoke-test-token"
        os.environ["ALOHABOT_API_TOKEN"] = "live-smoke-dashboard-token"
        dashboard_headers = {"Authorization": "Bearer live-smoke-dashboard-token"}

        # Import after setting the temporary DB path so the application globals
        # bind only to this isolated test database.
        from backend.app import main as aloha_main

        probe_service = PolymarketService(Path(directory) / "probe.sqlite3", FixtureDatabase())
        ws_task = None
        try:
            events = await _soccer_events(probe_service)
            if not events:
                raise RuntimeError("Gamma returned no active/upcoming soccer events.")

            first_sample = await find_live_sample(probe_service, events, "v1", 990001)
            second_sample = await find_live_sample(
                probe_service, events, "v2", 990002,
                excluded_slugs={str(first_sample["event"]["slug"])},
            )
            samples = [first_sample, second_sample]

            aloha_main.DB.initialize()
            aloha_main.POLYMARKET.initialize()
            aloha_main.TELEGRAM.initialize()

            batch_time = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            payload_matches = []
            for sample in samples:
                fixture = sample["fixture"]
                payload_matches.append({
                    "source_match_id": fixture["source_match_id"],
                    "source": {"provider": "live-smoke", "fixture_id": sample["fixture_id"]},
                    "competition": {"id": 9900, "name": "Polymarket live integration smoke", "country": "Test"},
                    "home_team": fixture["home_team"],
                    "away_team": fixture["away_team"],
                    "kickoff_utc": fixture["kickoff_utc"],
                    "lambda_total": 2.37,
                    "status": "not_started",
                    "status_short": "NS",
                    "updated_at_utc": batch_time,
                })

            transport = httpx.ASGITransport(app=aloha_main.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://aloha-bot.test") as client:
                ingestion = await client.post(
                    "/api/v1/integration/aloha/matches",
                    headers={"Authorization": "Bearer live-smoke-test-token"},
                    json={
                        "schema_version": "1.0",
                        "generated_at_utc": batch_time,
                        "matches": payload_matches,
                    },
                )
                if ingestion.status_code != 200 or ingestion.json().get("inserted") != 2:
                    raise RuntimeError(f"Aloha ingestion endpoint failed: HTTP {ingestion.status_code} {ingestion.text}")

                refreshed = {}
                for sample in samples:
                    source_id = str(sample["fixture_id"])
                    response = await client.post(
                        f"/api/v1/polymarket/matches/{source_id}/refresh",
                        headers=dashboard_headers,
                    )
                    if response.status_code != 200:
                        raise RuntimeError(f"Polymarket refresh failed for {source_id}: {response.status_code} {response.text}")
                    state = response.json()
                    if state.get("status") != "matched" or state.get("protocol_version") != sample["discovery"]["protocol_version"]:
                        raise RuntimeError(f"Unexpected protocol/market association for {source_id}: {state}")
                    refreshed[source_id] = state

                # Start the application's own market WebSocket loop, not a
                # separate one-off probe, and require a WS book event to make
                # the dashboard quote valid.
                ws_task = asyncio.create_task(
                    aloha_main.POLYMARKET._websocket_loop(),
                    name="live-smoke-application-market-ws",
                )
                source_ids = [str(sample["fixture_id"]) for sample in samples]
                websocket_states = await wait_for_websocket_quotes(aloha_main.POLYMARKET, source_ids)

                histories = {}
                for source_id in source_ids:
                    response = await client.get(f"/api/v1/polymarket/matches/{source_id}/history?interval=1d")
                    if response.status_code != 200:
                        raise RuntimeError(f"Data API history failed for {source_id}: {response.status_code} {response.text}")
                    history = response.json().get("history")
                    if not isinstance(history, dict) or not isinstance(history.get("data"), list):
                        raise RuntimeError(f"Unexpected Data API history shape for {source_id}.")
                    histories[source_id] = len(history["data"])

                dashboard_response = await client.get(
                    "/api/v1/dashboard", headers=dashboard_headers,
                )
                if dashboard_response.status_code != 200:
                    raise RuntimeError(f"Dashboard failed: HTTP {dashboard_response.status_code}")
                dashboard = dashboard_response.json()
                dashboard_markets = {
                    str(item["source_match_id"]): item
                    for item in dashboard["polymarket"]["markets"]
                    if item and item.get("source_match_id") in source_ids
                }
                if set(dashboard_markets) != set(source_ids):
                    raise RuntimeError("Dashboard did not expose both ingested Polymarket matches.")
                for source_id in source_ids:
                    item = dashboard_markets[source_id]
                    if item.get("quote_valid") is not True or item.get("quote_connection") != "websocket":
                        raise RuntimeError(f"Dashboard quote is not WebSocket-valid for {source_id}.")
                status_response = await client.get("/api/v1/polymarket/status")
                if status_response.status_code != 200 or status_response.json().get("order_execution_enabled") is not False:
                    raise RuntimeError("Read-only trading safety gate is not active.")

                live_results = {}
                for sample in samples:
                    source_id = str(sample["fixture_id"])
                    state = websocket_states[source_id]
                    live_results[state["protocol_version"]] = {
                        "fixture": f'{sample["event"]["home"]} vs {sample["event"]["away"]}',
                        "market_question": state.get("question"),
                        "best_ask": state.get("book", {}).get("best_ask"),
                        "websocket_quote": state.get("quote_connection"),
                        "data_api_history_points": histories[source_id],
                        "dashboard_quote_valid": dashboard_markets[source_id]["quote_valid"],
                    }

                print(json.dumps({
                    "result": "PASS",
                    "flow": [
                        "authenticated Aloha ingestion",
                        "SQLite selected-match persistence",
                        "Gamma V1/V2 discovery and fixture correlation",
                        "CLOB YES order book",
                        "Aloha-Bot market WebSocket book events",
                        "Data API v2 price history",
                        "dashboard market and quote projection",
                    ],
                    "gamma_soccer_events": len(events),
                    "gamma_market_versions": sorted({
                        version for item in events for version in (item.get("market_versions") or [])
                    }),
                    "gamma_v2_events": sum(
                        1 for item in events
                        if item.get("version") == "v2" or "v2" in (item.get("market_versions") or [])
                    ),
                    "fixtures_ingested": ingestion.json()["matches_received"],
                    "live_samples": live_results,
                    "telegram_configured": aloha_main.TELEGRAM.configured,
                    "order_execution": "disabled",
                    "data_source_scope": "synthetic Aloha payloads; public Polymarket APIs only",
                }, ensure_ascii=False))
        finally:
            aloha_main.POLYMARKET._stop.set()
            if ws_task is not None:
                ws_task.cancel()
                try:
                    await ws_task
                except asyncio.CancelledError:
                    pass
            await aloha_main.TELEGRAM.close()
            await aloha_main.POLYMARKET.close()
            await probe_service.close()


if __name__ == "__main__":
    asyncio.run(run())

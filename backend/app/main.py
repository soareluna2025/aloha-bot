from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import FastAPI, Header, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from jsonschema import Draft202012Validator, FormatChecker
from pydantic import ValidationError

from .aloha import AlohaMatchBatch
from .db import Database
from .polymarket import PolymarketService
from .paper_engine import initialize_paper_account, run_paper_worker, set_bot_state

LOGGER = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"
ALOHA_SCHEMA_PATH = Path(__file__).resolve().parent / "schemas" / "aloha-match-batch-1.0.schema.json"
with ALOHA_SCHEMA_PATH.open("r", encoding="utf-8") as schema_file:
    ALOHA_SCHEMA = json.load(schema_file)
Draft202012Validator.check_schema(ALOHA_SCHEMA)
ALOHA_SCHEMA_VALIDATOR = Draft202012Validator(ALOHA_SCHEMA, format_checker=FormatChecker())

DB = Database()
POLYMARKET = PolymarketService(DB.path, DB)


def paper_trading_enabled() -> bool:
    return os.getenv("PAPER_TRADING_ENABLED", "").strip().casefold() in {"1", "true", "yes", "on"}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def local_timestamp(value: datetime) -> str:
    timezone_name = os.getenv("APP_TIMEZONE", "Europe/Bucharest")
    try:
        zone = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError:
        zone = timezone.utc
    return value.astimezone(zone).isoformat(timespec="seconds")


def require_aloha_token(authorization: str | None) -> None:
    expected = os.getenv("ALOHABOT_ALOHA_INGEST_TOKEN", "")
    if not expected:
        raise HTTPException(status_code=503, detail="Aloha ingestion is not configured.")
    supplied = authorization or ""
    if not supplied.startswith("Bearer ") or not hmac.compare_digest(supplied[7:], expected):
        raise HTTPException(status_code=401, detail="Invalid integration credentials.")


def parse_aloha_batch(payload: dict) -> AlohaMatchBatch:
    errors = sorted(
        ALOHA_SCHEMA_VALIDATOR.iter_errors(payload),
        key=lambda error: tuple(str(part) for part in error.absolute_path),
    )
    if errors:
        first = errors[0]
        path = ".".join(str(part) for part in first.absolute_path) or "$"
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Payload does not match the AlohaScan JSON Schema 1.0 contract.",
                "path": path,
                "reason": first.message,
            },
        )
    try:
        return AlohaMatchBatch.model_validate(payload)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors(include_url=False)) from exc


def require_aware_timestamps(batch: AlohaMatchBatch) -> None:
    values = [batch.generated_at_utc]
    for match in batch.matches:
        values.extend([match.kickoff_utc, match.updated_at_utc])
        if match.source_match_id != str(match.source.fixture_id):
            raise HTTPException(
                status_code=422,
                detail="source_match_id must match source.fixture_id from AlohaScan.",
            )
    if any(value.tzinfo is None or value.utcoffset() is None for value in values):
        raise HTTPException(status_code=422, detail="All timestamps must include an explicit timezone (UTC recommended).")


@asynccontextmanager
async def lifespan(_: FastAPI):
    DB.initialize()
    POLYMARKET.initialize()
    worker = asyncio.create_task(POLYMARKET.run(), name="polymarket-read-only")
    paper_stop = asyncio.Event()
    paper_worker = None
    if paper_trading_enabled():
        initialize_paper_account(DB)
        paper_worker = asyncio.create_task(
            run_paper_worker(DB, POLYMARKET, paper_stop), name="paper-trading-only"
        )
    try:
        yield
    finally:
        paper_stop.set()
        worker.cancel()
        if paper_worker:
            paper_worker.cancel()
        try:
            await worker
        except asyncio.CancelledError:
            pass
        if paper_worker:
            try:
                await paper_worker
            except asyncio.CancelledError:
                pass
        await POLYMARKET.close()


app = FastAPI(
    title="Aloha-Bot API",
    version="0.2.0",
    description="Aloha selected-match ingestion and dashboard. Trading execution remains disabled.",
    lifespan=lifespan,
)


class DashboardSockets:
    def __init__(self) -> None:
        self.clients: set[WebSocket] = set()

    async def connect(self, socket: WebSocket) -> None:
        await socket.accept()
        self.clients.add(socket)

    def disconnect(self, socket: WebSocket) -> None:
        self.clients.discard(socket)

    async def broadcast(self, payload: dict) -> None:
        stale: list[WebSocket] = []
        for socket in list(self.clients):
            try:
                await socket.send_json(payload)
            except Exception:
                stale.append(socket)
        for socket in stale:
            self.disconnect(socket)


sockets = DashboardSockets()


async def broadcast_market_update() -> None:
    await sockets.broadcast({"type": "dashboard", "data": dashboard_snapshot()})


POLYMARKET._update_callback = broadcast_market_update


def dashboard_snapshot() -> dict:
    now = utc_now()
    data = DB.dashboard()
    data["updated_at_utc"] = iso_utc(now)
    data["updated_at_local"] = local_timestamp(now)
    enabled = paper_trading_enabled()
    data["bot"]["mode"] = "paper" if enabled else "read_only"
    data["bot"]["can_start"] = enabled and data["bot"]["state"] == "stopped"
    data["bot"]["can_stop"] = enabled and data["bot"]["state"] == "running"
    aloha_check = data.get("connectivity", {}).get("aloha_api", {})
    checked_at = aloha_check.get("checked_at_utc")
    if checked_at:
        try:
            checked = datetime.fromisoformat(str(checked_at).replace("Z", "+00:00"))
            if checked.tzinfo is None:
                checked = checked.replace(tzinfo=timezone.utc)
            if (now - checked.astimezone(timezone.utc)).total_seconds() > 90:
                aloha_check["status"] = "stale"
        except (TypeError, ValueError):
            aloha_check["status"] = "unknown"
    states = POLYMARKET.store.all()
    data["polymarket"] = {
        "mode": "read_only",
        "order_execution_enabled": False,
        "tracked_matches": len(states),
        "matched_markets": sum(1 for item in states.values() if item.get("status") == "matched"),
        "needs_review": sum(1 for item in states.values() if item.get("status") in ("ambiguous", "unsupported_protocol")),
        "markets": [POLYMARKET.get_match_state(source_id) for source_id in states],
    }
    return data


@app.get("/health")
def health() -> dict:
    try:
        return {"status": "ok", "database": DB.health()}
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Database unavailable") from exc


@app.get("/api/v1/dashboard")
def get_dashboard() -> dict:
    try:
        return dashboard_snapshot()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Dashboard data unavailable") from exc


@app.post("/api/v1/integration/aloha/matches")
async def receive_aloha_matches(payload: dict, authorization: str | None = Header(default=None)) -> dict:
    require_aloha_token(authorization)
    batch = parse_aloha_batch(payload)
    require_aware_timestamps(batch)
    received_at = iso_utc(utc_now())
    normalized = []
    for match in batch.matches:
        item = match.model_dump(mode="json")
        # Only the pre-match Lambda Total is part of the Bot's informational card contract.
        for unused_lambda in ("lambda_home", "lambda_away", "lambda_v2_total"):
            item.pop(unused_lambda, None)
        item["kickoff_utc"] = iso_utc(match.kickoff_utc)
        item["updated_at_utc"] = iso_utc(match.updated_at_utc)
        normalized.append(item)
    try:
        counts = DB.ingest_aloha_matches(normalized, received_at)
        with DB.connection() as conn:
            conn.execute(
                """INSERT INTO service_checks(service,status,checked_at_utc,detail)
                   VALUES('aloha_api','connected',?,?) ON CONFLICT(service) DO UPDATE SET
                   status=excluded.status,checked_at_utc=excluded.checked_at_utc,detail=excluded.detail""",
                (received_at, f"Latest AlohaScan batch accepted: {len(normalized)} matches."),
            )
        await sockets.broadcast({"type": "dashboard", "data": dashboard_snapshot()})
        return {
            "status": "accepted",
            "batch_id": batch.batch_id,
            "received_at_utc": received_at,
            "matches_received": len(normalized),
            **counts,
        }
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Could not persist Aloha matches.") from exc


@app.delete("/api/v1/integration/aloha/matches/{source_match_id}")
async def remove_aloha_match(source_match_id: str, authorization: str | None = Header(default=None)) -> dict:
    require_aloha_token(authorization)
    removed = DB.remove_selected_match(source_match_id, iso_utc(utc_now()))
    if not removed:
        raise HTTPException(status_code=404, detail="Selected match not found.")
    await sockets.broadcast({"type": "dashboard", "data": dashboard_snapshot()})
    return {"status": "removed", "source_match_id": source_match_id}


@app.get("/api/v1/polymarket/status")
def get_polymarket_status() -> dict:
    states = POLYMARKET.store.all()
    return {
        "mode": "read_only",
        "order_execution_enabled": False,
        "tracked_matches": len(states),
        "matched_markets": sum(1 for item in states.values() if item.get("status") == "matched"),
        "needs_review": sum(1 for item in states.values() if item.get("status") in ("ambiguous", "unsupported_protocol")),
        "markets": [POLYMARKET.get_match_state(source_id) for source_id in states],
    }


@app.get("/api/v1/polymarket/matches/{source_match_id}")
def get_polymarket_match(source_match_id: str, budget_usdc: str | None = Query(default=None)) -> dict:
    try:
        state = POLYMARKET.get_match_state(source_match_id, budget_usdc)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if state is None:
        raise HTTPException(status_code=404, detail="No Polymarket discovery record for this Aloha fixture.")
    return state


@app.get("/api/v1/polymarket/matches/{source_match_id}/history")
async def get_polymarket_price_history(source_match_id: str, interval: str = Query(default="1d")) -> dict:
    state = POLYMARKET.store.get(source_match_id)
    if state is None:
        raise HTTPException(status_code=404, detail="No Polymarket discovery record for this Aloha fixture.")
    try:
        history = await POLYMARKET.fetch_history(state, interval)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Polymarket price history is temporarily unavailable.") from exc
    return {"source_match_id": source_match_id, "interval": interval, "history": history}


@app.post("/api/v1/polymarket/matches/{source_match_id}/refresh")
async def refresh_polymarket_match(source_match_id: str) -> dict:
    matches = {str(item.get("source_match_id")): item for item in DB.selected_matches()}
    match = matches.get(source_match_id)
    if match is None:
        raise HTTPException(status_code=404, detail="Fixture is not in the Aloha selection queue.")
    state = await POLYMARKET.refresh_match(match)
    return POLYMARKET.get_match_state(source_match_id) or state


@app.post("/api/v1/bot/start")
async def start_bot() -> dict:
    if not paper_trading_enabled():
        raise HTTPException(status_code=409, detail="Paper trading is not enabled in this test environment.")
    set_bot_state(DB, "running", "Paper trading activ. Nicio comandă reală nu este transmisă.")
    await sockets.broadcast({"type": "dashboard", "data": dashboard_snapshot()})
    return {"status": "running", "mode": "paper", "real_orders_enabled": False}


@app.post("/api/v1/bot/stop")
async def stop_bot() -> dict:
    if not paper_trading_enabled():
        raise HTTPException(status_code=409, detail="Paper trading is not enabled in this test environment.")
    set_bot_state(DB, "stopped", "Intrările noi sunt oprite; poziția activă este monitorizată în continuare.")
    await sockets.broadcast({"type": "dashboard", "data": dashboard_snapshot()})
    return {"status": "stopped", "mode": "paper", "active_position_management": True}


@app.websocket("/ws/dashboard")
async def dashboard_websocket(socket: WebSocket) -> None:
    await sockets.connect(socket)
    try:
        await socket.send_json({"type": "dashboard", "data": dashboard_snapshot()})
        while True:
            await asyncio.sleep(15)
            await socket.send_json({"type": "dashboard", "data": dashboard_snapshot()})
    except WebSocketDisconnect:
        sockets.disconnect(socket)
    except Exception:
        sockets.disconnect(socket)


if FRONTEND.is_dir():
    app.mount("/assets", StaticFiles(directory=FRONTEND / "assets"), name="assets")


@app.get("/", include_in_schema=False)
def frontend_index():
    index = FRONTEND / "index.html"
    if not index.is_file():
        raise HTTPException(status_code=404, detail="Frontend not installed")
    return FileResponse(index)

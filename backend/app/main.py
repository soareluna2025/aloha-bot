from __future__ import annotations

import asyncio
import hmac
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .aloha import AlohaMatchBatch
from .db import Database

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"
DB = Database()


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(value: datetime) -> str:
    return value.isoformat(timespec="seconds").replace("+00:00", "Z")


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


def require_aware_timestamps(batch: AlohaMatchBatch) -> None:
    values = [batch.generated_at_utc]
    for match in batch.matches:
        values.extend([match.kickoff_utc, match.updated_at_utc])
        values.extend(event.occurred_at_utc for event in match.goal_events if event.occurred_at_utc)
    if any(value.tzinfo is None or value.utcoffset() is None for value in values):
        raise HTTPException(status_code=422, detail="All timestamps must include an explicit timezone (UTC recommended).")


@asynccontextmanager
async def lifespan(_: FastAPI):
    DB.initialize()
    yield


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


def dashboard_snapshot() -> dict:
    now = utc_now()
    data = DB.dashboard()
    data["updated_at_utc"] = iso_utc(now)
    data["updated_at_local"] = local_timestamp(now)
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
async def receive_aloha_matches(batch: AlohaMatchBatch, authorization: str | None = Header(default=None)) -> dict:
    require_aloha_token(authorization)
    require_aware_timestamps(batch)
    received_at = iso_utc(utc_now())
    normalized = []
    for match in batch.matches:
        item = match.model_dump(mode="json")
        item["kickoff_utc"] = iso_utc(match.kickoff_utc.astimezone(timezone.utc))
        item["updated_at_utc"] = iso_utc(match.updated_at_utc.astimezone(timezone.utc))
        for index, event in enumerate(match.goal_events):
            if event.occurred_at_utc:
                item["goal_events"][index]["occurred_at_utc"] = iso_utc(
                    event.occurred_at_utc.astimezone(timezone.utc)
                )
        normalized.append(item)
    try:
        counts = DB.ingest_aloha_matches(normalized, received_at)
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


@app.post("/api/v1/bot/start")
async def start_bot() -> dict:
    raise HTTPException(
        status_code=409,
        detail="START este dezactivat. Motorul de tranzacționare nu este încă validat.",
    )


@app.post("/api/v1/bot/stop")
async def stop_bot() -> dict:
    raise HTTPException(status_code=409, detail="Botul nu rulează; nu există o execuție activă.")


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

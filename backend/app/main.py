from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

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


@asynccontextmanager
async def lifespan(_: FastAPI):
    DB.initialize()
    yield


app = FastAPI(
    title="Aloha-Bot API",
    version="0.1.0",
    description="Backend foundation. Trading execution is intentionally disabled.",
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
        database = DB.health()
        return {"status": "ok", "database": database}
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Database unavailable") from exc


@app.get("/api/v1/dashboard")
def get_dashboard() -> dict:
    try:
        return dashboard_snapshot()
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Dashboard data unavailable") from exc


@app.post("/api/v1/bot/start")
async def start_bot() -> dict:
    # Deliberately disabled until paper-trading safeguards and integrations are validated.
    raise HTTPException(
        status_code=409,
        detail="START este dezactivat. Motorul de tranzacționare nu este încă validat.",
    )


@app.post("/api/v1/bot/stop")
async def stop_bot() -> dict:
    # No execution worker exists in this milestone; there is nothing to stop.
    raise HTTPException(status_code=409, detail="Botul nu rulează; nu există o execuție activă.")


@app.websocket("/ws/dashboard")
async def dashboard_websocket(socket: WebSocket) -> None:
    await sockets.connect(socket)
    try:
        await socket.send_json({"type": "dashboard", "data": dashboard_snapshot()})
        while True:
            # Keep the connection alive and refresh snapshots for the current read-only milestone.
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

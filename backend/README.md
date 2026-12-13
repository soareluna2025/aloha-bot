# Aloha-Bot backend foundation

## Current status

This milestone provides a read-only FastAPI dashboard API backed by SQLite. Trading execution, Polymarket order placement, Aloha ingestion, and Telegram delivery are not implemented. The START endpoint deliberately returns HTTP 409 until paper-trading safeguards and integrations have been implemented and validated.

## Local run

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r backend/requirements.txt
export ALOHABOT_DB_PATH=./var/aloha-bot.sqlite3
export APP_TIMEZONE=Europe/Bucharest
uvicorn backend.app.main:app --host 0.0.0.0 --port 8080
```

The frontend is served by the same FastAPI process at `/`; static assets are served under `/assets`.

## Endpoints

- `GET /health` — application and SQLite health.
- `GET /api/v1/dashboard` — persisted dashboard snapshot.
- `POST /api/v1/bot/start` — intentionally disabled (HTTP 409).
- `POST /api/v1/bot/stop` — returns HTTP 409 while no execution worker exists.
- `WS /ws/dashboard` — dashboard snapshot push every 15 seconds.

## SQLite

SQLite uses foreign keys, a 10-second busy timeout, and schema version 1. The database is created automatically at the configured path. No sample capital, positions, orders, matches, or operations are inserted. Monetary and share values are stored as decimal text to avoid binary floating-point rounding.

The database file must live in a persistent directory outside the Git checkout (recommended: `/var/lib/aloha-bot/`). Back it up before schema migrations.

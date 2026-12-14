# Aloha-Bot backend

## Current status

The FastAPI backend serves the dashboard and receives manually selected matches from AlohaScan. The receiver accepts AlohaScan's existing JSON field names, stores the original payload in SQLite, and maps it to the dashboard's display shape. Trading execution, Polymarket order placement, and Telegram delivery remain disabled/not implemented. START deliberately returns HTTP 409 until paper-trading safeguards and integrations have been implemented and validated.

See `docs/aloha-integration.md` for the exact sender contract and field mapping.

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
- `POST /api/v1/integration/aloha/matches` — authenticated AlohaScan match ingestion.
- `DELETE /api/v1/integration/aloha/matches/{source_match_id}` — authenticated removal of one selected match.
- `POST /api/v1/bot/start` — intentionally disabled (HTTP 409).
- `POST /api/v1/bot/stop` — returns HTTP 409 while no execution worker exists.
- `WS /ws/dashboard` — dashboard snapshot push every 15 seconds and after match ingestion.

## SQLite

SQLite uses foreign keys, a 10-second busy timeout, and schema version 2. The database is created automatically at the configured path. Match updates are keyed by AlohaScan's stable `source_match_id`; the original source payload is retained. The local queue order is assigned by the receiver because AlohaScan does not currently send a selection-order field.

The database file must live in a persistent directory outside the Git checkout (recommended: `/var/lib/aloha-bot/`). Back it up before schema migrations. Monetary and share values are stored as decimal text to avoid binary floating-point rounding.

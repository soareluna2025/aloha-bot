# Aloha-Bot

Private project for the Aloha-Bot dashboard and backend.

## Current milestone: backend foundation

The mobile-first dashboard remains unchanged. The backend foundation is implemented on branch `feat/backend-sqlite-foundation` and provides a read-only FastAPI service backed by SQLite.

### Current capabilities

- `GET /health` — application and SQLite health.
- `GET /api/v1/dashboard` — persisted dashboard snapshot.
- `WS /ws/dashboard` — dashboard snapshots every 15 seconds.
- Frontend served by the same FastAPI process at `/`.
- SQLite schema for bot state, capital state, positions, orders, operations, service checks, future match-feed snapshots, and audit events.
- Database health is reported from a real SQLite query; no sample trading or capital data is fabricated.

### Deliberately disabled

- START always returns HTTP 409 until paper-trading safeguards and integrations are validated.
- STOP returns HTTP 409 while no execution worker exists.
- No Polymarket order placement, Aloha connection, Telegram delivery, or real-money trading is implemented in this milestone.

## Design rules

- Near-black background, dark navy surfaces, restrained teal accent.
- Compact typography, tabular figures, subtle borders, rounded cards and consistent spacing.
- Mobile-first layout for Safari on iPhone.
- No decorative charts, animations, invented statistics or placeholder trading activity.
- No private API keys or signing secrets in the browser.

## Project layout

- `frontend/` — dashboard interface.
- `backend/app/main.py` — FastAPI application and dashboard endpoints.
- `backend/app/db.py` — SQLite schema and persistence access.
- `backend/tests/` — database foundation tests.
- `deploy/aloha-bot.service` — Stockholm systemd service template.
- `docs/` — API and integration contracts.

## Safety boundary

The bot will consume Aloha data through a separate read-only API when that integration is implemented. It will not connect directly to or write to AlohaScan/Elefant. Trading execution remains disabled until paper tests, reconciliation, and recovery behavior are validated.

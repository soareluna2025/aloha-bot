# Aloha-Bot

Aloha-Bot is a mobile-first dashboard and read-only Polymarket market-data monitor for matches manually selected by AlohaScan. Production is the original Vultr Stockholm installation; this repository's TEST environment is separate and must pass CI and iPhone Safari review before any Production promotion.

## Environments

- **TEST:** Render Frankfurt, service `aloha-bot-test`, branch `test-environment/render`. It is used for integration, automated tests and visual acceptance.
- **Production:** original Vultr Stockholm host, service `aloha-bot-api.service`. This work branch does not deploy to or modify Production.
- **Integration work:** `work/complete-test-integration`. Merge into TEST only after the complete CI suite passes.

The Render TEST service uses local SQLite without a persistent disk; its database state is disposable across service restarts/redeploys. Persistence and migration guarantees are covered with isolated SQLite tests. Production's existing Tailscale bind, systemd overrides, timezone and database are managed separately and must not be overwritten by the generic service template.

## Implemented backend

- FastAPI health, dashboard, authenticated AlohaScan ingestion and single-match removal.
- AlohaScan JSON Schema 1.0 validation; batches are limited to 50 fixtures. An empty authenticated batch is accepted as a heartbeat.
- Aloha feed status becomes stale/disconnected after 90 seconds without an authenticated update.
- Persisted eligibility lifecycle: a newly detected goal enters a five-minute VAR confirmation window; a disallowed goal returning to 0-0 restores eligibility; a standing goal, red card, finished fixture or minute limit disqualifies new entries.
- Gamma market discovery supports Polymarket V1 and V2 identifiers, keyset pagination and bounded discovery retries.
- CLOB access is public/read-only. Market WebSocket is the primary event stream for order-book and price changes. REST refresh is used for bootstrap, recovery and consistency; selected-match changes wake discovery immediately.
- Only the Aloha-selected **Over 0.5 Goals — YES** market is exposed. Real order execution is disabled.
- Dashboard WebSocket pushes state changes and sends a 15-second keepalive snapshot. REST refresh is a fallback.
- Match cards show the latest server-side quote confirmation time to milliseconds and its age. Quotes older than 30 seconds are treated as stale.
- Isolated PAPER engine uses dedicated `paper_*` tables, a protected control token, persistent ledger/reconciliation, one global open position, and no real Polymarket order calls.
- Telegram outbox, delivery worker and authorized command polling are implemented. They remain unconfigured until bot token, destination chat ID and authorized user ID are supplied through server environment variables.

## Deliberately disabled

- Real-money order placement, cancellation, wallet authentication, claims/redeems and real withdrawals.
- Legacy `/api/v1/bot/start` and `/api/v1/bot/stop` execution controls return HTTP 409. PAPER controls are separate and token-protected.
- The bot never discovers or adds Aloha fixtures independently; AlohaScan remains the source of the manually selected queue.
- This repository does not modify AlohaScan or Elefant.

## Runtime configuration

Copy `.env.example` into the server's protected environment file and configure secrets only on the server:

- `ALOHABOT_ALOHA_INGEST_TOKEN`
- `ALOHABOT_PAPER_CONTROL_TOKEN`
- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_CHAT_ID`
- `TELEGRAM_AUTHORIZED_USER_ID`

Do not commit real credentials. Missing Telegram/PAPER credentials leave those controls unconfigured; they do not enable real execution.

## Validation

CI runs Python compilation, the complete backend unit suite, a full application audit, JavaScript syntax checks, frontend asset/ID checks, secret scanning and a read-only Polymarket public API smoke test. These checks do not replace the real AlohaScan sender test or Safari/iPhone visual acceptance.

The AlohaScan sender currently targets the original Production receiver. Do not send test payloads through that sender until a separate TEST destination and token are configured. No AlohaScan changes are part of this branch.

## Project layout

- `backend/app/` — FastAPI, SQLite, eligibility, Polymarket, PAPER and Telegram services.
- `backend/app/schemas/` — versioned AlohaScan payload contract.
- `backend/tests/` — API, migration, eligibility, Polymarket, PAPER and Telegram tests.
- `frontend/` — dashboard and mobile interface.
- `scripts/` — full audit and read-only Polymarket smoke test.
- `deploy/` — safe systemd service template for a local reverse-proxy deployment.
- `docs/` — API contract and operational checkpoints.

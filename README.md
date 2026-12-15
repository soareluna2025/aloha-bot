# Aloha-Bot

**Authoritative continuation record:** [`ALOHA_MASTER_STATE.md`](ALOHA_MASTER_STATE.md) — current inventory, exact GitHub references, verified CI evidence, unknown production facts, hard boundaries and next delivery step. Read this first before resuming work.

Aloha-Bot is a private, mobile-first dashboard and read-only Polymarket market-data service. It receives the user's manually selected matches from an external API and displays the source-provided match data plus the static pre-match `lambda_total` value.

## Current implementation

- FastAPI backend with SQLite persistence.
- Dashboard served by the FastAPI application.
- Authenticated AlohaScan ingestion at \`POST /api/v1/integration/aloha/matches\`.
- Match queue is controlled by the user's AlohaScan selection; the bot does not select fixtures independently.
- Only source-provided \`lambda_total\` is retained as static pre-match information and displayed on the match card; forbidden Lambda variants are ignored.
- Dashboard HTTP API and WebSocket snapshots.
- Public Polymarket Gamma discovery and CLOB order-book data for selected fixtures.
- Polymarket access is restricted in the backend to **Over 0.5 Goals YES only**, for supported V1 and V2 markets.
- YES order book is polled every 10 seconds; reconnect performs a fresh CLOB book synchronization.
- Quote is displayed only while the market is matched, the quote is valid, and the Polymarket WebSocket is connected.
- AlohaScan connectivity is recorded on successful authenticated ingestion and marked disconnected after 30 seconds without a new ingestion.
- SQLite health is persisted in \`service_checks\` and exposed through the dashboard.

## Deliberately disabled / not implemented

- Real order placement, cancellation, settlement, or trading execution.
- Polymarket account access, signing keys, wallet access, or authenticated account APIs.
- START and STOP execution controls: both endpoints return HTTP 409 while no validated execution worker exists; dashboard flags remain false.
- Telegram Bot API notifications are implemented through a persistent SQLite outbox; delivery remains inactive until `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` are configured.
- An isolated persistent PAPER engine is implemented with its own SQLite account, position, ledger and decision tables. It can only simulate FOK entries, ≥99¢ exits, market resolution and virtual withdrawals; it has no live order or wallet API.
- PAPER controls are separate from the real bot: `/api/v1/paper/configure`, `/start`, `/stop`, `/reset-loss` and `/status` require `X-Paper-Control-Token` from `ALOHABOT_PAPER_CONTROL_TOKEN`. The monitor is idle until a virtual balance is configured and PAPER is manually started.
- No other Polymarket market types are accessible to the bot.

## API

- \`GET /health\` — application and SQLite health.
- \`GET /api/v1/dashboard\` — dashboard snapshot.
- \`POST /api/v1/integration/aloha/matches\` — authenticated AlohaScan batch ingestion.
- \`DELETE /api/v1/integration/aloha/matches/{source_match_id}\` — remove one selected fixture.
- \`GET /api/v1/polymarket/status\` — read-only market-data status and tracked selected fixtures.
- \`GET /api/v1/polymarket/matches/{source_match_id}\` — one selected fixture's Polymarket state.
- \`GET /api/v1/polymarket/matches/{source_match_id}/history\` — public price history where supported.
- \`POST /api/v1/polymarket/matches/{source_match_id}/refresh\` — read-only discovery/book refresh.
- \`POST /api/v1/bot/start\` and \`POST /api/v1/bot/stop\` — intentionally disabled; HTTP 409.
- \`WS /ws/dashboard\` — initial dashboard snapshot and subsequent dashboard updates.

See [docs/dashboard-api.md](docs/dashboard-api.md) for request/response behavior and safety rules.

## Telegram notifications

Telegram delivery is optional and disabled until both environment variables are configured:

- `TELEGRAM_BOT_TOKEN` — token from the Telegram BotFather.
- `TELEGRAM_CHAT_ID` — destination private chat or group ID.
- `TELEGRAM_AUTHORIZED_USER_ID` — optional exact numeric Telegram sender ID allowed to issue PAPER commands. If blank, inbound commands are disabled; all unauthorized command updates are audited and ignored.

PAPER control uses a separate `ALOHABOT_PAPER_CONTROL_TOKEN`. It is independent of the Aloha ingestion token and must be set as a long random server-side secret. No token is committed. A virtual balance is configured explicitly through the authenticated PAPER API; there is no default amount. The PAPER monitor does nothing while the account is unconfigured or stopped.

The application verifies the bot and destination with `getMe` and `getChat`. Notifications are persisted in SQLite before delivery, deduplicated at enqueue by event ID, retried with bounded backoff, and recovered after a restart. Delivery is at-least-once: a process/network interruption after Telegram accepts a message but before local acknowledgement can cause a retry; the event reference is included in each message to make such duplicates identifiable. Telegram delivery failures do not block match ingestion or Polymarket market-data processing. The dashboard exposes the connection state and `GET /api/v1/telegram/status` exposes outbox counts.

Telegram outbox delivery is restricted to exactly two PAPER transaction alerts: one BUY after a confirmed full PAPER entry and one SELL after the entire position has been sold. BUY includes teams, Over 0.5 Goals, average executed entry price, local time, match minute, shares and invested amount. SELL includes teams, shares sold, local time and realized profit/loss. No connection, disconnection, sync, market-association, match-state, monitor-error, start/stop, withdrawal or resolution notifications are sent. Legacy queued operational alerts are suppressed before delivery. Successful /paper_start returns no Telegram acknowledgement. Command replies remain available when a user explicitly sends a command.

## Architecture

- \`backend/app/main.py\` — FastAPI routes, Aloha ingestion, dashboard WebSocket, Aloha heartbeat monitor.
- \`backend/app/aloha.py\` — AlohaScan payload validation.
- \`backend/app/db.py\` — SQLite schema, persistence, service health and dashboard projection.
- \`backend/app/polymarket.py\` — read-only Polymarket service, CLOB order books, WebSocket, polling and quote validation.
- \`backend/app/polymarket_discovery.py\` — Gamma event/market discovery and strict Over 0.5 YES matching.
- \`frontend/\` — dashboard interface.
- \`backend/tests/\` — API, database, discovery and market-data tests.
- \`scripts/full_audit.py\` — static, test and optional live audit.
- \`PLANUL_PROIECTULUI.md\` — project plan, audit register and remediation history.
- \`deploy/aloha-bot.service\` — Stockholm systemd template; binds Uvicorn to the private Tailscale interface \`100.119.133.60:8081\`.

## Local verification

From the repository root:

\`\`\`bash
python -m compileall -q backend
python -m unittest discover -s backend/tests -v
python scripts/full_audit.py --ci
\`\`\`

The full audit intentionally exits non-zero while unresolved CRITICAL/HIGH findings remain. Review the generated \`audit-output/audit_report.md\` and \`audit-output/audit_report.json\`; a non-zero audit result does not by itself mean the unit tests failed.

## Production boundary

The production Aloha-Bot service runs on STOCKHOLM (Sweden). The live service is bound to the private Tailscale address on port 8081; Nginx serves the dashboard on port 8080. Repository changes are not production changes: do not deploy without explicit approval and a backup/status check.

Aloha-Bot consumes AlohaScan data through the authenticated integration endpoint. It does not write to AlohaScan or Elefant. No real-money order execution is enabled.

## Project records and handoff rules

**Start here when resuming work:** [`docs/STATUS_PROIECT.md`](docs/STATUS_PROIECT.md) is the authoritative live status register and defines the production-first GREEN/YELLOW/RED rules. A GitHub/CI pass alone never means a feature is deployed.

Keep project records synchronized:
- Every code/configuration change, test, audit, deployment, production check, and status change must be recorded in `docs/STATUS_PROIECT.md` with commit, environment, evidence, and deployment state.
- Update the relevant technical document and this README/plan when a change affects architecture, API contracts, deployment, safety boundaries, or the way work is resumed.
- Cross-link related records so a reader entering through code, the plan, audit output, or README can find the same decision and current status.
- Before resuming work, read `docs/SESSION_CONTEXT.md` and `docs/EXECUTION_LOG.md`, then check `docs/STATUS_PROIECT.md` and the relevant technical record. Do not rely on conversation memory alone.
- GREEN means installed and confirmed working on STOCKHOLM. YELLOW means tested in GitHub/CI and ready for explicit user-approved production installation. Never deploy without approval.
- AlohaScan/Frankfurt remains out of scope unless separately authorized.

Document roles:
- `docs/SESSION_CONTEXT.md`: current project boundaries, decisions, constraints and handoff context; read when resuming work.
- `docs/STATUS_PROIECT.md`: authoritative component status, evidence, deployment state and next action.
- `docs/EXECUTION_LOG.md`: append-only chronological record of actual work, tests and deployments.
- `PLANUL_PROIECTULUI.md`: scope, requirements, architecture, sequence and acceptance criteria.
- `README.md`: project entry point, current architecture, safety boundaries and links to the records above.
- `docs/` technical documents and `audit-output/`: detailed contracts, audit findings and supporting evidence.


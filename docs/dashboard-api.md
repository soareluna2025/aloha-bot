# Dashboard API contract (v1)

This document describes the current implementation and its operational limits.

## HTTP and WebSocket routes

| Route | Status | Behavior |
|---|---|---|
| `GET /health` | Implemented | FastAPI and SQLite health. |
| `GET /api/v1/dashboard` | Implemented | Dashboard snapshot, connectivity, selected queue, Polymarket state and PAPER summary. |
| `POST /api/v1/integration/aloha/matches` | Implemented | Bearer-authenticated AlohaScan JSON Schema 1.0 batch; maximum 50 matches; empty batch is a heartbeat. |
| `DELETE /api/v1/integration/aloha/matches/{source_match_id}` | Implemented | Removes only the named selected fixture. |
| `GET /api/v1/polymarket/status` | Implemented | Public read-only connectivity and tracked market status. |
| `GET /api/v1/polymarket/matches/{source_match_id}` | Implemented | Read-only market match state. |
| `GET /api/v1/polymarket/matches/{source_match_id}/history` | Implemented | Public price history. |
| `POST /api/v1/polymarket/matches/{source_match_id}/refresh` | Implemented | Requests read-only market refresh. |
| `GET /api/v1/paper/status` | Implemented | PAPER account and position state; protected by the PAPER control token. |
| `POST /api/v1/paper/configure` | Implemented | Configures virtual starting balance; protected. |
| `POST /api/v1/paper/start` | Implemented | Starts only the virtual PAPER engine; protected. |
| `POST /api/v1/paper/stop` | Implemented | Stops new PAPER entries while preserving open-position management; protected. |
| `POST /api/v1/paper/reset-loss` | Implemented | Explicitly resets the PAPER loss latch; protected and reason required. |
| `GET /api/v1/telegram/status` | Implemented | Telegram configuration, worker and outbox status. |
| `POST /api/v1/bot/start` | Disabled | Returns HTTP 409; no real execution worker exists. |
| `POST /api/v1/bot/stop` | Disabled | Returns HTTP 409; legacy execution controls remain disabled. |
| `WS /ws/dashboard` | Implemented | Pushes snapshots after relevant events and sends a 15-second keepalive. |

## AlohaScan ingestion and eligibility

- Every request requires the configured bearer token and passes JSON Schema 1.0 plus model validation.
- A batch may contain 0–50 fixtures. An empty authenticated batch refreshes the Aloha heartbeat without changing the selection queue.
- The dashboard reports the Aloha connection as stale after 90 seconds without an authenticated update.
- The selection queue remains controlled by AlohaScan; the bot never discovers or adds fixtures.
- A detected goal enters a five-minute VAR confirmation window. A disallowed goal returning to 0-0 restores eligibility. A confirmed goal, red card, finished match or minute limit disqualifies new entries.
- PAPER entry evaluation accepts only matches in the eligible state. Open positions continue to be monitored after the fixture leaves the selection queue.

## Polymarket data flow

- Gamma discovery supports V1 and V2 market identifiers and keyset pagination.
- CLOB access is public/read-only; Market WebSocket is the primary event source for all order-book and price changes.
- REST polling runs every 10 seconds for bootstrap, recovery and consistency; discovery retries are bounded to 60 seconds.
- New or changed Aloha selections wake the Polymarket discovery loop immediately.
- WebSocket reconnect triggers asset resynchronization. A quote older than 30 seconds is invalidated until refreshed.
- Only the Over 0.5 Goals YES market is exposed. No authenticated account, order placement or cancellation is enabled.
- `quote_confirmed_at_utc` is the server receipt/confirmation time. The match card renders local time to milliseconds and a live age estimate; this is a freshness indicator, not a guarantee of upstream clock synchronization.

## PAPER and Telegram

PAPER uses isolated `paper_account`, `paper_positions`, `paper_ledger`, `paper_decisions` and `telegram_outbox` persistence. Its controls require `ALOHABOT_PAPER_CONTROL_TOKEN`. It never places real orders.

Telegram uses a durable outbox and an authorized-user command worker. It requires `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` and `TELEGRAM_AUTHORIZED_USER_ID`; absent credentials leave it unconfigured.

## Dashboard snapshot

The snapshot includes `updated_at_utc`, `updated_at_local`, `bot`, `capital`, `active_position`, `next_match`, `selected_matches`, `operations`, `connectivity`, `polymarket` and `paper`.

`bot.can_start` and `bot.can_stop` remain false while real execution is disabled. PAPER state and controls are represented separately.

## Environment boundary

TEST is deployed separately from the original Vultr Stockholm Production. The Render TEST service currently uses ephemeral local storage; database persistence is tested with isolated SQLite migrations but is not durable across Render restarts. The AlohaScan sender still targets Production, so live sender-to-TEST confirmation requires a separate TEST destination and token. No AlohaScan or Production changes are made by this branch.

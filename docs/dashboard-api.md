# Dashboard API

## Server-side API authentication

The dashboard API requires `ALOHABOT_API_TOKEN` on the server when no valid
password-login session cookie is present. A valid `aloha_dashboard_session`
cookie authenticates REST and WebSocket requests. If neither a valid cookie nor
a valid Bearer token is supplied, the API returns HTTP 401; if the server token
is missing, it fails closed with HTTP 503. SQLite session-store failures also
return HTTP 503 and are not treated as invalid credentials. The WebSocket
accepts the valid session cookie or an `authenticate` first message containing
a valid Bearer token. It sends an initial snapshot, coalesced dashboard updates
(at most one per second), and lightweight 25-second heartbeats. AlohaScan
ingestion remains separately protected by `ALOHABOT_ALOHA_INGEST_TOKEN`.
 contract (v1)

This document describes the current backend routes and their actual behavior. A planned or disabled feature is not represented as an implemented capability.

## HTTP endpoints

| Method | Route | Status | Behavior |
|---|---|---|---|
| GET | \`/health\` | Implemented | Returns application health, SQLite connection/schema status, and active journal mode (WAL). |
| GET | \`/api/v1/dashboard\` | Implemented | Returns the dashboard snapshot and selected Aloha match queue. |
| POST | \`/api/v1/integration/aloha/matches\` | Implemented | Requires the existing Bearer integration token; validates timestamps and fixture identity; persists the batch before acknowledging. |
| DELETE | \`/api/v1/integration/aloha/matches/{source_match_id}\` | Implemented | Requires the Bearer token and removes only the named selected fixture. |
| GET | \`/api/v1/polymarket/status\` | Implemented, read-only | Returns tracked selected fixtures and Over 0.5 YES market state only. |
| GET | \`/api/v1/telegram/status\` | Implemented, read-only | Reports Telegram configuration, connection state and persistent outbox counts. |
| GET | /api/v1/paper/status | Implemented, protected | Returns the isolated virtual PAPER account; requires X-Paper-Control-Token. |
| POST | /api/v1/paper/configure | Implemented, protected | Configures a virtual starting balance only; no wallet or transfer. |
| POST | /api/v1/paper/start | Implemented, protected | Manually starts the PAPER monitor after reconciliation. |
| POST | /api/v1/paper/stop | Implemented, protected | Stops new PAPER entries; an open virtual position continues to be managed. |
| POST | /api/v1/paper/reset-loss | Implemented, protected | Manually resets the persistent PAPER loss latch with a required reason; does not start the monitor. |
| GET | \`/api/v1/polymarket/matches/{source_match_id}\` | Implemented, read-only | Returns one selected fixture's authorized market state. |
| GET | \`/api/v1/polymarket/matches/{source_match_id}/history\` | Implemented, read-only | Public history uses Data API v2 `/v2/prices-history` for supported V1 and V2 Over 0.5 YES outcome asset IDs. |
| POST | \`/api/v1/polymarket/matches/{source_match_id}/refresh\` | Implemented, read-only | Refreshes discovery and the authorized YES order book; does not place orders. |
| POST | \`/api/v1/bot/start\` | Disabled | Returns HTTP 409 until a validated execution worker exists. |
| POST | \`/api/v1/bot/stop\` | Disabled | Returns HTTP 409 while no execution worker is running. |
| WS | \`/ws/dashboard\` | Implemented | Sends an initial snapshot, coalesced updates (maximum one per second), and 25-second heartbeat messages. |

## AlohaScan ingestion

Request: \`POST /api/v1/integration/aloha/matches\`

- Authorization: \`Authorization: Bearer <existing integration token>\`.
- The token is read from the server environment; it must never be exposed in the browser or repository.
- Every timestamp must include a timezone.
- \`source_match_id\` must equal \`source.fixture_id\`.
- The bot accepts only the manually selected AlohaScan queue; it does not discover or add fixtures independently.
- Only source-provided \`lambda_total\` is retained as static pre-match information. \`lambda_v2_total\`, \`lambda_home\` and \`lambda_away\` are ignored and are not persisted or exposed.
- Every accepted authenticated batch updates `service_checks.aloha_api` to `connected`, including a heartbeat-only batch with an empty `matches` array; it does not remove existing selected fixtures.
- AlohaScan sends a heartbeat-only batch every 30 seconds when fixture data has not changed.
- If no successful authenticated ingestion arrives for 90 seconds, the heartbeat monitor changes the status to `disconnected`.

Successful response includes \`status=accepted\`, \`received_at_utc\`, \`matches_received\`, and inserted/updated/duplicate/stale counts.

## Dashboard update pipeline

- Market, ingestion and monitor events are coalesced into at most one WebSocket dashboard broadcast per second.
- SQLite-backed snapshot generation and CLOB market-state persistence run in worker threads rather than blocking the asyncio event loop.
- Each snapshot loads the Polymarket state rows once and reuses them when building market cards; it does not issue one additional SQLite lookup per match.
- SQLite uses WAL mode so dashboard readers can proceed alongside ingestion and market-state writes.
- WebSocket clients receive one initial snapshot, event-driven updates and lightweight 25-second heartbeats; the heartbeat does not rebuild a database snapshot.

## Dashboard snapshot

\`\`\`json
{
  "updated_at_utc": "ISO-8601",
  "updated_at_local": "ISO-8601",
  "bot": {
    "state": "stopped",
    "can_start": false,
    "can_stop": false,
    "message": "Backend status message"
  },
  "capital": {
    "currency": "USDC",
    "available": null,
    "locked": null,
    "net_profit": null
  },
  "active_position": null,
  "next_match": null,
  "selected_matches": [],
  "operations": [],
  "connectivity": {
    "polymarket": { "status": "unknown", "checked_at_utc": null },
    "aloha_api": { "status": "unknown", "checked_at_utc": null },
    "telegram": { "status": "unknown", "checked_at_utc": null },
    "sqlite": { "status": "connected", "checked_at_utc": "ISO-8601" }
  }
}
\`\`\`

This is a schema example, not live account data. Monetary values must come from persisted, reconciled values. \`null\` means unavailable and must render as an em dash.

## Match data and Lambda

- \`next_match\` is the first non-finished item in the user's Aloha-selected queue.
- \`selected_matches\` contains the selected queue in selection order.
- Match identity is \`source_match_id\`, correlated to AlohaScan's \`fixture_id\`.
- Only \`lambda_total\` is exposed. It is informational only and must never affect match eligibility, buying, selling or other bot decisions. Forbidden Lambda variants are not persisted or exposed.
- Missing source values remain \`null\`; do not fabricate or derive them.

## Polymarket read-only scope and quote validity

The backend is technically restricted to **Over 0.5 Goals YES**. No other market type, outcome, or asset is available to the bot.

- Discovery uses Gamma; executable best ask/order-book data is read from CLOB.
- Supported market protocols: V1 and V2, with the YES asset selected by outcome label.
- The CLOB YES book is polled every 10 seconds.
- On WebSocket reconnect, the service reloads the authorized YES book through CLOB \`/book\`.
- A REST response in flight must not overwrite a newer WebSocket update.
- The frontend displays a price only when the market is \`matched\` and \`quote_valid === true\`.
- While the Polymarket WebSocket is disconnected, the quote is invalid and the card displays \`—\`, even if a REST request succeeds.
- If the market is not matched or the quote is invalid, API responses must not expose old book data, rounded/exact prices, or a paper estimate.
- Discovery retry for \`not_found\`/error states is limited to 60 seconds; a changed fixture identity permits immediate rediscovery.
- A stale/empty/failed quote must not be replaced by last-trade price, Gamma indicative price, or a cached old quote.

\`order_execution_enabled\` is always \`false\`. A paper estimate is a read-only estimate from visible YES asks, not an order or a fill.

## Connectivity

Supported states: \`connected\`, \`disconnected\`, \`degraded\`, \`unknown\`.

- \`aloha_api\`: successful authenticated ingestion writes \`connected\`; 90 seconds without ingestion changes it to \`disconnected\`.
- \`polymarket\`: updated only after successful Gamma/CLOB network requests. A separate stale timeout remains a tracked follow-up.
- \`sqlite\`: written during initialization and after successful health checks; dashboard reads the persisted service check.
- \`telegram\`: remains \`unknown\` while credentials are absent; when configured, the worker verifies the bot and destination chat and records \`connected\`/\`degraded\` from actual API results. Delivery is asynchronous through the persistent SQLite outbox.

\`unknown\` is not equivalent to connected. A status must not be refreshed without an actual successful check.

## Telegram delivery

- Optional configuration: `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`; neither value is stored in the repository or sent to the browser.
- The worker verifies `getMe` and `getChat` before delivery.
- Notifications are written to a SQLite outbox with a unique event ID before sending.
- Pending messages are claimed transactionally; messages left in `sending` during a restart are returned to `pending`. Delivery is at-least-once: an ambiguous failure after Telegram accepts a message but before local acknowledgement can cause a retry; the unique event reference is included in the message.
- Telegram 429 responses honor `retry_after`; transient errors use bounded exponential backoff (maximum 12 attempts); permanent non-retryable 4xx failures are marked failed.
- Delivery failures never block Aloha ingestion or Polymarket market-data processing.
- Current operational alerts cover Aloha selection changes, Aloha API connection changes, Polymarket connectivity transitions, market association changes and market resolution.
- PAPER buy/sell/result/virtual-withdrawal/stop/error notifications are queued by the isolated simulator. They must always be described as simulated; no real order, claim, redeem or withdrawal notification is supported.

## PAPER dashboard and control

The dashboard contains a dedicated PAPER panel. The operator must explicitly enter the server-configured control token and request status before the controls become available. The token is held only in the current page memory and is not written to localStorage, cookies, or the dashboard snapshot.

- The panel displays virtual available/locked balance, closed trade count, state and open virtual position.
- Configure accepts only a positive virtual starting balance and is available only while the account is unconfigured.
- START is available only for a configured, stopped account without a loss latch; the backend performs reconciliation again.
- STOP blocks new entries and preserves management of an open virtual position.
- Loss-latch reset requires a non-empty operator reason and leaves PAPER stopped.
- The panel is strictly a PAPER interface. It has no wallet, real order, claim, redeem or withdrawal capability.
- The old /api/v1/bot/start and /api/v1/bot/stop routes remain disabled; the PAPER panel never calls them.

## START / STOP and trading safety

- The backend is authoritative for \`can_start\` and \`can_stop\`; both are currently false.
- START and STOP return HTTP 409 while the execution worker is not implemented and validated.
- When implemented, STOP must prevent new entries while continuing safe management of an open position; STOP must not automatically sell/abandon an open position.
- No market order execution is enabled.
- Any future order flow must reconcile uncertain orders before retrying to avoid duplicate orders.
- If the required Aloha match state or authorized Over 0.5 YES market cannot be verified, no entry may be opened.
- SQLite persistence errors suspend trading.
- No private API keys, wallet signing secrets, or authenticated Polymarket account credentials are sent to the browser.


## LIVE trading price settings

The authenticated `GET /api/v1/bot/settings` route returns the persisted settings.
The authenticated `PUT /api/v1/bot/settings` route updates only the fields supplied
and preserves all other settings.

- `max_buy_price_cents_exact`: maximum BUY price in cents, from `60.00` to
  `95.00`, with two decimal places. One hundredth of a cent is represented
  exactly in SQLite as `max_buy_price_cents_x100`.
- `min_sell_price_cents_exact`: minimum SELL price in cents, from `80.00` to
  `99.99`, with two decimal places. SQLite stores this as
  `min_sell_price_cents_x100`.
- Legacy `max_buy_price_cents` remains in responses for compatibility; new
  clients should use the exact field and `max_buy_price_cents_x100`.

Example update:

```json
{
  "max_buy_price_cents_exact": "85.12",
  "min_sell_price_cents_exact": "99.20"
}
```

The LIVE worker uses the saved BUY ceiling when planning entries and the saved
SELL floor when submitting normal FAK exits. Both are aligned to the active
market tick size: BUY ceilings are rounded down (never above the saved ceiling),
while SELL floors are rounded up (never below the saved floor). If no valid
market price can satisfy the saved SELL floor, the worker waits instead of
submitting an invalid or lower-priced order. A partial SELL leaves the position
open; the worker reconciles fills and retries only the remaining shares. The
next BUY is blocked while any position or order remains open or requires
reconciliation. The STOP exit path remains separate and retains its dedicated
99-cent minimum SELL rule.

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
| GET | \`/api/v1/telegram/status\` | Implemented, read-only | Reports Telegram configuration, connection state and persistent outbox counts. |
| GET | \`/api/v1/polymarket/account/status\` | Implemented, authenticated | Returns private Deposit Wallet account state only. |
| GET | \`/api/v1/polymarket/account/sdk-identity\` | Implemented, authenticated | Performs a read-only private SDK identity and balance check. |
| POST | \`/api/v1/polymarket/account/auth-challenge\` and `/authorize` | Implemented, authenticated | Establishes private CLOB account authorization. |
| GET | /api/v1/paper/status | Implemented, protected | Returns the isolated virtual PAPER account; requires X-Paper-Control-Token. |
| POST | /api/v1/paper/configure | Implemented, protected | Configures a virtual starting balance only; no wallet or transfer. |
| POST | /api/v1/paper/start | Suspended, protected | Returns HTTP 503 until private market data is integrated. |
| POST | /api/v1/paper/stop | Implemented, protected | Stops new PAPER entries; an open virtual position continues to be managed. |
| POST | /api/v1/paper/reset-loss | Implemented, protected | Manually resets the persistent PAPER loss latch with a required reason; does not start the monitor. |
| POST | \`/api/v1/bot/start\` | Suspended | Returns HTTP 503 until private market data is integrated. |
| POST | \`/api/v1/bot/stop\` | Implemented | Stops a persisted LIVE state; no LIVE worker is started in this interim branch. |
| PUT | `/api/v1/bots/{id}` | Implemented, authenticated | One bot: `{"enabled": bool}` or `{"stake_mode", "stake_amount_usdc"}`. Returns `bots` and `split`. |
| POST | `/api/v1/bots/{id}/money` | Implemented, authenticated | `{"direction": "give" or "take", "amount": "20.50"}`. Bookkeeping only: nothing moves on Polymarket. Refusals are HTTP 422 with the reason in Romanian. |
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

- Ingestion and account events are coalesced into at most one WebSocket dashboard broadcast per second.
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

## Polymarket private account

The application retains authenticated Deposit Wallet account access only:
- private signer and Deposit Wallet identity verification;
- private balance, open-order and trade synchronization;
- private order, cancellation and redemption methods in the SDK adapter.

The public Gamma discovery service, public market CLOB feed, market WebSocket and Data API price-history integration have been removed. There are no public market-data endpoints or fallback paths in this branch.

Quotes, order books, fees and market resolutions are not yet wired through the private account interface. LIVE and PAPER are therefore suspended and must remain fail-closed until those private methods are implemented and tested.

## Connectivity

Supported states: \`connected\`, \`disconnected\`, \`degraded\`, \`unknown\`.

- \`aloha_api\`: successful authenticated ingestion writes \`connected\`; 90 seconds without ingestion changes it to \`disconnected\`.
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
- Current operational alerts cover Aloha selection changes and Aloha API connection changes. Market association and resolution alerts are suspended until private market data is integrated.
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


## The bots

One account and one engine; the list of bots is in the database (`bots`). The snapshot carries `bots` (balance, free
money, money in the bet, state, reason and the bet of each) and `split` (unallocated money, bets no bot placed,
`short` when the account no longer covers the money of the bots). The balances of the bots plus
the unallocated money and the bets no bot placed are the whole account.

`split.unallocated_usdc` is what can be given now. Money that may belong to an open bet which is not confirmed yet
is kept aside in `held_usdc`, with the reason in `held_why`; `spare_usdc` is the unallocated money before it is cut at
zero. One function counts all of it (`bots.Account.split`): the screen, `POST /bots/{id}/money` (inside the transaction
that writes the money), the automatic withdrawal and the alarm ask it, and the MCP server reads its last answer from
the database. Free money can be taken back from a bot at any time. `bet_matches` lists the match of every bet
or BUY order, with its bot. The stake is a setting of each bot; the one in `bot_settings` is no longer used.

## LIVE trading price settings

The authenticated `GET /api/v1/bot/settings` route returns the persisted settings.
The authenticated `PUT /api/v1/bot/settings` route updates only the fields supplied
and preserves all other settings.

- `buy_steps`: six prices in cents, the most paid for a match by its lambda: below 2.0, 2.0-2.5, 2.5-3.0,
  3.0-3.3, 3.3-3.7, from 3.7. Each from `50.00` to `98.00`, two decimals, below the SELL price. Returned and
  stored as `buy_steps_x100`. The old single price (`max_buy_price_cents...`) is refused.
- `min_sell_price_cents_exact`: minimum SELL price in cents, from `80.00` to
  `99.99`, with two decimal places. SQLite stores this as
  `min_sell_price_cents_x100`.

Example update:

```json
{
  "buy_steps": ["80", "84", "88", "92", "94", "96"],
  "min_sell_price_cents_exact": "99.20"
}
```

A free bot buys at once the match with the highest lambda whose ask is at or under the price of its step (almost
equal lambda: more shots on target, then the younger match). The LIVE worker uses that ceiling when planning entries and the saved
SELL floor when submitting normal FAK exits. Both are aligned to the active
market tick size: BUY ceilings are rounded down (never above the saved ceiling),
while SELL floors are rounded up (never below the saved floor). If no valid
market price can satisfy the saved SELL floor, the worker waits instead of
submitting an invalid or lower-priced order. A partial SELL leaves the position
open; the worker reconciles fills and retries only the remaining shares. A
bot holds at most one bet or BUY order, and no match is ever bought by two bots. The STOP exit path remains separate and retains its dedicated
99-cent minimum SELL rule.

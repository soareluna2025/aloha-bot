# Dashboard API contract (v1)

This contract is the backend target for the interface. It does not imply that these endpoints or integrations are already implemented.

## HTTP endpoints

- `GET /api/v1/dashboard` — return a complete, internally consistent dashboard snapshot, including the manually selected Aloha match queue (`selected_matches`) and its first non-finished item (`next_match`).
- `POST /api/v1/integration/aloha/matches` — receive an authenticated batch of user-selected Aloha matches; persist before acknowledging.
- `DELETE /api/v1/integration/aloha/matches/{source_match_id}` — explicitly remove one queued Aloha match; never clears the rest of the queue.
- `POST /api/v1/bot/start` — request START. Return success only after the backend has accepted the state transition.
- `POST /api/v1/bot/stop` — request STOP. STOP prevents new entries; it must not abandon safe management of an already-open position.
- `WS /ws/dashboard` — push `{ "type": "dashboard", "data": <snapshot> }` after meaningful state changes.

All timestamps should include an explicit timezone or be provided in both UTC and the configured local timezone. Money and share quantities must come from persisted, reconciled values, never estimates presented as executions.

## Dashboard snapshot

```json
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
  "next_match": null,\n  "selected_matches": [],
  "operations": [],
  "connectivity": {
    "polymarket": { "status": "unknown", "checked_at_utc": null },
    "aloha_api": { "status": "unknown", "checked_at_utc": null },
    "telegram": { "status": "unknown", "checked_at_utc": null },
    "sqlite": { "status": "unknown", "checked_at_utc": null }
  }
}
```

The example is a schema illustration, not live account data. Monetary values may be JSON numbers or decimal strings; `null` means not available and must render as an em dash.

## Active position

When present, `active_position` contains:

- `status`, `match_name` (or `home` and `away`)
- `market` (the selected market, expected to be OVER 0.5 YES)
- `average_entry_price`
- `filled_shares`
- `invested`
- `entry_minute`

Filled quantities must be separated from unfilled order quantities in the backend ledger. The dashboard should never describe an unfilled order as a filled position.

## Next manually selected match

When present, `next_match` contains `home`, `away`, `competition`, `kickoff_local` or `kickoff_utc`, and `status_label` or `eligibility_status`. The source is the user's Aloha-selected list; the bot must not discover or add events independently.

## Operations

Each item in `operations` may contain `match_name`, `description`, `type`, `timestamp_local` or `timestamp_utc`, `status`, `amount`, and `net_profit`. Only confirmed fills, sales, fees and official settlements belong in realized financial totals.

## Connectivity states

Each service status is one of `connected`, `disconnected`, `degraded`, or `unknown`. `unknown` is not equivalent to connected. Stale data must be reported as degraded/stale rather than healthy.

## Safety requirements

- The backend, not the browser, is authoritative for `can_start` and `can_stop`.
- A failed or uncertain Polymarket order must be reconciled before any retry to avoid duplicate orders.
- If the required Aloha match state cannot be verified, no new entry may be opened.
- SQLite persistence errors suspend new trading.
- STOP blocks new entries but continues monitoring and managing an existing position.
- The frontend is a control surface only; no private API keys or signing secrets are sent to the browser.

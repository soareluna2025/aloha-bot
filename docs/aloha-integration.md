# Aloha → Aloha-Bot integration

Status: **receiver implemented in Aloha-Bot; Aloha sender remains to be built separately.**

Aloha is the source of truth for the matches manually selected by the user. Aloha-Bot only receives and reads this selection. The bot does not change Aloha favorites and has no write access to Aloha or Elefant.

## Push endpoint

`POST /api/v1/integration/aloha/matches`

- HTTPS only in production. The current temporary listener on port 8080 is plain HTTP and must not be exposed to Aloha over the public internet with the Bearer token. Configure a TLS reverse proxy/domain or another authenticated encrypted transport before enabling the Aloha sender.
- Header: `Authorization: Bearer <dedicated-secret>`.
- Secret is configured on the Stockholm host as `ALOHABOT_ALOHA_INGEST_TOKEN`; it must never be embedded in browser JavaScript, committed to GitHub, or logged.
- Request body is JSON, schema version `1.0`.
- Maximum 100 matches per request.
- All timestamps must include a timezone; UTC (`Z`) is recommended.
- Repeated requests are safe: same source match ID and same source update timestamp/payload are counted as duplicates. Older match updates are rejected as stale and cannot overwrite newer state.
- A new send adds or updates the submitted matches. It does **not** silently clear other queued matches.
- To explicitly remove one previously submitted match, use the authenticated DELETE endpoint below.

## Request example

```json
{
  "schema_version": "1.0",
  "batch_id": "aloha-selection-20261214-001",
  "generated_at_utc": "2026-12-14T23:33:00Z",
  "matches": [
    {
      "source_match_id": "aloha-match-12345",
      "selection_order": 1,
      "competition": "MLS",
      "competition_id": "253",
      "home": { "name": "Inter Miami", "source_team_id": "team-home", "logo_url": null },
      "away": { "name": "Orlando City", "source_team_id": "team-away", "logo_url": null },
      "kickoff_utc": "2026-12-14T23:00:00Z",
      "status": "live",
      "elapsed_minute": 32,
      "added_time": null,
      "score": { "home": 0, "away": 0 },
      "red_cards": { "home": 0, "away": 0 },
      "yellow_cards": { "home": 1, "away": 2 },
      "goal_events": [],
      "updated_at_utc": "2026-12-14T23:32:10Z"
    }
  ]
}
```

The example is illustrative, not live match data. IDs are Aloha source IDs, not Polymarket IDs. Polymarket event/market/token mapping is a separate verified step and must never be inferred from team names alone.

## Successful response

The endpoint returns `status: accepted` and counts for `inserted`, `updated`, `duplicates`, and `stale`. The match data is persisted to SQLite before success is returned. The dashboard and WebSocket snapshot are then refreshed.

## Explicit removal

`DELETE /api/v1/integration/aloha/matches/{source_match_id}`

Uses the same Bearer token. It removes only the named queued match and records an audit event. It does not delete trading history or positions.

## Dashboard behavior

- `GET /api/v1/dashboard` includes `selected_matches` in Aloha selection order.
- `next_match` is the first queued match not marked full-time, finished, cancelled, or abandoned.
- Match ingestion is **not** an authorization to trade. Eligibility logic and paper-trading execution are separate future milestones and remain disabled.
- Unknown or incomplete match state must never be treated as eligible.

## What must be built on the Aloha side

The Aloha-side work is only a sender:
1. Read the user's currently selected matches from the existing Aloha selection/favorites state.
2. On the user's explicit Send action, map those records to the JSON contract above.
3. POST the batch to the Stockholm endpoint with the Bearer token held server-side (never expose it in the browser).
4. Surface accepted/error response to the user. Keep the token in Aloha's server-side environment; the browser must call Aloha's own backend, never Stockholm directly with the secret.
5. Track the source match IDs already sent. If the user removes a match from the Aloha selection, call the authenticated Stockholm DELETE endpoint for that ID; a new POST is additive and does not clear older queued matches.

Before building that sender, inspect the existing Aloha architecture and decide where a server-side request can be made securely. Do not modify Elefant schema/data and do not add trading logic to Aloha.

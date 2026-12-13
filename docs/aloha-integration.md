# Aloha → Aloha-Bot integration contract (draft)

Status: **discovery draft — not deployed**.

This integration is strictly read-only from the bot's perspective. Aloha remains the source of truth for the user's manually selected/favorited matches and live match state. The bot must not add/remove favorites, write to Aloha, or write to Elefant.

## Implementation order

1. Inspect the existing Aloha/AlohaLive API and authentication on the Frankfurt host.
2. Reuse an existing read-only endpoint if it exposes the required fields and selected-match list.
3. Only if no suitable endpoint exists, add a separate, isolated, authenticated read-only adapter on the Aloha host after reviewing the exact change. Do not modify AlohaScan behavior or Elefant schema/data.
4. Implement the Stockholm consumer and validate freshness, schema, authentication, and match identity.
5. Connect the validated feed to eligibility checks only after end-to-end tests.

## Proposed logical resource

The following is a **proposed contract**, not a claim that this route already exists:

`GET /api/integrations/aloha-bot/v1/selected-matches`

- HTTPS only.
- Read-only GET.
- Dedicated bearer credential stored only in server-side environment/configuration; never sent to the browser or logged.
- Restrict ingress to the Stockholm bot server IP where network configuration permits.
- No Aloha or Elefant credentials are copied to Stockholm.
- No mutation endpoints are provided to the bot.

## Proposed response

```json
{
  "schema_version": "1.0",
  "generated_at_utc": "2026-12-13T22:00:00Z",
  "sequence": 12345,
  "matches": [
    {
      "source": "aloha",
      "source_match_id": "opaque-source-id",
      "selection_order": 1,
      "selected": true,
      "competition": "Competition name",
      "home": { "name": "Home team", "source_team_id": "opaque-home-id" },
      "away": { "name": "Away team", "source_team_id": "opaque-away-id" },
      "kickoff_utc": "2026-12-13T20:00:00Z",
      "status": "live",
      "elapsed_minute": 37,
      "score": { "home": 0, "away": 0 },
      "red_cards": { "home": 0, "away": 0 },
      "updated_at_utc": "2026-12-13T20:37:12Z"
    }
  ]
}
```

All IDs are source identifiers, not Polymarket IDs. Polymarket event/market/token mapping is a separate verified step and must never be inferred from team names alone.

## Data rules

- Return only matches currently selected by the user in Aloha; preserve the user's selection order.
- Include live and upcoming selected matches if the source has them; the bot applies its own eligibility rules.
- Use explicit UTC timestamps.
- `elapsed_minute` must be null when unknown; do not estimate it from kickoff time.
- Score and red-card counts must be explicit integers or null when unavailable.
- `updated_at_utc` describes the source match-state update; `generated_at_utc` describes the response snapshot.
- `sequence` must increase when the selected-match snapshot changes, if the source can provide it.
- Unknown status, missing score, missing red-card state, stale updates, or authentication failure make a match **not eligible** for a new entry.
- Stockholm must deduplicate repeated snapshots using source match ID and update/sequence metadata.

## Minimum validation before use

- Authenticated request succeeds from Stockholm; unauthenticated request is rejected.
- Only selected matches are returned.
- A match removed from favorites disappears from the next snapshot.
- Score, minute, red cards, status, and timestamps match Aloha's displayed source data.
- Stale or unavailable data is marked degraded and blocks new entries.
- No write path to Aloha or Elefant exists from the bot integration.
- Network/API failure never causes the bot to guess match state or open a position.

## Open discovery items

The exact existing Aloha base URL, route, authentication mechanism, favorite-list source, field names, update cadence, and whether a separate adapter is needed remain unverified. Resolve these by read-only inspection on the Frankfurt host before implementing the source side.

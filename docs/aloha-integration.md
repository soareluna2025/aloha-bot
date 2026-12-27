# AlohaScan → Aloha-Bot integration

Status: **receiver aligned with the live AlohaScan sender contract.**

AlohaScan is the source of truth for manually selected matches. Aloha-Bot receives the original AlohaScan JSON contract, stores that payload in SQLite, and derives a separate dashboard representation. AlohaScan and Elefant are not modified.

## Push endpoint

`POST /api/v1/integration/aloha/matches`

- Header: `Authorization: Bearer <dedicated-secret>`.
- Secret is configured on Stockholm as `ALOHABOT_ALOHA_INGEST_TOKEN`; it must never be embedded in browser JavaScript, committed to GitHub, or logged.
- Request body uses schema version `1.0`.
- AlohaScan currently sends `schema_version`, `generated_at_utc`, and `matches`; it does not send `batch_id` or `selection_order`. Both are therefore optional/receiver-managed.
- Maximum 100 matches per request; the current sender sends batches of up to 50.
- All timestamps must include a timezone; UTC (`Z`) is recommended.
- `source_match_id` must equal the string form of `source.fixture_id`.
- Repeated requests are safe: same source match ID and same source update timestamp/payload are counted as duplicates. Older match updates cannot overwrite newer state.
- Updating a match preserves its local database order. AlohaScan does not provide a selection-order field.
- A new send adds or updates submitted matches. It does not silently clear other queued matches.
- To explicitly remove one previously submitted match, use the authenticated DELETE endpoint below.

## Actual AlohaScan match shape

The receiver accepts the fields sent by AlohaScan's `fromPick()` and `applyFixture()` functions:

```json
{
  "source_match_id": "12345",
  "source": { "provider": "api-football", "fixture_id": 12345 },
  "competition": { "id": 253, "name": "MLS", "country": "USA" },
  "home_team": { "id": 9568, "name": "Inter Miami", "logo": "https://example.test/home.png", "country": "USA", "country_code": "US" },
  "away_team": { "id": 193, "name": "Orlando City", "logo": "https://example.test/away.png", "country": "USA", "country_code": "US" },
  "lambda_total": 2.37,
  "lambda_v2_total": 3.42,
  "action": { "average": 0.67, "points": 10, "shots_on_target": 2, "other_shots": 2, "corners": 2 },
  "kickoff_utc": "2026-12-14T23:00:00Z",
  "pick": { "market": "over_0_5", "probability": 0.91 },
  "status": "live",
  "status_short": "1H",
  "score": { "home": 1, "away": 0 },
  "minute": 32,
  "added_time": 2,
  "cards": { "home_yellow": 1, "away_yellow": 2, "home_red": 0, "away_red": 1 },
  "goals": [
    { "team": "home", "player": "Player", "minute": 18, "extra_minute": null, "type": "Normal Goal" }
  ],
  "updated_at_utc": "2026-12-14T23:32:10Z"
}
```

This is a structural example, not live match data. Optional values can be null. The receiver permits additional fields so compatible future AlohaScan additions do not immediately break ingestion.

## Field mapping for the dashboard

The original AlohaScan payload is retained in SQLite. The dashboard gets a derived view:

- `home_team.name` / `away_team.name` → `home.name` / `away.name`
- `home_team.country` / `away_team.country` and optional ISO `country_code` → per-team country metadata used for match-card flags. For domestic fixtures only, if team country is absent, the receiver may use `competition.country`; international fixtures require actual per-team country metadata.
- Top-level `lambda_total` → `lambda_total`; it remains a separate original field and is never `pick.probability`/`p_cal`.
- Top-level `lambda_v2_total` → `lambda_v2_total`; this is the exact Lambda V2 Total supplied by AlohaScan. The Bot stores and displays it without calculation or substitution.
- Both non-null Lambda fields are preserved across subsequent live snapshots. If initially null, the first later non-null value is accepted and then preserved.
- `action` (null before kick-off, after the match, or without live statistics) → `action`. `average` = (3 × shots on target + other shots + corners, both teams) ÷ the match minute, at least 15; calculated by AlohaScan. The bot buys the eligible match with the highest `average`; only at equal averages the highest `lambda_total` decides. A match without `action` comes last.
- `competition.name` → `competition`
- `minute` → `elapsed_minute`
- `cards.home_red` / `cards.away_red` → `red_cards.home` / `red_cards.away`
- Yellow cards are mapped in the same way.
- `goals`, `score`, `status`, `kickoff_utc`, and source match ID are preserved for dashboard use.

## Explicit removal

`DELETE /api/v1/integration/aloha/matches/{source_match_id}`

Uses the same Bearer token. It removes only the named queued match and records an audit event. It does not delete trading history or positions.

## Dashboard behavior

- `GET /api/v1/dashboard` includes `selected_matches` in kickoff order, with stable local insertion order as a tie-breaker.
- `next_match` is the earliest queued match not marked full-time, finished, cancelled, or abandoned.
- Match ingestion is not an authorization to trade. Eligibility logic and paper-trading execution remain separate future milestones and disabled.
- Unknown or incomplete match state must never be treated as eligible.

## Security and deployment

The receiver listens on the Stockholm Tailscale address. The AlohaScan sender must connect over the private Tailscale network and use the server-side Bearer token. Do not expose the token to browser code or send it over public plaintext HTTP. The existing sender's URL allowlist must explicitly permit only the configured private Tailscale endpoint before the sender is enabled; AlohaScan code is not changed in this branch.

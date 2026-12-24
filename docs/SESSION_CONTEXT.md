# Aloha-Bot — Persistent Session Context

Last reviewed: 2026-12-15

This document is the handoff record for future work. Read it before changing code or asking the user to repeat project context.

## CURRENT AUTHORITY — 2026-12-15

The active branch is `fix/audit-critical-polymarket`, latest code-bearing commit `4e33ff55e11395651cc907f81015901bee874305`; documentation-only commits follow. The user's latest confirmed strategy is in section 29 and overrides all earlier strategy descriptions in sections 1–28. Sections 1–28 also contain historical implementation/status snapshots; the current implementation state is in sections 31–32, and older 'not implemented' statements must not be read as current. The only Lambda field permitted in Aloha-Bot is static, informational `lambda_total`; all `lambda_v2_total`, `lambda_home` and `lambda_away` references in older sections are historical and superseded. The entry minute rule is strictly below 70, not 50. Telegram's worker/outbox and authorized-ID inbound PAPER commands are implemented and CI-tested but are not configured or live-verified. The persistent PAPER state machine is wired to the automatic Aloha-selected-match monitor and token-protected control API; it remains idle until a virtual balance and a control credential are configured. Real account APIs, signed orders, claims and withdrawals remain unimplemented and disabled. No Production or TEST deployment, wallet setup, real order or withdrawal is authorized. AlohaScan is outside the work scope and must not be accessed or changed.

## 1. User's objective and system boundary

The immediate objective is a reliable, automatic AlohaScan → Aloha-Bot match feed:

1. The user manually selects matches in AlohaScan (the "Ponturi" area).
2. The user presses the existing send/forward action.
3. AlohaScan sends the selected matches to Aloha-Bot.
4. Aloha-Bot receives, stores, correlates, and displays those matches.
5. Subsequent sender updates refresh live match fields automatically. The user must not manually enter fixture IDs or re-add matches in Aloha-Bot.

AlohaScan is the source of truth for which matches are selected. Correlation key is the stable football `fixture_id`, represented in the receiver as `source_match_id = str(source.fixture_id)`. This must work for every future manually selected fixture, not a hardcoded list of IDs.

**Current user instruction:** do not access, inspect, change, restart, or otherwise work on the AlohaScan/Frankfurt server until the user explicitly authorizes it. Finish and validate the Aloha-Bot side first. Do not change Lambda/xG calculation, AlohaScan selection behavior, or unrelated AlohaScan code.

Aloha-Bot must not independently discover or add matches. The integration API is a messenger/receiver, not a match-selection engine.

## 2. Infrastructure and working locations

- Aloha-Bot host: Stockholm, Sweden.
- Aloha-Bot checkout on host: `/home/alohabot/aloha-bot`.
- systemd service: `aloha-bot-api.service`.
- API process: Uvicorn, `backend.app.main:app`, port 8080 internally.
- Persistent SQLite DB: `/var/lib/aloha-bot/aloha-bot.sqlite3`.
- Environment file: `/etc/aloha-bot/aloha-bot.env`.
- Stockholm Tailscale address: `100.119.133.60`.
- AlohaScan/Frankfurt Tailscale address (reference only; do not connect without permission): `100.125.147.73`.
- Stockholm NGINX exposes the API through port 8080 on the private network; the AlohaScan sender is expected to use the configured private Tailscale URL.
- Auth setting: `ALOHABOT_ALOHA_INGEST_TOKEN` on Stockholm. Never print, commit, or expose its value.

For any future Termius instruction: label it **STOCKHOLM (Suedia)** or **FRANKFURT (Germania)**, use one physical command line only, and give one command per message. Do not give Frankfurt commands until authorized.

## 3. Repository and exact source reviewed

GitHub repository: `soareluna2025/aloha-bot`.

The default `main` branch is not the active backend integration branch; its tree is only the initial dashboard/docs subset. The relevant branch is:

- Branch: `fix/aloha-scan-payload-adapter`
- Commit reviewed: `19ef6045c470687b6f22b8c5bbb55cc0af5fb568`
- The server was previously observed detached at this same commit, with modified tracked files and backup files present. Do not run reset, checkout, pull, or destructive Git commands on the server.
- Other branches seen: `feat/aloha-match-ingestion`, `feat/backend-sqlite-foundation`, `main`.

Source files reread on the integration branch before writing this context:

- `backend/app/aloha.py`
- `backend/app/db.py`
- `backend/app/main.py`
- `backend/tests/test_aloha_api.py`
- `backend/tests/test_db.py`
- `frontend/assets/js/app.js`
- `frontend/index.html`
- `docs/aloha-integration.md`
- `docs/dashboard-api.md`
- `README.md`, `backend/README.md`, `.env.example`, `deploy/aloha-bot.service`

Important: the GitHub branch source and the previously inspected live server working tree are not fully identical. The live server was previously observed to contain a `lambda_total` dashboard mapping and a frontend `λ` display, but those changes are not present in the GitHub branch files fetched at commit `19ef604...`. Treat this as a source/deployment divergence to reconcile, not as proof that the committed repository already contains those changes. Preserve live modifications; inspect diffs before any deployment.

## 4. Receiver contract and current implementation

### Endpoint and authentication

- `POST /api/v1/integration/aloha/matches`
- Header: `Authorization: Bearer <ALOHABOT_ALOHA_INGEST_TOKEN>`
- Body: schema version `1.0`, `generated_at_utc`, and `matches`.
- `batch_id` is optional; the current sender may omit it.
- Maximum 100 matches per batch.
- Timestamps must include timezone information.
- Receiver validates `source_match_id == str(source.fixture_id)`.
- `DELETE /api/v1/integration/aloha/matches/{source_match_id}` removes one explicitly removed selection.
- `GET /api/v1/dashboard` returns the dashboard snapshot.
- `WS /ws/dashboard` pushes a fresh snapshot after ingestion and every 15 seconds.

`backend/app/main.py` validates the Bearer token using constant-time `hmac.compare_digest`, validates timestamps and fixture identity, normalizes timestamps to UTC, persists through `DB.ingest_aloha_matches()`, then broadcasts the dashboard snapshot.

### Payload schema

`backend/app/aloha.py` defines Pydantic models for source, competition, teams, pick, score, cards, goals, match and batch. Models use `extra="allow"`, so additional sender fields are accepted and retained in the serialized match payload. The current model explicitly defines `pick.probability` as AlohaScan's `p_cal` scale; it is **not Lambda**.

Expected match fields include:
- `source_match_id`
- `source.provider`, `source.fixture_id`
- `competition.id/name/country`
- `home_team`, `away_team`
- `kickoff_utc`
- `pick`
- `status`, `status_short`
- `score.home/away`
- `minute`, `added_time`
- `cards.home_yellow/away_yellow/home_red/away_red`
- `goals[]`
- `updated_at_utc`
- `lambda_total` is expected as a top-level AlohaScan field; it is currently accepted as an extra field, not explicitly declared in the Pydantic model on the reviewed branch.

### Persistence and update semantics

SQLite schema version is 2. The key table is `selected_matches`, keyed by `source_match_id`, with local `selection_order`, original `payload_json`, source update timestamp and receive timestamp. `match_feed_snapshots` stores historical incoming snapshots; `audit_log` records ingest/removal events.

`Database.ingest_aloha_matches()`:
- inserts previously unseen fixture IDs;
- updates an existing fixture while retaining its local selection order;
- counts an identical payload with identical source timestamp as duplicate;
- rejects an older source timestamp as stale;
- stores the complete incoming JSON payload;
- does not clear unrelated selected matches when a new batch arrives.

`remove_selected_match()` deletes only the selected match and writes an audit event. It does not delete trading history or positions.

The dashboard maps the selected payload into a display shape. In the reviewed GitHub source, `_dashboard_match()` maps teams, competition, minute, score, cards, goals, pick and timestamps, but **does not map `lambda_total`**. The previously inspected live server version reportedly did map it. Reconcile this divergence.

### Frontend

The dashboard is mobile-first and served by the same FastAPI process. It polls `/api/v1/dashboard` every 15 seconds and also listens to `/ws/dashboard`. The match cards show team names, competition, status, minute and score.

In the reviewed GitHub branch, `frontend/assets/js/app.js` does not render `lambda_total`; the earlier live server inspection found a `.match-lambda` element and a renderer for `item.lambda_total`. This is another repository-vs-live divergence to resolve before claiming the committed source is complete.

## 5. What has been confirmed operationally in prior work

The following observations were made from the Stockholm host in the previous session:

- API service was running as `aloha-bot-api.service`.
- SQLite database path was `/var/lib/aloha-bot/aloha-bot.sqlite3`.
- The Aloha ingestion endpoint accepted an authenticated empty test batch with HTTP 200. This confirms endpoint/auth/envelope connectivity only; it does not prove a real match payload was correctly ingested.
- Six selected fixture records were present in the Stockholm DB:
  - 1585868 Vanspor FK – Esenler Erokspor
  - 1584498 Gaziantep FK – Beşiktaş
  - 1548579 NK Lokomotiva Zagreb – Dinamo Zagreb
  - 1550227 Atalanta – Genoa
  - 1560103 Teplice – Sparta Praha
  - 1612300 Pyramids FC – National Bank of Egypt
- All six stored records had `lambda_total: null`.
- Earlier live UI inspection showed a Lambda display expression equivalent to `item.lambda_total == null ? "λ —" : "λ " + Number(item.lambda_total).toFixed(2)`.
- Do not infer successful end-to-end synchronization from the empty-batch test or from the presence of the six DB rows.

## 6. AlohaScan sender findings already established (reference only; no further Frankfurt access)

These details were inspected earlier from the AlohaScan code before the user prohibited further AlohaScan work:

- Sender code: `api/utils/transmit-core.js`.
- `fromPick(p)` builds the outgoing match and includes `lambda_total: p.lambda_total ?? null`.
- `applyFixture(prev, m)` merges live fixture data over the previous record, preserving fields such as the original Lambda unless explicitly overwritten.
- Sender pushes batches using `schema_version: '1.0'`, `generated_at_utc`, and `matches`.
- The transmitter sync loop was observed to run immediately and then every 10 seconds.
- Sender HTTP endpoint is `POST {TRANSMIT_BASE_URL}/api/v1/integration/aloha/matches`.
- The sender's selection list is driven by the user's manual picks; do not hardcode fixture IDs.
- A prior bug was identified in sender `add(picks)`: an existing active fixture did not refresh its stored payload when a later pick contained a non-null `lambda_total`; its upsert only handled the removing state. A local patch was applied on Frankfurt to update an active stored row's Lambda when it was previously missing. The patch passed `node --check` and PM2 `alohascan` restarted successfully. Backup created: `api/utils/transmit-core.js.pre-lambda-refresh.bak`.
- The user subsequently prohibited any further AlohaScan access. Do not test, change, restart or inspect Frankfurt without explicit permission.
- That sender patch is not proof of end-to-end success. It must not be described as fully validated.

## 7. Critical Lambda rules

- Lambda is a pre-match metric calculated by AlohaScan and transmitted to Aloha-Bot.
- It is informational in Aloha-Bot; it must not influence the trading entry decision or market filters.
- Do not substitute `pick.probability`, `p_cal`, `p_poisson`, or any other probability for `lambda_total`.
- Preserve the original non-null Lambda received for a fixture across subsequent live updates. If the first payload has Lambda null and a later legitimate sender update supplies a non-null Lambda, fill it once; after a non-null value has been stored, subsequent live snapshots must not replace it.
- Keep Lambda as a top-level match field, not nested under `pick`.
- Dashboard should display it consistently for every selected match.

## 8. Required Aloha-Bot work, in priority order

1. **Reconcile source vs deployed tree.** On Stockholm only, compare `git status`, current HEAD, and diffs for the files already changed locally. Do not reset or discard any working-tree modifications. Ensure the intended integration branch and live server code are understood before deployment.
2. **Make Lambda mapping explicit and durable.** Add an optional numeric `lambda_total` field to the Aloha match model (or validate it deliberately as an allowed top-level field); map it from stored payload to each dashboard match; render it in each match card. Never use `pick.probability` as a fallback.
3. **Preserve Lambda across live updates.** When updating a stored fixture payload, merge the prior non-null `lambda_total` into the new payload. If previous Lambda is null and incoming Lambda becomes non-null, accept the new value. Once non-null, preserve it. This rule must be covered by tests.
4. **Test receiver behavior.** Extend API/database tests with a real-shaped payload that includes top-level `lambda_total`. Test insert, duplicate, newer live update (minute/score/cards/goals/status), stale rejection, stable selection order, Lambda persistence, and explicit deletion. Confirm extra sender fields remain safe.
5. **Validate actual automatic feed.** After Bot code is correct, perform one real user-selected fixture send and verify the POST response, SQLite payload, dashboard JSON and visible card. Then verify a subsequent live update changes live fields while Lambda stays fixed. Test a newly selected fixture too, proving there are no hardcoded IDs.
6. **Check operational reliability.** Verify service health, token configuration without printing the secret, network reachability, API response/error logging, and WebSocket/poll refresh. A successful empty POST alone is insufficient.
7. Keep trade execution disabled until its own safeguards and integrations are implemented and separately validated.

## 9. Historical strategy summary — superseded by section 29

This section records an earlier draft only. It is not an active implementation specification. The current strategy is the complete user-confirmed specification in section 29: live score 0-0, no red card, minute strictly below 70, full-match Over 0.5 YES, entry ceiling 85¢ with FOK, one global position, full available balance including fees, sell attempt at Bid ≥99¢, hold to resolution if not sold, persistent loss stop, reconciliation, and the 10-closed-trade withdrawal check. Do not implement the older 50-minute threshold from this historical section. Execution remains disabled.

## 10. Dashboard product requirements

Keep the admin interface simple and functional. The agreed dashboard sections are:
- Bot START/STOP controls only.
- Available capital, capital locked in position, net profit.
- Active position.
- Next manually selected Aloha match / selected match queue.
- Operations history.
- Connectivity status for Polymarket, Aloha API, Telegram and SQLite.

No decorative charts, animations, unnecessary statistics, or invented values. Unknown data must display as unknown/em dash, never fabricated. Backend remains authoritative for control availability.

## 11. Current implementation status and definition of done

Implemented in the reviewed receiver:
- Authenticated batch endpoint.
- Stable fixture ID validation.
- Pydantic payload parsing with forward-compatible extra fields.
- SQLite persistence and idempotent duplicate/stale handling.
- Stable local selection order on updates.
- Explicit match removal.
- Dashboard REST and WebSocket refresh.
- Trading START/STOP endpoints intentionally disabled (HTTP 409).

Not yet proven end-to-end:
- Every manual send from AlohaScan reaches the Bot automatically for arbitrary future fixtures.
- Subsequent sender refreshes reliably reach the Bot and update live fields.
- Top-level Lambda is carried through, mapped, preserved, and displayed in the committed branch.
- Runtime working tree and GitHub branch contain the same intended code.
- A real fixture has been followed through sender → network → API → SQLite → dashboard.

The integration is complete only when a newly selected real fixture appears in Aloha-Bot with the correct fixture identity and original Lambda, then a later live update changes minute/score/cards/status while preserving that Lambda, without any manual Bot action.

## 12. Working rules for future sessions

- Read this file first, then reread the actual current branch and relevant source before editing.
- Do not assume the previous chat's claimed changes are committed or deployed; verify current Git state and source.
- Never say a test passed unless it was actually run and its result was observed.
- Never claim the integration is fixed based only on an empty test batch, a DB row, or a code path.
- Do not ask the user to repeat facts already recorded here.
- Do not touch AlohaScan/Frankfurt unless the user explicitly authorizes it.
- Do not change trading rules, Polymarket filters, capital rules, or unrelated services while completing the ingestion/display integration.


## 13. Full Aloha-Bot project roadmap — mandatory scope for every new chat

The project is not limited to the AlohaScan match-feed integration. The complete Aloha-Bot objective has four connected workstreams, all to be completed on **STOCKHOLM (Suedia)**. Do not omit Polymarket or Telegram when summarizing the project or planning future sessions.

### Workstream A — AlohaScan match feed and dashboard data
Complete the receiver, persistence, immutable Lambda handling, live updates, and real-fixture end-to-end validation described in sections 1–8. This is the first implementation milestone because the Bot needs the manually selected match queue and live match state before it can safely evaluate entries.

### Workstream B — Polymarket API integration
Connect Aloha-Bot to the official Polymarket interfaces required for the intended Over 0.5 YES workflow. Before enabling trading, implement and validate:
- Read-only market/event discovery and matching for the already selected football fixture; the Bot must not independently choose football matches or add events to the user's queue.
- Market/token identification for the correct Over 0.5 YES outcome, with robust fixture-to-market correlation and checks that prevent trading the wrong event or outcome.
- Live market data needed to read the executable price and order book/liquidity; do not treat a displayed midpoint or stale quote as an executable fill price.
- Authenticated account connectivity and safe access to the relevant wallet/account configuration. Never expose private keys, API secrets, signatures, or tokens in logs, chat, commits, or dashboard output.
- Balance/available-funds and open-position visibility, order submission, order status/fill reconciliation, cancellation where appropriate, and trade history/accounting.
- Idempotency and recovery for timeouts, duplicate requests, partial fills, service restarts, and uncertain order outcomes. Never submit a second order merely because the first response timed out.
- Verify the effective entry price is at or below 85¢ before submitting; confirm actual fill price and quantity after execution. If the required market, outcome, price, liquidity, or account state cannot be verified, skip safely.
- Keep the integration in read-only/paper mode until API connectivity, market mapping, order lifecycle, balance reconciliation, and recovery tests pass. Real-money execution remains disabled until the user explicitly authorizes activation after validation.

Use official current Polymarket API documentation as the implementation reference when this workstream begins. Confirm the current API endpoints, authentication/signing method, and trading requirements at that time rather than relying on assumptions or old examples.

### Workstream C — Telegram notification bot
Create and connect a dedicated Telegram bot for Aloha-Bot. Store its bot token and chat/recipient configuration only in the Stockholm environment file or another protected secret store; never commit or print secrets. Implement and test notifications for:
- Bot started and stopped, including unexpected service shutdown/restart where detectable.
- Polymarket, Aloha feed, Telegram, and SQLite connectivity failures and recovery.
- A manually selected match becoming the next eligible item, and reasons a match is skipped.
- Entry intent, submitted order, confirmed fill, fill price/size, and order failure or cancellation.
- Position state, settlement/result, profit or loss, and sequence stop after a losing trade.
- Critical exceptions, reconciliation mismatches, and safety lockouts.

Provide a minimal command interface only where useful and safe (for example status and explicit start/stop if later authorized). Telegram must not bypass server-side risk checks or silently change the trading strategy. Test delivery, invalid credentials, network failure, duplicate notifications, and restart behavior. Do not claim the Telegram bot exists or is connected until a real test message is received and verified.

### Workstream D — Trading engine and safe execution
Implement the strategy in section 9 only after A–C provide reliable match, market, and notification foundations:
- One active position at a time; process the user's manually selected matches sequentially.
- Over 0.5 YES; maximum effective entry price 85¢.
- Use 100% of available capital for each sequential entry (compounding), subject to validated execution safeguards.
- Entry eligibility follows section 29: score 0-0, no red card, and minute strictly below 70. This supersedes all historical 50-minute references.
- Stop the sequence after one losing trade.
- Lambda remains display-only and must never become a trading signal.
- Persist a durable state machine and ledger so restart/recovery cannot duplicate an entry or lose track of capital, orders, positions, or settlement.

### Required implementation order
1. Finish and validate Aloha-Bot's AlohaScan receiver, Lambda display/preservation, and automatic live updates.
2. Integrate Polymarket APIs in read-only mode; validate fixture-to-market mapping, prices, balances and account connectivity.
3. Create the Telegram bot; verify real message delivery and operational alerts.
4. Implement paper trading and the complete order/position/settlement state machine, including idempotency, accounting and recovery.
5. Run end-to-end tests across Aloha feed, Polymarket, Telegram, SQLite and dashboard.
6. Only after all checks pass, ask the user for explicit authorization before enabling real-money trading.
7. Finish the dashboard to the agreed minimal specification in section 10, showing real connectivity for Polymarket, Aloha API, Telegram and SQLite.

### New-chat startup checklist — mandatory
At the beginning of **every new chat about Aloha-Bot**, first open and read this exact file from the active GitHub branch:
`docs/SESSION_CONTEXT.md` on `fix/audit-critical-polymarket`.
Then inspect the relevant current repository source before proposing edits. Start by stating the full project scope (Aloha feed, Polymarket API integration, Telegram bot, trading engine/safety, dashboard) and the exact current milestone. Conversation memory is not a substitute for reading this file. Do not make the user remind you that Polymarket APIs and Telegram are part of the project.


## 14. Newly confirmed match-card UI requirements — flags and real Lambda

The user has explicitly added two acceptance requirements for the Aloha-Bot match interface. These are part of the AlohaScan → Aloha-Bot integration milestone, not cosmetic follow-up work.

### Team country flags — every side, every fixture
- Every selected match card must show the correct country flag for both home and away teams, for every future fixture/competition represented in the feed.
- The user specifically reported that flags are missing for Czech Republic teams while flags appear for teams/competitions associated with Italy, Egypt, Turkey and Croatia. Czech Republic is a required regression case.
- Do not hardcode a short list of team names or leagues. Resolve flags from actual per-team country metadata, preferably a stable ISO 3166-1 alpha-2 code; support country names/aliases only through an explicit, tested normalization layer.
- Preserve the original team identity and any country metadata from the incoming Aloha payload through Pydantic parsing, SQLite storage, dashboard serialization and frontend rendering. The current reviewed dashboard mapper only returns team name and logo, so additional team country fields would currently be dropped from the dashboard response.
- Do not infer a club's nationality from a competition country when that can be wrong (for example, international competitions). If the sender does not provide enough reliable team-country metadata, document that exact upstream contract gap and do not display a knowingly incorrect flag. The user must not be shown placeholder flags that falsely imply correct country data.
- Verify with real payloads covering Czech Republic, Italy, Egypt, Turkey and Croatia, plus a cross-border competition case where home and away teams have different countries.

### Real Lambda value on each match card
- The match card must display the actual pre-match lambda_total received from AlohaScan, not a decorative or calculated UI placeholder.
- Trace the same fixture's value end-to-end: Lambda source value in AlohaScan payload → authenticated receiver → SQLite stored JSON → dashboard JSON → frontend card.
- The reviewed GitHub branch currently does not map lambda_total in the dashboard mapper and its frontend app.js does not render a Lambda field. The model accepts extra fields, but acceptance in the request alone is not sufficient.
- Implement explicit validation/mapping and render a numeric value only when a real numeric value exists. Never substitute pick.probability, p_cal, p_poisson, a team-average, or a fabricated number.
- Preserve a previously stored non-null lambda_total across later live snapshots. If an initial snapshot is null and a later valid update contains a number, accept it once; after that, keep the original value.
- A card showing λ — is a data-path failure to investigate, not an acceptable final result when the source has a real Lambda value.

### Acceptance evidence
- Use a real selected fixture, not only mocked UI data or an empty test batch.
- Verify raw authenticated ingestion result, stored SQLite payload, /api/v1/dashboard response and rendered browser card for both teams' flags and the exact Lambda number.
- Send/observe a later live update: score, minute, cards, goals and status may change; team identities, correct flags and original non-null Lambda must remain correct.
- Test a Czech fixture specifically and at least one match where team countries differ from the competition's country.


## 15. Implementation progress — 2026-12-14 (repository changes; deployment/tests still pending)

The following changes were committed to branch fix/aloha-scan-payload-adapter after inspecting the current receiver, frontend, tests and integration contract:

- backend/app/aloha.py: TeamRef now explicitly accepts optional team country and ISO alpha-2 country_code; AlohaMatch now explicitly validates optional top-level lambda_total as a non-negative numeric value (maximum 20).
- backend/app/db.py: dashboard output now includes top-level lambda_total and per-team country/country_code. Team country uses explicit team metadata first and competition.country as a domestic-competition fallback. Existing selected-match updates preserve a previously non-null lambda_total; an initial null can be filled by a later non-null value.
- frontend/assets/js/app.js and frontend/assets/css/app.css: match cards now render a country flag for each side when a valid country code/name is available and display the received numeric Lambda as λ 0.00; null remains λ — and is not replaced with p_cal or another metric. Country-name normalization includes Czech Republic/Czechia and a broad list of API-Football country aliases.
- backend/tests/test_aloha_api.py: added a Czech First League fixture (Slavia Prague–Sparta Prague), Lambda mapping/preservation assertions, a late-Lambda fill-once test and a domestic competition-country fallback test.
- docs/aloha-integration.md: documented optional team-country metadata, domestic fallback and top-level Lambda mapping.

Important source-contract limitation: the currently documented AlohaScan payload example has team objects with id/name/logo only; it has competition.country but no per-team country. The Bot can correctly use competition.country for domestic fixtures, and can use team.country/team.country_code when supplied. For cross-border competitions where team countries differ, the current sender contract does not provide enough information to guarantee both flags. Do not silently use the competition country for both sides in such a match. Full cross-border coverage requires an authoritative per-team country field from the sender or a separately approved team-metadata source. Do not access or modify Frankfurt without explicit user approval.

The separate Lambda application repository inspected was soareluna2025/cartelinho, branch feat/lambda-stage2-isolated-db. Its current branch tree contains no SESSION_CONTEXT.md. Relevant docs read: lambda-experimental/docs/API_CONTRACT.md and lambda-experimental/docs/MLS_DASHBOARD_MAPPING.md, plus the frontend and MLS screens source. That app is an MLS-only Lambda dashboard; its API contract explicitly distinguishes historical-goals compatibility fields from scheduled-fixture forecast_lambda_30d. Do not substitute any Lambda app overview/historical field for the exact AlohaScan match-level lambda_total in Aloha-Bot.

Not yet verified: Python tests have not been executed in this session; JavaScript browser rendering has not been observed; no changes have been deployed to Stockholm; no real fixture has been traced through the live feed. GitHub commits are repository changes only. Next steps: inspect the latest branch source for consistency, run backend and browser tests in CI or on Stockholm without destructive Git operations, inspect the live Stockholm working-tree diff before deployment, then validate one real Czech domestic fixture and one cross-border fixture if the sender supplies team-country metadata. Only after the Aloha feed, flags and original Lambda are verified end-to-end should work proceed to Polymarket API integration and Telegram.


## 16. Verification update — 2026-12-14

- GitHub Actions workflow `Aloha-Bot backend tests` ran for commit `0a22f14b6ad6a550968000dd1b7dcfc7752a47a3` and completed with conclusion `success`.
- The workflow's backend compile step passed and its backend test step passed, including the newly added Czech fixture, country fallback and Lambda persistence tests.
- This workflow does not establish that the browser JavaScript rendered correctly on an iPhone or that the code is installed on Stockholm. Frontend/browser rendering remains unverified.
- No production deployment was performed. No Frankfurt/AlohaScan access was performed.
- The next operational milestone is to inspect the existing Stockholm working tree and compare it safely with the updated GitHub branch; only then plan a non-destructive deployment and perform real-feed verification. Do not run git reset/checkout/pull or overwrite local changes without first reviewing them.


## 17. User's explicit working authorization and correction — 2026-12-14

The user has now explicitly clarified the repository and server access boundaries:

- **AlohaScan / Scanner V2 repository:** read-only inspection is authorized. You may inspect its sender implementation, configured destination URL (without exposing secrets), payload construction, sync behavior and logs/evidence already available. Do not edit files, change configuration, restart services, or otherwise mutate AlohaScan/Frankfurt unless the user separately grants that specific modification permission.
- **Aloha-Bot repository and Stockholm server:** code changes and implementation work are authorized. Preserve existing local work and backups. Do not discard local changes.
- **Cartelinho / Lambda repository:** explicitly out of scope. Do not open, read, inspect, search, or modify it.
- Do not ask the user again for permission to perform read-only AlohaScan inspection; that permission has been explicitly granted.
- Do not ask the user to repeat endpoint, Bearer-token, receiver, or connectivity tests already performed repeatedly. Treat prior observations in this document and conversation as established evidence. Only repeat a test if a specific new hypothesis requires it, and explain that reason.
- Do not turn the task into repeated GitHub fetch/deploy attempts. GitHub is a source-control location, not the integration itself. Focus on the actual data path and the mismatch that prevents selected AlohaScan matches and their fields from reaching/displaying in Aloha-Bot.
- The one objective is a functioning data pipe: **AlohaScan sender → authenticated API transport → Aloha-Bot receiver → SQLite → dashboard JSON → visible match card**, with automatic live updates and immutable original non-null Lambda.
- The user is frustrated by repeated, circular Termius commands. Use the existing recorded findings first, then make the smallest targeted inspection or code change. Every Termius command must remain one physical line and explicitly identify STOCKHOLM (Suedia) or FRANKFURT (Germania). Never ask for broad repeated diagnostics.

### Immediate next engineering action

Resume from the existing evidence, not from scratch:
1. Read-only inspect the AlohaScan/Scanner V2 sender and its actual configured receiver URL/payload/sync code, using repository access first; do not touch the Frankfurt server unless a specific live-only fact is indispensable.
2. Compare the sender's actual serialized payload and update behavior against the Aloha-Bot receiver schema, persistence and dashboard mapper already documented above.
3. Identify the exact broken contract or lifecycle point. State the concrete cause, not a generic list of possible causes.
4. Implement the correction only in Aloha-Bot unless the user explicitly authorizes a sender-side change.
5. Validate with the smallest meaningful real-shaped fixture flow; do not repeat empty-batch/auth checks as proof of end-to-end success.
6. Only after the feed is working, continue in the agreed order: Polymarket API read-only integration, Telegram bot, paper trading and safety, then explicit authorization before real-money execution.


## 18. Confirmed operating model — user clarification, 2026-12-14 (authoritative)

This section records the user's explicit answers and overrides any earlier wording in this document that conflicts with these rules.

### Source of truth and responsibilities
- **AlohaScan is the sole source of the Lambda value.** AlohaScan calculates/provides the match's Lambda and sends it in the payload. Aloha-Bot does not calculate, estimate, derive, recalculate or substitute any Lambda value.
- Aloha-Bot receives the supplied Lambda as data and may display/store it. The Bot must not create a different Lambda or infer one from other received fields.
- **AlohaScan is the source of live football data.** Match status, minute, score, cards, goals and other live fields are supplied and automatically updated by AlohaScan. Aloha-Bot consumes those updates; it is not a second live-data calculation or enrichment engine.
- The Bot's role is transport reception, persistence, presentation and later use of the received information by the trading engine. It does not independently calculate match data from the incoming payload.

### Selection and automatic transmission
- The user selects matches in AlohaScan. AlohaScan remains authoritative for the selected-match list.
- Every match selected in AlohaScan must be transmitted to Aloha-Bot automatically, including matches selected after kickoff and matches already live at the time of selection.
- No manual fixture-ID entry, copy/paste, or separate match selection is required inside Aloha-Bot.
- The stable match identity/correlation key is fixture_id.
- Newly selected matches and subsequent automatic live updates must flow through the same integration. The feed must support a fixture whose first transmission already contains a live status, elapsed minute, score, cards or goals; it must not assume every match enters the Bot before kickoff or in NS state.

### API and data contract
- The API is the data courier between AlohaScan and Aloha-Bot. It must transport the complete match payload needed by the Bot, not merely the two team names.
- At minimum, the payload contract covers fixture identity; competition identity/name/country; home and away team identity/name/logo and available team-country metadata; kickoff; AlohaScan-supplied top-level lambda_total; match status; minute and added time; score; yellow/red cards; goal events; and source update/batch timestamps and schema version.
- Preserve the distinction between lambda_total and pick.probability/p_cal. They are different fields and must never be substituted for one another.
- Aloha-Bot uses the received data for the dashboard and, in a later milestone, as input to its trading engine. Trading decisions must use the explicitly agreed strategy rules; they must not invent or recalculate missing football metrics.
- If a required field is absent from an incoming payload, represent it as unknown/unavailable and surface the exact contract gap. Do not fabricate a value.

### Live-selection acceptance test
A valid end-to-end test must include a match selected after it has already started, with its live state included in the initial payload. Verify that it is automatically received under the correct fixture_id, stored, and shown on the dashboard without manual Bot action. Then verify a later AlohaScan update refreshes the live fields. A pre-match-only test is not sufficient.

### Access boundaries clarified
- Read-only inspection of the AlohaScan/Scanner V2 repository and, when needed, read-only inspection of the Frankfurt sender configuration/logs is authorized.
- No edits, configuration changes, restarts or other mutations on AlohaScan/Frankfurt are authorized unless the user separately approves that specific change.
- Aloha-Bot/Stockholm implementation work remains authorized. Preserve existing local work and backups.
- Cartelinho/Lambda remains explicitly out of scope and must not be accessed.


## 19. Match transmission trigger confirmed by user — 2026-12-14

The user selected option B for the AlohaScan → Aloha-Bot workflow:

- The user manually selects one or more matches in AlohaScan.
- The user presses the existing send/forward button in AlohaScan.
- That button action initiates transmission of the selected matches to Aloha-Bot.
- After the initial transmission, subsequent live match updates are sent automatically without further user action.
- This applies whether the selected match is pre-match or already live at the time the user presses the send button.
- Do not change this into immediate transmission on selection; the existing explicit send button is the required trigger.
- No manual fixture-ID entry or separate selection inside Aloha-Bot.

## 20. HISTORICAL / SUPERSEDED — Lambda V2 Total receiver proposal — 2026-12-14

- On branch `fix/aloha-scan-payload-adapter`, the Bot receiver now explicitly accepts optional numeric top-level `lambda_v2_total` (range 0–20).
- SQLite keeps the complete original AlohaScan payload. Dashboard mapping exposes both `lambda_total` and `lambda_v2_total) independently.
- Existing non-null `lambda_v2_total` is preserved across later live snapshots. If initially null, the first later non-null value is accepted and then preserved. It is never calculated from `lambda_total` or `pick.probability`.
- Match cards now display `Lambda Total` and `Lambda V2 Total` separately. The V2 label/value is sourced only from `lambda_v2_total`.
- API tests now cover receipt, SQLite persistence, dashboard mapping, live-update immutability, and late arrival from null to a real value.
- These are GitHub source changes only. They are not yet deployed to Stockholm and no live AlohaScan payload containing `lambda_v2_total` has yet been verified.
- Frankfurt remains read-only. The sender must be specifically authorized before changing `api/utils/transmit-core.js) to populate `lambda_v2_total`; no token/key rotation or endpoint change is required.
- Current immediate milestone remains Workstream A: finish the sender contract, deploy the receiver safely, and prove the 24/7 authenticated feed using a real user-selected fixture and subsequent live updates. Polymarket API read-only integration, Telegram delivery, and paper trading follow in the order already specified; real-money execution remains disabled pending explicit authorization.


## 14. Match-card UI correction — 2026-12-14

The user identified visual defects in the deployed dashboard match cards. Verified against commit `42e8c547fe0ac1c8985ff73a7014d67be74abba5`:

- The frontend rendered country flag emoji from team country fields instead of using the team crest URLs already present in `home.logo` and `away.logo`.
- The frontend did not render yellow/red card counts, although the dashboard API already returned `yellow_cards` and `red_cards`.
- An unnecessary eligibility placeholder sentence was shown on every match card.
- This historical section originally proposed two Lambda fields. That proposal is superseded: only `lambda_total` may be retained/displayed; `lambda_v2_total`, `lambda_home` and `lambda_away` must be discarded.

Corrections committed to `fix/aloha-scan-payload-adapter`:
- Match cards now load the actual home/away club logo URLs; if an image fails, they show a neutral text fallback, never a country flag.
- Match cards now show each side's yellow and red card counts.
- Removed the unsupported eligibility placeholder.
- Kept separate `Lambda Total` and `Lambda V2 Total` values, with an em dash when the source has not supplied a value.
- Removed the unused country-flag mapping/rendering code.

A safety branch `backup/ui-before-fix-20261214` was created at the pre-correction commit `42e8c547fe0ac1c8985ff73a7014d67be74abba5`. Do not delete it.

Latest UI code commit before this context update: `dbb998d19479afd53407d76b7030c80cf4ca4569`. GitHub Actions backend test workflow completed successfully for that code commit. The corrections are not yet deployed to Stockholm; the live service still runs the previously deployed commit until a controlled deployment is performed. Lambda V2 remains null in current dashboard records because the AlohaScan sender-side field transport has not yet been completed and verified. Do not claim end-to-end feed completion.


## 21. HISTORICAL UI DESIGN SNAPSHOT — 2026-12-14 (Lambda V2 requirements superseded)

The user approved a single-piece match card. This is now the authoritative visual specification and supersedes previous multi-row/card-count designs:

- Keep the existing overall dashboard shell and all non-match sections unchanged.
- Each match is one unified card; do not divide it into separate sub-cards or three independent sections.
- Header is one row:
  - Left: competition-country flag, country name, and competition name.
  - Historical design note only: the Lambda field requirements in this section are superseded by the current rule to display only source-provided `lambda_total` as informational data.
  - Right: kickoff date and time.
- Match row:
  - Home side at left: original club crest above the team name.
  - Center: live countdown/status directly above the score.
  - Away side at right: original club crest above the team name.
- Use one universal crest frame size and object-fit treatment for every club throughout the application. Load the original logo URL supplied by AlohaScan; do not substitute country flags for club crests. If no logo is available or it fails, use a neutral text fallback in the same frame.
- Show red cards only. A red-card symbol sits immediately before the affected club crest, always on the side toward the center/score:
  - Home team: crest then red card (red card is to the right of crest).
  - Away team: red card then crest (red card is to the left of crest).
  - Show a count badge only when more than one red card is supplied.
- Do not display yellow-card symbols/counts or separate Lambda Total values.
- Superseded: do not display or persist `lambda_v2_total`; current Lambda boundary is documented in section 29 and the current branch implementation.
- Preserve automatic dashboard refresh and a one-second countdown update. Countdown must show an unavailable marker if kickoff is missing, LIVE for live status, PAUZĂ for halftime/break, otherwise time remaining to kickoff.
- The implementation is committed on `fix/aloha-scan-payload-adapter` through:
  - `b50e4099436b98d8ee4ba0c81beea9095affe945` renderer
  - `3bfb3cd8683e59290a40896c90a3e46ce091b8ca` styles
  - `67418b60805358c9ef1334f7f1f58e899c545db6` competition country mapping
  - `76399cbab0191305a252c54611226fdc210d02c7` missing-kickoff countdown guard
- JavaScript syntax was checked against commit `76399cbab0191305a252c54611226fdc210d02c7`; check passed. GitHub Actions backend test workflow run #38 for that commit completed successfully.
- These changes are in GitHub only. They have not yet been installed or browser-verified on Stockholm. Preserve the existing stash and backups; deployment must be a controlled update after inspecting the current Stockholm HEAD and working tree.


## 22. Polymarket public read-only integration — 2026-12-14

Implementation committed on `fix/aloha-scan-payload-adapter` after reading current official Polymarket market-data documentation.

New module:
- `backend/app/polymarket.py`
- Dedicated SQLite table `polymarket_market_state` in the existing Aloha-Bot database; no changes to AlohaScan or the core Aloha queue schema.
- Public Gamma discovery via `/public-search` and event detail.
- Strict fixture correlation requires both Aloha team names in the event title/slug, an explicit Over 0.5 Goals market, YES and NO outcome labels, and exactly one candidate. Search tries both team orders. If a gameStartTime/startTime is exposed, it is checked against the Aloha kickoff within a 36-hour window.
- Zero candidates => `not_found`; multiple candidates => `ambiguous`; missing outcome identifiers => `unmatched`.
- CTF / Protocol V1 market IDs are mapped from Gamma's `clobTokenIds`, selecting YES/NO by outcome label, not array-position assumptions.
- Protocol V2 is recognized separately from `positionIds` and marked `unsupported_protocol`. Its position IDs are not sent to the legacy `token_id` REST endpoint. A verified V2-compatible public client remains a known gap if selected soccer markets use V2.
- CLOB public `GET /book?token_id=...` reads YES-side bids/asks. Book levels are sorted by price; best ask is the lowest ask and best bid is the highest bid. Spread, midpoint, share depth, notional depth, last trade, tick size, minimum size and book timestamp/hash are exposed when present.
- Public Data API v2 price history is exposed at `GET /api/v1/polymarket/matches/{source_match_id}/history`.
- Public market WebSocket subscribes to YES asset IDs, uses the documented PING/PONG heartbeat, and processes book, best-bid/ask and last-trade updates. REST polling every 10 seconds is the recovery path; discovery retries every 60 seconds when there is no supported unique match.
- Optional `budget_usdc` query performs a visible-asks-only paper estimate and explicitly labels it `read_only_estimate_not_an_order`. It does not reserve funds or create orders.
- New endpoints: `GET /api/v1/polymarket/status`, `GET /api/v1/polymarket/matches/{source_match_id}`, `GET /api/v1/polymarket/matches/{source_match_id}/history`, and read-only refresh `POST /api/v1/polymarket/matches/{source_match_id}/refresh`.
- Dashboard JSON includes a Polymarket read-only summary and the existing connectivity.polymarket service check is updated from actual public API request results.
- START/STOP remain disabled. No Polymarket account credentials, private keys, signed requests, order placement or cancellation methods are configured or called. No Telegram integration added.

Dependencies:
- Added `websockets>=13,<16` alongside existing httpx.

Tests:
- Added `backend/tests/test_polymarket.py` for fixture-to-market mapping, ambiguity rejection, Protocol V2 rejection, book price/depth normalization, paper estimate and price-history request.
- GitHub Actions backend test workflow passed through commit `69aea3d7041b9aecb380ccea2ae7efecf5daecaf` (discovery correlation update). Later commits for book depth and history test were queued in subsequent Actions runs; final CI result must be checked before deployment.
- No live Polymarket request has yet been executed by the Stockholm service because this implementation has not been deployed.
- No real Aloha-selected fixture has yet been traced through the live Polymarket mapping.
- No server deployment or browser/dashboard visual test has been performed.

Deployment must be a controlled update on STOCKHOLM only after inspecting the live working tree and backups. Never run reset/checkout/pull or overwrite local changes without inspecting them. Real account integration remains a later, separately authorized stage.


## 23. Polymarket public market-data integration — 15 December 2026

This section supersedes the earlier statements in section 22 that Protocol V2 was unsupported and that no live Polymarket API request had been executed. Those statements described the earlier implementation and are no longer current.

### Scope boundary

- Work is limited to the Aloha-Bot repository and its own application code.
- AlohaScan is only an external source of selected-match data. Its repository, server, database, configuration, deployments and infrastructure are outside the work scope and were not accessed or modified.
- All changes in this section are on branch `fix/audit-critical-polymarket`; no Stockholm/Production deployment was performed.

### Implemented read-only Polymarket path

- Gamma discovery now uses `/events/keyset` cursor pagination, queries the Soccer tag first, and requests both protocol versions (`v1`, `v2`). League-series queries are fallback-only when the tag query is empty or unavailable.
- The same keyset/version handling is used for the `-more-markets` secondary event.
- Kickoff matching uses sporting `startTime`/game-start fields and Gamma `start_time_min`/`start_time_max` filters; it does not use event expiry `endDate`.
- Full-match `O/U 0.5` is accepted in the current generic Polymarket label as well as the older team-pair label. Team totals, halves and other goal lines are rejected.
- Outcome-level `tokenId`/`positionId` fields are preferred when present; legacy `clobTokenIds`/`positionIds` arrays remain supported. Protocol selection is strict: V1 uses CTF token IDs, V2 uses PolyV2 position IDs. Child-market metadata takes precedence over parent event metadata; conflicting or missing identifiers and missing condition IDs fail closed.
- CLOB REST `/book` supplies the YES order book; the public market WebSocket supplies live book/best-bid-ask/price-change events; Data API v2 `/prices-history` supplies historical prices for V1 and V2 asset identifiers.
- A `market_resolved` WebSocket event invalidates the associated quote. A `best_bid_ask` event clears stale depth levels; paper estimates require a full depth snapshot.
- Public HTTP calls retry bounded transient 429/5xx and transport failures. The 200-fixture matching pass is cached once per event/fixture snapshot.

### Verification evidence

- GitHub Actions run `49451498745` completed successfully on commit `505487f0`; audit artifact `16838192215`.
- Full audit: 14 checks; 54 backend tests passed; 0 CRITICAL, 0 HIGH, 0 MEDIUM, 0 LOW; one INFO item remains for Telegram, which is not implemented.
- The 200-selected-fixture matching regression completed in approximately 2.0 seconds in CI and invoked the shared matcher once.
- Live read-only API smoke from a GitHub Actions runner found 375 soccer events and both V1/V2 markets. V1 sample: Adelaide United–Brisbane Roar, `O/U 0.5`, CLOB best ask 0.96, market WebSocket `book` event, 24 Data API history points. V2 sample: Al Hazem SC–Al Qadisiyah Saudi Club, `O/U 0.5`, CLOB best ask 0.989, market WebSocket `book` event, 24 Data API history points.
- These live probes validate public Polymarket endpoints from the GitHub runner. They do not prove a real Aloha-selected fixture flowing through the Aloha-Bot service, nor do they constitute Stockholm deployment or iPhone visual validation.

### Current status and remaining gates

- Public Polymarket market-data integration: **YELLOW — implemented and CI/live-public-API verified, not installed on Stockholm**.
- No Aloha-Bot TEST or Production deployment was performed in this work session.
- No real orders were placed. Order execution remains disabled; no wallet credentials, signed order methods, cancellation methods or authenticated User WebSocket are configured or called.
- Telegram connectivity/notifications remain unimplemented and are reported as INFO by the full audit.
- A real selected-match ingest-to-market trace in the Aloha-Bot service and Safari/iPhone visual validation remain outstanding.
- Do not merge or deploy to Stockholm/Production without the required explicit user approval.


## 24. Lambda field boundary — 15 December 2026

- Aloha-Bot retains and exposes only the source-provided `lambda_total`.
- `lambda_v2_total`, `lambda_home` and `lambda_away` are explicitly discarded during payload validation; they are not persisted or projected to the dashboard.
- `lambda_total` is static pre-match information. If the first snapshot has a valid value, later live snapshots cannot change it. If the first snapshot is null, the first later valid value may fill it once; after that it remains immutable.
- `lambda_total` is displayed only as informational data on the match card. It must never affect match eligibility, buying, selling, execution sizing or any other bot decision.
- The API validator, database projection and ingestion regression tests were corrected to enforce this boundary. The README, dashboard API contract and project plan were updated to match.
- GitHub Actions run `49451879221` passed after the code/test correction: 14 audit checks, 54 backend tests, no CRITICAL/HIGH/MEDIUM/LOW findings; only the separate Telegram INFO remains.


## 25. Final branch recheck — 15 December 2026

Latest full GitHub Actions run `49453034993` passed after the final dual-protocol smoke update. The final audit artifact `16838084192` reports 14 checks, 54 tests passed in 2.022 seconds, 0 CRITICAL/HIGH/MEDIUM/LOW findings, and one INFO item for Telegram not implemented. The 200-fixture matching regression passed in one shared matcher pass (1.511 seconds). One live public probe validated both protocols: 375 soccer events, 366 V2 events; V1 Adelaide United–Brisbane Roar (best ask 0.96, WebSocket `book`, 25 history points) and V2 Al Hazem SC–Al Qadisiyah (best ask 0.99, WebSocket `book`, 25 history points). PR #1 remains Draft/open/unmerged. No TEST or Production deployment and no real order execution occurred.


## 26. Final integrated Aloha-Bot and Telegram verification — 15 December 2026

This section supersedes the earlier verification and Telegram status statements in sections 23–25 where they describe an earlier state.

### Latest code and CI
- Branch: `fix/audit-critical-polymarket`
- Verified HEAD: `37a1ac85a3f8d74170df5d574ea5bd661e00824f`
- GitHub Actions run: `49455438057` — completed successfully on that exact HEAD.
- Audit artifact: `16838969536`.
- Full audit: 14/14 checks PASS; 66 backend tests PASS; 0 CRITICAL/HIGH/MEDIUM/LOW findings; 0 INFO findings.
- The CI workflow also completed the live Polymarket end-to-end smoke successfully.

### Actual Aloha-Bot service path verified with synthetic Aloha payloads
One isolated GitHub Actions run exercised the real FastAPI routes and application services using a temporary SQLite database:
1. Authenticated `POST /api/v1/integration/aloha/matches`.
2. SQLite persistence of two selected fixture records.
3. Actual Gamma V1/V2 discovery and fixture correlation.
4. Actual CLOB YES order book retrieval.
5. The Aloha-Bot application's own Market WebSocket loop and `book` events.
6. Actual Data API v2 price-history retrieval.
7. Actual dashboard projection with `quote_valid=true` and `quote_connection=websocket` for both fixtures.
8. Read-only execution gate verified: `order_execution_enabled=false`.

Live samples:
- V1: Adelaide United FC–Brisbane Roar FC; best ask 0.96; WebSocket quote valid; Data API history 25 points.
- V2: Al Hazem SC–Al Qadisiyah Saudi Club; best ask 0.989; WebSocket quote valid; Data API history 25 points.
- Gamma returned 375 soccer events, including 366 with V2 metadata.

**Scope qualification:** The incoming Aloha records in this CI smoke were synthetic test payloads. This proves the Aloha-Bot ingestion-to-dashboard path with live Polymarket APIs, but does not prove a new message emitted by the external AlohaScan system. No AlohaScan repository, server, database, configuration or infrastructure was accessed or changed.

### Additional safety corrections
- The matcher now rejects a time-coincidence candidate when only one team name is recognizable.
- If multiple Aloha fixtures or multiple Gamma events are equally plausible, the affected association is marked ambiguous and no market is selected.
- Added regression coverage for all three ambiguity cases.
- Added a persistent Telegram SQLite outbox with unique event IDs, transactional claiming, restart recovery, Bot API verification, retry/backoff, HTTP 429 `retry_after`, permanent non-retryable 4xx handling, and a 12-attempt cap.
- Telegram notifications are wired for new Aloha selections/removals, Aloha API connection changes, Polymarket connectivity changes, market association changes and market resolution.
- Added `GET /api/v1/telegram/status`; Telegram configuration uses `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`, neither stored in Git.

### Remaining gates
- Telegram credentials were not configured in CI or on Stockholm, so real Telegram delivery remains unverified and dashboard Telegram connectivity remains unknown until configured.
- Real-money trade/order reports remain unimplemented because no real execution engine exists. PAPER event notifications are implemented in section 32; no real orders are possible.
- Paper trading and real order execution are not complete. The user's strategy choices are now specified in section 29; remaining gates concern safe implementation, official fee/order/claim validation and operational configuration. Real order execution remains disabled.
- No Aloha-Bot TEST or Production deployment was performed. No real orders were placed.
- PR #1 remains Draft/open/unmerged. Do not merge or deploy to Stockholm without the required explicit approval.


## 27. Final documentation/branch recheck — 15 December 2026

- Latest pre-handoff branch HEAD: `45a150b86292680d95dae97089755a54077378e5`.
- GitHub Actions run `49455702262` completed successfully on that exact HEAD.
- Audit artifact `16838963751`: 14/14 checks PASS; 66 backend tests PASS in 3.774 seconds; 0 findings at every severity including INFO.
- Live end-to-end Aloha-Bot path passed again: two synthetic Aloha fixtures ingested; actual Gamma V1/V2 discovery; actual CLOB order books; the application's own Market WebSocket book events; Data API v2 history; dashboard quotes valid through WebSocket.
- Latest live history response: 24 points for each sample. V1 Adelaide United–Brisbane Roar best ask 0.96; V2 Al Hazem–Al Qadisiyah best ask 0.989.
- Telegram code and mocked worker tests pass; `telegram_configured=false`, so live Telegram delivery remains unverified.
- No external AlohaScan access/modification, no Aloha-Bot TEST/Production deployment, no wallet/account API use and no real order execution.
- PR #1 remains Draft/open/unmerged. The code and docs are ready for review, not for unapproved deployment.


## 28. Latest exact-branch verification — 15 December 2026

- Branch HEAD before this documentation-only entry: `11fd5319edc2dcd43af6834def865eb06259ae9b`.
- GitHub Actions run `49455914478` passed on that exact HEAD.
- Audit artifact `16838529665`: 14/14 checks PASS; 66 backend tests PASS in 3.753 seconds; zero findings at every severity, including INFO.
- Live end-to-end test passed: authenticated synthetic Aloha ingestion, SQLite persistence, actual Gamma V1/V2 discovery, actual CLOB book reads, the application's own Market WebSocket book events, Data API v2 history and dashboard projection.
- Live V1 quote: Adelaide United–Brisbane Roar, best ask 0.96, WebSocket-backed dashboard quote valid, 25 history points.
- Live V2 quote: Al Hazem–Al Qadisiyah, best ask 0.989, WebSocket-backed dashboard quote valid, 25 history points.
- Telegram is implemented and tested but not configured (`telegram_configured=false`).
- No AlohaScan access/modification, no Aloha-Bot deployment, no wallet/account access and no real orders.


## 29. SPECIFICAȚIA ACTIVĂ — reguli complete Aloha-Bot (15 decembrie 2026)

**Autoritate:** această secțiune înlocuiește orice regulă de strategie anterioară care intră în conflict cu ea. Este specificația curentă de referință pentru proiectare și integrare. Nu reprezintă dovada implementării. Nu activa ordine reale și nu modifica Production.

### ACTIVARE ȘI SECURITATE
2. Botul folosește un wallet dedicat, care conține doar capitalul de lucru.
3. Cheia privată rămâne exclusiv pe server, cu acces restricționat. Nu apare niciodată în GitHub, loguri, Telegram sau API.

### MECIURI
5. Botul tranzacționează numai meciurile trimise de AlohaScan.
7. Singura piață permisă este Over 0.5 Goals pe totalul meciului, exclusiv rezultatul YES.
8. Identificarea meciului se face sigur după echipe și ora de start; ID-ul se folosește numai dacă există dubii. Dacă identitatea rămâne ambiguă, nu se tranzacționează.

### INTRARE
9. Intrarea este exclusiv live; niciodată pre-meci.
10. Botul monitorizează simultan toate meciurile live primite de la AlohaScan.
11. Eligibilitatea cere cumulativ: scor 0-0, niciun cartonaș roșu și minut strict sub 70.
12. Meciul iese din lista de eligibilitate la gol, cartonaș roșu sau la minutul 70 dacă nu există poziție deschisă. Dacă există deja o poziție deschisă, aceasta nu se abandonează și este gestionată conform regulilor de ieșire/rezolvare; nu se fac intrări suplimentare.
13. Se cumpără primul meci eligibil care atinge prețul-limită. Dacă mai multe meciuri ating condiția în același timp, departajarea este: ora de start, apoi `fixture_id`.
14. Este permisă o singură poziție deschisă global și o singură intrare per meci.
15. Prețul maxim de intrare este 85¢. Ordinul de cumpărare trebuie să fie Fill-or-Kill (FOK): executare integrală sau anulare integrală, fără fill parțial acceptat.
16. Nu se cumpără dacă datele necesare sunt vechi, lipsă sau nesincronizate.
17. Imediat înainte de trimiterea ordinului se verifică din nou scorul, cartonașele, minutul și order book-ul. Orice neconcordanță sau lipsă de prospețime blochează ordinul.

### EXECUȚIE ȘI IEȘIRE
18. Poziția este considerată deschisă sau închisă numai după confirmarea explicită din partea Polymarket și reconcilierea stării ordinului/poziției.
19. Dacă răspunsul unui ordin lipsește sau expiră, botul verifică starea ordinului la Polymarket și nu trimite un ordin înlocuitor până când rezultatul primului ordin este cunoscut.
20. Se încearcă vânzarea la Bid de 99¢ sau mai mult.
21. Dacă vânzarea nu se execută, poziția se păstrează până la rezolvarea pieței; apoi câștigul se revendică.
22. Nu există stop-loss, mediere sau cumpărări suplimentare.

### CAPITAL ȘI RETRAGERI
23. Capitalul inițial este soldul disponibil în wallet la activare. Fiecare intrare folosește întregul sold de tranzacționare disponibil, cu comisionul inclus; suma ordinului trebuie calculată astfel încât costul total să nu depășească soldul disponibil.
24. O pierdere oprește botul. Repornirea după pierdere se face numai manual.
25. După fiecare 10 tranzacții închise, botul verifică balanța. Dacă balanța este strict mai mare de 100 USDC și nu există poziții deschise, retrage numai surplusul peste 100 USDC, astfel încât să rămână exact 100 USDC pentru compunere. Dacă balanța este de 100 USDC sau mai mică, nu retrage nimic.
26. Dacă soldul este de 100 USDC sau mai mic, nu se face retragere.
27. Retragerea se face numai către adresa publică fixată și numai când nu există poziții deschise.
28. Adresa de retragere poate fi schimbată numai manual, pe server; nu prin Telegram, API sau interfață publică.

### SIGURANȚĂ ȘI CONTROL
29. Comanda STOP blochează intrările noi și retragerile noi, dar continuă gestionarea poziției deja deschise până la închiderea/rezolvarea ei conform regulilor.
30. La fiecare restart, botul reconciliază baza de date cu soldul și pozițiile reale Polymarket. Dacă există orice neconcordanță, intrările și retragerile rămân blocate, iar botul intră în stare de oprire care necesită investigare.
31. Comenzile Telegram sunt acceptate numai de la ID-ul Telegram autorizat al utilizatorului. Nicio comandă de alt ID nu poate controla botul.

### NOTIFICĂRI ȘI JURNAL
33. Telegram notifică: cumpărarea, vânzarea, rezultatul tranzacției, retragerea, oprirea și erorile.
35. Botul notifică atunci când în lista „Următorul meci” rămân 10 meciuri.
36. Orice acțiune și orice refuz sunt înregistrate cu timestamp și motiv.

### Interpretări tehnice obligatorii și puncte de confirmat
- Pozițiile goale 1, 4, 6 și 34 au fost eliminate, iar regula 32 a fost ștearsă ulterior la cererea explicită a utilizatorului; numerotarea celorlalte reguli a fost păstrată pentru stabilitatea referințelor.
- Regula 9 + 10 înseamnă că monitorizarea live se aplică tuturor fixture-urilor selectate de utilizator prin AlohaScan; Botul nu descoperă și nu adaugă meciuri independent.
- Regula 13 se implementează ca ordonare deterministă a candidaților care ating pragul: timestamp-ul de start, apoi `fixture_id`. Dacă evenimentele nu pot fi ordonate sigur sau datele nu sunt sincronizate, se blochează intrarea.
- Regula 12 elimină meciul din eligibilitatea pentru o intrare nouă; nu lichidează o poziție deja deschisă, deoarece regulile 21–22 cer păstrarea ei până la rezolvare și interzic stop-loss-ul.
- Regula 15 impune FOK la cumpărare. Tipul ordinului pentru vânzarea la Bid ≥99¢ trebuie confirmat/validat în raport cu API-ul Polymarket și lichiditatea reală; nu se presupune că vânzarea are aceeași semantică FOK.
- Regula 23 cere calcul exact al cantității astfel încât principalul plus comisionul să încapă în sold. Nicio intrare nu se trimite dacă fee-ul sau suma totală nu pot fi determinate sigur.
- Regula 25 este confirmată: retragerea se verifică după fiecare grup de 10 tranzacții închise; dacă balanța depășește strict 100 USDC și nu există poziții deschise, se retrage doar surplusul, lăsând exact 100 USDC pentru compunere. Dacă balanța este ≤100 USDC, nu se retrage nimic. Contorul de 10 tranzacții se reia pentru următorul grup după fiecare prag de 10 închideri.
- O pierdere (regula 24) produce oprire cu latch persistent; repornirea nu poate fi declanșată de un restart de serviciu sau de o comandă Telegram obișnuită.
- STOP nu anulează/abandonează poziția existentă și nu permite retrageri noi. Gestionarea poziției rămâne activă.
- Cheia privată, seed phrase, semnături și tokenuri nu se includ în notificări, API, loguri sau documentație. Secretul se furnizează numai prin mecanism securizat de configurare pe server.

### Elemente rămase neconfirmate
- Trebuie confirmat ID-ul Telegram autorizat (nu se stochează în documentație publică; se configurează securizat pe server).
- Trebuie validat mecanismul de claim/redeem al câștigurilor și retragerea USDC, inclusiv rețeaua, fee-urile și confirmarea tranzacției.
- Trebuie definit comportamentul la piață rezolvat cu rezultat pierzător: regula 24 cere oprire, dar implementarea trebuie să distingă pierderea confirmată de o rezolvare încă nereconciliată.
- Nu este autorizată încă activarea wallet-ului, semnarea, tranzacționarea reală sau retragerea automată.

### Stare implementare
**ROȘU / NEIMPLEMENTAT ca motor de tranzacționare.** Specificația a fost înregistrată; nu s-au modificat codul motorului, wallet-ul, setările serverului sau mediile TEST/Production. Execuția reală rămâne dezactivată. Regulile sunt cerințe pentru proiectare și teste viitoare, nu afirmații că funcționalitatea există.


## 30. Audit de consistență documentară — 15 decembrie 2026

- Au fost identificate referințe istorice la limita de 50 de minute; regula activă este minut strict sub 70, conform secțiunii 29.
- Au fost identificate referințe istorice la `lambda_v2_total`; acestea sunt supersedate. Contractul activ permite numai `lambda_total` static și informativ.
- Au fost identificate afirmații istorice că strategia așteaptă confirmarea utilizatorului; strategia este deja specificată în secțiunea 29. Nu se inventează reguli suplimentare.
- Branch-ul activ și PR-ul curent sunt `fix/audit-critical-polymarket` / PR #1. Orice referință la vechiul branch `fix/aloha-scan-payload-adapter` este istorică.
- Acest audit este documentar; nu a modificat cod, medii, servere, wallet-uri sau setări și nu reprezintă validare live.


## 31. PAPER engine — core persistent, isolated and CI-verified (15 December 2026)

*Historical milestone: this section describes the core before monitor/API/Telegram wiring. Section 32 is the later authoritative integration state.*

- Added separate SQLite tables: `paper_account`, `paper_positions`, `paper_ledger`, `paper_decisions`; database schema version is now 3. These tables are separate from the future/live `positions`, `orders` and `capital_ledger` tables.
- Added a persistent paper state machine: configure virtual starting balance, start/stop, STOP-with-open-position management, explicit manual loss-latch reset, candidate evaluation, one global paper position, one entry per source match, paper FOK buy, take-profit sell simulation, YES/NO resolution, 10-closed-trade withdrawal simulation, and ledger reconciliation.
- Startup requires successful reconciliation. A mismatch latches `reconciliation_required` and blocks start. Loss state is persistent and requires an explicit manual reset.
- Paper withdrawal is only a virtual ledger transfer; it leaves exactly 100 USDC after a tenth-close checkpoint when balance exceeds 100 and no position is open. No wallet or transfer API exists in this module.
- Paper entry sizing uses the full available virtual balance including fees, and simulates all-or-nothing depth up to 85¢. Exit simulation requires full position depth at Bid ≥99¢; otherwise the position remains open for resolution.
- Fee metadata is read-only and sourced from the Gamma market fee schedule for both V1 and V2. The paper taker-fee calculator uses the market-specific rate/exponent and five-decimal rounding. Missing, disabled-flag-ambiguous or malformed fee metadata blocks simulation.
- Latest code-bearing commit: `da3d4ef12cffa6efbfea7563e4e2a017eb25e964`; exact code CI run `49467626676`: 91/91 backend tests PASS, full audit 14/14 PASS with zero findings, live public Polymarket smoke PASS. Documentation-only HEAD `523487797842804cd5b628ca8b83f0a0d2172998` also passed exact-HEAD CI run `49467853684` with 91/91 tests and 14/14 audit checks.
- Live smoke still used synthetic Aloha payloads and public Polymarket data only. It did not contact AlohaScan, place orders, configure Telegram or access a wallet.
- **Current boundary:** PaperEngine is now wired to the automatic selected-match monitor loop, authenticated manual control API and optional authorized-ID Telegram commands/notifications. It is not installed/configured on TEST or Production, and no PAPER status/control UI or iPhone visual acceptance exists yet.
- No deploy, merge, wallet configuration, real order, claim, or withdrawal was performed.


## 32. PAPER automation and Telegram command-control integration — 15 December 2026

- Added the background PAPER monitor to FastAPI lifespan. It remains idle unless the persisted PAPER account is configured and manually started.
- Monitor reads only Aloha-selected matches. It evaluates all selected fixtures, records the first observed eligible crossing, selects the earliest crossing, and uses kickoff then numeric fixture ID only for simultaneous eligibility.
- Added persistent eligibility decision timestamps and deterministic tie-break tests.
- Open paper fixtures are persisted with their original match payload. Polymarket polling retains an open-position fixture after full-time or Aloha queue removal until the Polymarket market is finally resolved.
- Added read-only Gamma market fee schedule lookup for V1/V2 and exact closed binary YES/NO resolution. Unconfirmed, partial or ambiguous outcomes remain open; no score-based shortcut.
- Added authenticated PAPER API controls: status, configure virtual balance, start, stop and manual loss-latch reset. Header: `X-Paper-Control-Token`; secret env: `ALOHABOT_PAPER_CONTROL_TOKEN`.
- Added optional Telegram inbound command polling, persistent update offset, and exact numeric sender allowlist via `TELEGRAM_AUTHORIZED_USER_ID`. Commands: `/paper_status`, `/paper_configure`, `/paper_start`, `/paper_stop`, `/paper_reset_loss`, `/paper_help`. Unauthorized commands are audited and ignored. No real trading command exists.
- Telegram outbox now queues PAPER buy/sell/result/virtual-withdrawal/stop/error notifications and the Aloha queue threshold notification at 10 selected matches. Delivery remains pending until bot token and chat ID are configured.
- Fail-safe: if PAPER is running and neither API control token nor a recently successful Telegram command poll (authorized numeric ID + configured bot/chat) is present, new entries are stopped; an open paper position remains managed under STOPPING. Telegram control readiness expires after 15 seconds without a successful poll.
- Exact code HEAD: `4e33ff55e11395651cc907f81015901bee874305`; CI run `49471494429`: 106/106 backend tests PASS, full audit 14/14 PASS with zero findings, live public Polymarket smoke PASS.
- No `ALOHABOT_PAPER_CONTROL_TOKEN`, `TELEGRAM_AUTHORIZED_USER_ID`, Telegram bot credentials or virtual balance was configured. The monitor remains idle.
- No PAPER deployment to TEST, no Production deployment, no real order, wallet, claim or withdrawal, and no AlohaScan access.


## 33. PAPER dashboard controls — 15 December 2026

**Branch:** fix/audit-critical-polymarket. This is the latest UI implementation snapshot; verify current branch HEAD and exact-HEAD CI before treating it as fully verified.

- Added a dedicated PAPER panel to the dashboard with virtual available/locked balance, closed trade count, account state and open virtual position.
- Added protected UI actions for status, virtual-balance configuration, manual PAPER START/STOP and manual loss-latch reset with a required reason.
- The panel uses only the existing /api/v1/paper/* endpoints and X-Paper-Control-Token. It does not call the disabled live-trading /api/v1/bot/start or /api/v1/bot/stop endpoints.
- The control token is entered by the operator and held only in the current page memory; it is not written to localStorage, cookies or the dashboard snapshot. Page reload clears the input.
- Controls remain disabled until a successful authenticated PAPER status response. On request failure, mutating controls remain disabled until status is successfully rechecked.
- The previous inactive live START/STOP buttons and their handlers were removed from the dashboard. Backend live order execution remains disabled.
- A static consistency check on the edited frontend found 54 unique HTML IDs, no duplicate IDs, and no statically referenced JS IDs missing from the HTML.
- Updated docs/dashboard-api.md with the protected PAPER routes and panel behavior.
- Exact-HEAD CI is required to validate the JavaScript, static audit and backend tests. Safari/iPhone visual validation is not possible from GitHub source alone and remains outstanding.
- PAPER remains unconfigured and idle: no server control token, no virtual balance, no Telegram credentials/authorized ID were set. No TEST or STOCKHOLM Production deployment occurred.
- No wallet/account integration, signed order, real order, claim/redeem or actual withdrawal capability was added. AlohaScan was not accessed or changed.

## 34. PAPER dashboard verification — 15 December 2026

- Current PR #1 head after the dashboard work: a8c22e3eaeac4f6d8e8e6c29d0620a10e3ab349f.
- The full audit/CI run associated with commit aec70613544debae49741f144be410c0b3ea99f9 completed successfully: workflow run 49472829189.
- Audit artifact 16847618252: 14/14 checks PASS, zero findings. Checks explicitly include HTML IDs/assets, JavaScript syntax via node --check, Python compileall, backend unit tests and hardcoded-secret scan.
- Backend unit tests: 106/106 PASS in 5.051 seconds.
- Live public Polymarket smoke: PASS; 377 Soccer events, 368 with V2 metadata, two synthetic Aloha fixtures ingested through SQLite, Gamma V1/V2, CLOB, the application's Market WebSocket, Data API v2 and dashboard. Execution remained disabled; no AlohaScan transmission was used.
- After that run, commit a8c22e3 added only a CSS desktop-grid refinement (four PAPER action columns). That CSS-only commit is the current PR head but is not covered by run 49472829189. Do not call it exact-HEAD CI.
- PR #1 description was updated to reflect the new PAPER panel and remaining gates. PR remains Draft/open/unmerged.
- Static frontend consistency check: 54 HTML IDs, no duplicates, no statically referenced JS IDs missing.
- The PAPER panel does not create live order capability. Token, virtual balance and Telegram remain unconfigured; no deployment to TEST or Production, no wallet, no real order, claim, redeem or withdrawal. AlohaScan remains untouched.
- Safari/iPhone visual acceptance and TEST deployment remain outstanding and require the separate environment/approval process.
## 35. PAPER UI command acknowledgement hardening — 15 December 2026

- Corrected the dashboard action flow so a successful POST is not mislabeled as unconfirmed merely because the subsequent status refresh fails.
- If the POST succeeds but status refresh fails, the UI explicitly reports that the command was accepted while the status is unavailable; all mutating controls are disabled until a fresh authenticated status check.
- If the POST itself fails, the UI reports that the action was not confirmed. This prevents a user from treating an ambiguous follow-up GET failure as proof that the original command failed.
- Code commit: d6bcfc191ce3b1a2c8f9bd1b6f175e73469e8a82. This commit is newer than the successful workflow run 49472829189 and has not yet been covered by a new exact-commit CI run.
- No backend, wallet, server, TEST, Production, Telegram, AlohaScan or real execution changes.
## 36. Final PAPER dashboard exact-head verification — 15 December 2026

- Verified tested commit: 8ae7b01b139597c88634cf1f0d97adca723b51cd.
- GitHub Actions run 49473179185 — SUCCESS on that exact commit.
- Audit artifact 16847852794: 14/14 checks PASS, zero findings. HTML IDs/assets, JavaScript syntax, Python compileall, backend unit tests and hardcoded-secret scan all PASS.
- Backend unit tests: 106/106 PASS in 4.357 seconds.
- Live public Polymarket smoke: PASS; 378 Soccer events, 369 with V2 metadata, two synthetic Aloha fixtures; Gamma V1/V2, CLOB, Aloha-Bot Market WebSocket, Data API v2 and dashboard projection verified.
- order_execution remained disabled; Telegram remained unconfigured. Smoke used synthetic Aloha payloads and public Polymarket APIs only; no external AlohaScan transmission.
- This run includes the PAPER dashboard and the command-acknowledgement/status-refresh safety correction. The current branch may receive later documentation-only commits; verify PR head separately.
- PR #1 remains Draft/open/unmerged. No TEST/Production deployment, no wallet, no real order, claim, redeem or actual withdrawal. AlohaScan remains untouched.
- Safari/iPhone visual acceptance and actual TEST environment validation remain outstanding.

## 37. Decizia curentă de instalare — 15 decembrie 2026

- Utilizatorul a confirmat direcția de a instala primul pachet complet direct pe Aloha-Bot STOCKHOLM Production pentru validarea fluxului real AlohaScan. Motivul operațional: AlohaScan transmite în prezent numai către endpoint-ul Production; MEDIUL DE TEST are altă destinație/IP și nu primește selecțiile reale. Nu modifica AlohaScan și nu adăuga o a doua destinație.
- Aceasta este o excepție explicită față de ordinea istorică TEST-înainte-de-Production. MEDIUL DE TEST rămâne separat și stabilit, dar nu poate valida fluxul extern real în configurația actuală.
- Starea curentă: pregătirea codului și a pachetului este în lucru; instalarea pe Production NU a fost efectuată. După încheierea pregătirii și revenirea cu raportul, instalarea se face împreună cu utilizatorul.
- Prima instalare trebuie să ruleze numai ingestia Aloha, datele publice Polymarket read-only și motorul PAPER cu sold virtual. order_execution_enabled=false trebuie păstrat; nicio semnare, cumpărare, vânzare, wallet, claim/redeem sau retragere reală.
- Telegram (bot token, chat ID, ID autorizat) și orice cheie/adresă pentru retrageri se configurează ulterior, după ce aplicația este instalată și funcționează, la cererea utilizatorului. Retragerile reale și integrarea wallet nu sunt implementate; PAPER simulează doar transferul virtual. Tokenul de control PAPER este separat de Telegram și va fi configurat securizat când utilizatorul dorește să activeze controlul PAPER.
- Păstrează secretele existente Aloha ingest din /etc/aloha-bot/aloha-bot.env; nu le afișa și nu le înlocui. Backup SQLite și rollback obligatorii înainte de orice instalare.
- Configurația verificată în candidatul actual: systemd rulează Uvicorn pe IP-ul privat Tailscale 100.119.133.60:8081; Nginx servește dashboard-ul public pe portul 8080. Nu înlocui această configurare cu bind wildcard 0.0.0.0; fișierul unitate din vechiul branch production/stockholm este învechit față de configurația documentată curent.
- PR #1 a fost retargetat pe production/stockholm și istoricul a fost reconciliat cu acel branch fără schimbarea codului funcțional. Head curent de pregătire: f03c42e4bdd64c817931903decd8b58976d9e35c; CI exact-head run 49475464621 SUCCESS, audit 14/14 cu zero findings, Polymarket live smoke PASS cu payload-uri Aloha sintetice și API-uri publice. Nu este dovadă a transmiterii reale AlohaScan.


## 38. Ultima verificare candidat — 15 decembrie 2026

- După reconcilierea Production și păstrarea bind-ului Tailscale, a fost adăugat un test de regresie pentru upgrade-ul bazei SQLite din schema Stockholm v2 la schema Aloha-Bot v4. Testul verifică păstrarea selecțiilor existente și a lambda_total, plus crearea tabelelor PAPER și Telegram.
- Ultimul commit cu cod/teste: 8800450af0cf4fc18da4faf161604b944a72676f. Exact-head GitHub Actions run 49475789337 SUCCESS; audit 14/14, zero findings; compileall și testele backend au trecut; Polymarket live smoke PASS.
- Smoke: 378 Soccer events, 369 cu metadata V2, două fixture-uri sintetice; V1/V2, CLOB YES book, WebSocket-ul aplicației, Data API v2 și dashboard projection verificate. Telegram neconfigurat; order execution disabled. Nicio transmitere nouă din AlohaScan nu a fost făcută.
- Commiturile de documentație pot urma acest snapshot; când se pregătește instalarea, verifică PR head și CI exact-head cel mai recent.


## CURRENT AUTHORITY UPDATE — 15 DECEMBER 2026 (POST-INSTALL AUDIT)

This section supersedes earlier snapshots in this file that state no Production/TEST deployment has occurred.

- Production STOCKHOLM is running user-installed commit `b63d0ebafb5e16a8662be01d01e54dbf197a7933` on `release/unified`. User-provided verification: systemd active, PID 53223; `/api/v1/polymarket/status` returned HTTP 200, `mode=read_only`, `order_execution_enabled=false`.
- Render TEST service `aloha-bot-test-n2hj` is LIVE on branch `test-environment/render`, deploy commit `a3c556aa20945f810e5e8d629bb564d75740bd4b`.
- Exact-commit CI: Production `b63d0eb` run 49589365955 SUCCESS (14/14 audit checks, 166 backend tests); TEST `a3c556a` run 49585593718 SUCCESS (14/14 audit checks, 161 backend tests).
- TEST and Production branches diverge (131 ahead / 292 behind; merge base `bd4787e304edfeb778a439a4d3e16ebb442e4607`). Do not merge them mechanically.
- Technical audit and evidence: [docs/AUDIT_TEHNIC_INITIAL.md](AUDIT_TEHNIC_INITIAL.md). Reuse it instead of repeating the full audit.
- Priority findings: Render PAPER env settings are not consumed by the runtime module imported from `backend.app.main` (`backend.app.paper`); documentation still refers to Lambda V2 despite the current lambda_total-only contract; PAPER architecture docs name a different module; Render Free SQLite is stored under `/tmp` and is not durable.
- AlohaScan real feed is not connected to TEST and AlohaScan was not accessed. Personal Polymarket account integration and real orders remain outside the current PAPER-only scope. TEST iPhone Safari acceptance remains open.
- No changes were made to app code, Render settings, databases, AlohaScan, wallet/account credentials, or real order execution during the audit.


## CURRENT AUTHORITY UPDATE — ALOHA FLOW REVIEW (15 DECEMBER 2026)

- Static review of Aloha ingestion on TEST branch `test-environment/render`, deployed commit `a3c556aa20945f810e5e8d629bb564d75740bd4b`, is complete. Bearer auth, JSON Schema 1.0, batch max 50, fixture identity, timezone timestamps, deduplication/stale handling, immutable `lambda_total`, 90-second heartbeat, dashboard/WebSocket update and explicit DELETE endpoint are present and covered by CI.
- The real AlohaScan feed is not connected to Render TEST; no live feed validation has been completed and AlohaScan was not accessed.
- Two open contract checks before live validation: (1) POST omission does not remove a selected match; sender must call the dedicated DELETE endpoint on deselection; (2) schema/Pydantic default missing red-card counts to zero, so confirm sender always includes `cards.home_red` and `cards.away_red`, otherwise make the contract fail-closed.
- Next step: confirm these two sender contract details and perform a controlled TEST ingestion with a separate TEST token. No Production or AlohaScan changes without explicit approval.
- Detailed audit and evidence: `docs/AUDIT_TEHNIC_INITIAL.md`.

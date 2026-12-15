Last reviewed: 2026-12-15

## CURRENT AUTHORITATIVE STATE — 2026-12-15 (read this first)

This section supersedes older status statements below where dates or environment states differ. Historical entries remain preserved as records of what was true at the time.

### Active TEST deployment (verified directly in Render on 2026-12-15)
- Render workspace: `My Workspace` (workspace ID is operational metadata; do not expose credentials).
- Aloha-Bot TEST service: `aloha-bot-test-n2hj`, service ID `srv-dcg7s38473hc739a83t0`.
- TEST URL: `https://aloha-bot-test-n2hj.onrender.com`.
- Render region: Frankfurt.
- Repository: `soareluna2025/aloha-bot`; branch: `test-environment/render`.
- Auto-deploy: enabled, trigger `checksPass`; plan: Free; service state: `not_suspended`.
- Health check path: `/health`.
- Latest deployment observed: `dep-dcga8hbtqb8s73ai920g`, status `live`, triggered by `new_commit`.
- Deployed commit: `8476d467765d2210a650afa934b6c83d7c4ee95e` — `test: cover Aloha match update and delete flow (#5)`.
- Deployment completed at `2026-12-15T02:22:34Z`; Render application logs recorded startup complete and repeated `GET /health` responses with `200 OK`.
- This is the existing Aloha-Bot TEST service. Do not confuse it with the separate sender sandbox service `aloha-scan-transmit-sandbox`. The user stopped further development of the auxiliary sender; do not create or deploy more auxiliary services.
- The TEST service being live and healthy does not itself prove a real AlohaScan match has traversed the complete integration.

### Latest completed repository work
- Branch `test/aloha-contract-flow-coverage` was created from `test-environment/render`.
- Added two tests in `backend/tests/test_aloha_json_schema.py`:
  - `test_updates_existing_match_with_newer_full_snapshot`
  - `test_deletes_selected_match_and_rejects_second_delete`
- Pull request #5, “Test AlohaScan ingestion update and delete flow”, was merged into `test-environment/render`.
- Merge commit: `8476d467765d2210a650afa934b6c83d7c4ee95e`.
- GitHub Actions run 49446072480 (run #392) completed successfully, including compileall and `python -m unittest discover -s backend/tests -v`.
- The test file contains 7 tests after this merge.
- Render auto-deployed this exact merge commit to the existing TEST service, and the deployment is LIVE as recorded above.

### Current actual completion state
- Implemented, CI-tested, deployed to Aloha-Bot TEST: receiver contract/schema validation and automated insert/update/delete coverage.
- Verified operationally: TEST process starts and `/health` returns 200.
- Not yet verified: a real manually selected match sent from AlohaScan, its resulting Bot database/dashboard record, a subsequent sender update, and an explicit removal through the actual AlohaScan UI.
- User restriction: do not access, inspect, change, restart, or operate AlohaScan/Frankfurt. If a live sender-side action is needed, tell the user exactly what to do and ask them to report the result. Do not ask for credentials or expose tokens.
- Production Aloha-Bot on STOCKHOLM has not been changed by this work. Do not promote TEST changes to production without the user's explicit approval and the agreed full validation.
- Do not say that the TEST environment is missing or non-functional without first checking the existing Render service and its latest deployment/health evidence.

### Mandatory working standard — deep and precise (level 3)

The user's explicit default for all Aloha-Bot work is **deep and precise**, not speed-oriented. Treat this as the normal operating mode in every session.

- Read and understand the relevant source and current project context before acting.
- Verify the active branch, commit, target environment, and deployment state before describing or changing them.
- Trace dependencies, data flow, edge cases, and likely side effects before changing code.
- Make the smallest justified change; do not broaden scope or introduce extra services/workarounds without a demonstrated need.
- Run the relevant tests and inspect their actual results. Add or adjust tests where the change warrants it.
- Verify the outcome at the correct level: source change, automated tests, deployed service, or real end-to-end behavior. Never treat one level as proof of another.
- Clearly label confirmed facts, assumptions, and unverified items. If evidence is missing or requires a user action, state the exact missing evidence and ask for the smallest necessary action.
- Prefer correctness, traceability, and reproducibility over response or implementation speed. Do not skip checks to finish faster.
- Record completed actions and observed outcomes in `docs/EXECUTION_LOG.md`; update this context when the authoritative state materially changes.

### Mandatory continuity procedure
1. At the start of every new Aloha-Bot session, read `docs/SESSION_CONTEXT.md` and the latest entries in `docs/EXECUTION_LOG.md` before proposing or performing work.
2. Check the actual repository branch and latest commit; check the current TEST service/deployment state before describing installation status.
3. Record every completed action in `docs/EXECUTION_LOG.md` with date/time (UTC), target environment, repository/branch, exact files/paths or service, exact commit/deploy IDs where available, action performed, observed result, and what remains unverified.
4. Distinguish facts observed directly from historical notes, assumptions, and pending user actions. Never record an intention as a completed action.
5. Update the concise current-state section here whenever a material milestone changes. Preserve historical log entries; do not silently rewrite history.
6. Never treat CI success as proof of deployment; never treat deployment health as proof of end-to-end integration.
7. Do not touch AlohaScan/Frankfurt or Aloha-Bot production/Stockholm without the user's explicit authorization.

---

# Aloha-Bot — Persistent Session Context

This document is the handoff record for future work. Read it before changing code or asking the user to repeat project context.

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

## 9. Trading product requirements — planned, not implemented by the reviewed backend

These are the user's stated target rules for the later execution milestone. They are **not implemented** by the code reviewed here:

- One active position at a time; sequential processing of the manually selected Aloha match queue.
- Market: Over 0.5 YES.
- Use 100% of available capital for each sequential entry (compounding), subject to later verified execution safeguards.
- Maximum effective entry price: 85 cents; 85¢ is a hard ceiling, not a target requiring a minimum price.
- Stop the sequence after a losing trade.
- Before entry, skip a match if a goal has already been scored, any red card exists, or match minute is beyond 50.
- Matches are selected manually in AlohaScan; Bot must not discover markets/events independently.
- Lambda is display-only and is not an entry signal.
- Real-money execution must not be enabled until paper tests, order reconciliation, idempotency, recovery and capital accounting are validated.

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
- Skip if a goal has already been scored, any red card exists, or minute is greater than 50.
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
`docs/SESSION_CONTEXT.md` on `fix/aloha-scan-payload-adapter`.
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

## 20. Lambda V2 Total receiver implementation — 2026-12-14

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
- The two Lambda values were separate fields; keep `lambda_total` and `lambda_v2_total` distinct and render only their actual numeric values. Never substitute probability or fabricate a missing value.

Corrections committed to `fix/aloha-scan-payload-adapter`:
- Match cards now load the actual home/away club logo URLs; if an image fails, they show a neutral text fallback, never a country flag.
- Match cards now show each side's yellow and red card counts.
- Removed the unsupported eligibility placeholder.
- Kept separate `Lambda Total` and `Lambda V2 Total` values, with an em dash when the source has not supplied a value.
- Removed the unused country-flag mapping/rendering code.

A safety branch `backup/ui-before-fix-20261214` was created at the pre-correction commit `42e8c547fe0ac1c8985ff73a7014d67be74abba5`. Do not delete it.

Latest UI code commit before this context update: `dbb998d19479afd53407d76b7030c80cf4ca4569`. GitHub Actions backend test workflow completed successfully for that code commit. The corrections are not yet deployed to Stockholm; the live service still runs the previously deployed commit until a controlled deployment is performed. Lambda V2 remains null in current dashboard records because the AlohaScan sender-side field transport has not yet been completed and verified. Do not claim end-to-end feed completion.


## 21. Approved unified match-card design — 2026-12-14

The user approved a single-piece match card. This is now the authoritative visual specification and supersedes previous multi-row/card-count designs:

- Keep the existing overall dashboard shell and all non-match sections unchanged.
- Each match is one unified card; do not divide it into separate sub-cards or three independent sections.
- Header is one row:
  - Left: competition-country flag, country name, and competition name.
  - Center: the Lambda symbol `λ` and the numeric value from `lambda_v2_total` only. Do not display labels such as “Lambda”, “Lambda V2”, or “Lambda Total”; do not display `lambda_total`.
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
- The displayed Lambda V2 value is passed through exactly from AlohaScan's `lambda_v2_total`; no calculation, fallback or substitution. Missing value displays `λ —`.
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

### Documentation revision identifiers
- Authoritative context refresh commit: `aa3d2710894b69f96ad5fca6f70cc3aac11c4276`.
- Append-only execution log created and its documentation update recorded through commit: `09d7cdd4c5bf90cb8c9664244816b8cb3e39ce60`.
- These are documentation-only commits; the app code currently running in Render TEST remains the separately verified deployment commit `8476d467765d2210a650afa934b6c83d7c4ee95e`.

## 2026-12-15 — Current integrated candidate (supersedes earlier component status)

- Current work branch: `work/complete-test-integration`; commit `c9b3360b3ca9b71be36a4dd1756eb4b803c2d89d`.
- Exact-head CI run `49545976061`: 156/156 backend tests passed, full application audit 14/14 with zero findings, Polymarket public API smoke passed.
- Reconciled the candidate Polymarket/PAPER/Telegram stack with TEST-specific AlohaScan JSON Schema validation, 50-fixture batch limit, 90-second heartbeat, persisted 5-minute VAR eligibility lifecycle, and open-position retention.
- SQLite schema is v5. It includes `match_eligibility`, isolated `paper_*` tables and `telegram_outbox`. Migrations from the prior schema were covered by tests.
- Gamma V1/V2 discovery, CLOB read-only, Market WebSocket, REST reconciliation (10 seconds), discovery retry (60 seconds), stale quote rejection (30 seconds), and event-triggered discovery wake are implemented.
- Dashboard pushes all implemented event updates over WebSocket, retains a 15-second keepalive/fallback, and displays the server quote-confirmation time to milliseconds plus an age estimate.
- PAPER and Telegram modules are implemented. PAPER requires its separate control token; Telegram requires bot token, destination chat ID and authorized numeric user ID. No credentials were configured in this integration branch.
- Real order execution, wallet auth, claims/redeems and real withdrawals remain disabled/not implemented.
- No AlohaScan source or configuration was changed. The sender still routes to Production; Render TEST has no independent ingest token, so real source-to-TEST delivery is not confirmed. Empty authenticated heartbeat is supported by the receiver.
- No Stockholm Production changes were made. TEST is ready for controlled deployment; after deployment, verify Render health/dashboard and complete iPhone Safari visual acceptance before any Production promotion.


## 2026-12-15 — VAR eligibility correction prepared on isolated TEST candidate

- TEST base verified: branch `test-environment/render`, commit `e8b37d83009d13f4add973e55d485c9794be0c02`; Render service `aloha-bot-test-n2hj` in Frankfurt is active and configured to deploy that branch after passing checks. Stockholm Production remains on `902931c7c5127120f1517ec8fb1858c5ed31ea28` and was not changed.
- Created isolated candidate branch `fix/goal-var-confirmation-test` from the exact TEST commit, rather than deploying the earlier Production-based candidate. The earlier candidate branch diverged substantially from TEST and is not suitable for direct deployment.
- Corrected `advance_eligibility`: first non-zero score starts a 300-second `goal_pending` period; the match remains visible while purchases are suspended; a later snapshot with a non-zero score at/after 300 seconds disqualifies it; a return to 0-0 resets the goal timer and restores eligibility, including when a goal-based disqualification had just occurred; a later new goal starts a fresh timer.
- An explicit goal-status field does not bypass the five-minute observation window. Missing/partial score snapshots cannot clear an active timer. Upcoming fixtures with no score remain eligible.
- Cartonasele roșii and finished status remain terminal exclusions. The minute-70 cutoff applies to a 0-0 match; a match with a goal under the five-minute VAR observation is not prematurely excluded merely because the clock reaches 70 during that window.
- Added unit and dashboard/SQLite integration regressions, including 4:59 pending, 5:00 exclusion, VAR annulment and restoration, a second goal/new timer, score omission, red-card terminal behavior, 0-0 at minute 70, and goal-pending at minute 70.
- Exact candidate HEAD at the time of this record: `9f4f0a6df1948fbb9bc15d003043d5eb4ab7fe4c`. GitHub Actions run `49584979887` passed; audit artifact `16902710301` reports 14/14 checks, 161 backend tests passed, zero findings. Live Polymarket smoke was skipped by the workflow condition.
- No AlohaScan sender/configuration or source infrastructure was accessed or changed. No Stockholm Production changes were made. TEST deployment and iPhone Safari visual acceptance are still pending; Production promotion remains prohibited until TEST is deployed, verified, visually accepted on iPhone, and explicitly approved.

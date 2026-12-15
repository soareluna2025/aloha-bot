# STATUS PROIECT ALOHA-BOT

## Medii
| Mediu | Stare | Observații |
|---|---|---|
| PRODUCȚIE — STOCKHOLM | Stabilă, neatinsă | Nicio modificare în timpul acestei etape de dezvoltare. |
| MEDIUL DE TEST — Render | LIVE, verificare funcțională în curs | Serviciu `aloha-bot-test-n2hj`, Frankfurt, ramura `test-environment/render`. |

## Reguli obligatorii
- Dezvoltarea și verificările tehnice/vizuale se fac exclusiv în MEDIUL DE TEST.
- Producția nu se modifică până când aplicația completă nu trece verificările tehnice și vizuale, inclusiv Safari pe iPhone, iar utilizatorul nu aprobă explicit promovarea.
- Nu se folosesc secrete, tokenuri, baze de date sau chei de producție în test.
- Nu se execută ordine reale; mediul de test folosește exclusiv PAPER, cu cont virtual.
- Modificările din MEDIUL DE TEST se publică automat prin ramura dedicată după verificările CI.
- GREEN înseamnă instalat și verificat live pentru funcția respectivă; simpla compilare sau existența codului nu este suficientă.

## Verificări confirmate
- Conexiune Render ↔ GitHub: confirmată.
- GitHub Actions pentru commitul inițial al mediului de test `8cf6dcfb90c24e24594b49830536d705cbb9b8fb`: SUCCESS (run `49419530671`).
- Render build: SUCCESS.
- Render deploy: LIVE (deploy `dep-dcg7s3o473hc739a8630`).
- Uvicorn: pornit; aplicația a raportat `Application startup complete`.
- Ruta `/health`: configurată ca health check Render; verificarea HTTP independentă și verificarea browserului rămân de făcut.
- URL generat de Render: https://aloha-bot-test-n2hj.onrender.com
- SQLite: izolată în `/tmp/aloha-bot-test.sqlite3`; datele se pot pierde la restart.
- AlohaScan: nu este conectat la test; nu există token de producție copiat.
- Polymarket: numai citire; ordine reale dezactivate.

## Arhitectură și progres
- Contractele și criteriile de acceptare pentru M1–M5 sunt documentate în [ARHITECTURA_MODULARA.md](ARHITECTURA_MODULARA.md).
- M1 Integrare AlohaScan: singura valoare Lambda relevantă pentru interfață este `lambda_total`, preluată informativ și păstrată ca valoare pre-meci; nu se folosesc `lambda_home`/`lambda_away`, nu se fac cereri de enrichment Lambda și Lambda nu influențează eligibilitatea sau tranzacționarea. Senderul AlohaScan existent transmite deja `lambda_total` în payload. Batch-ul este limitat la maximum 50 de meciuri, în concordanță cu senderul AlohaScan care trimite loturi de până la 50; eligibilitatea persistentă aplică fereastra VAR de 5 minute și eliminările pentru gol confirmat, roșu, FT sau minut peste 70. Galbenele sunt păstrate intern. Testele M1 pentru lifecycle/VAR au trecut în CI run `49424686645`; limita de 20 în run `49426937441`; minutul cu prelungiri în run `49426970963`. Conectarea live rămâne neconfirmată până când AlohaScan trimite primul batch autentificat către Render.
- M2 Identificare piețe: descoperirea este limitată la fixture-urile AlohaScan eligibile și la fereastra live/următoarele 36 de ore; evenimentele Gamma nu pot introduce meciuri independente. Sunt acceptate numai piețele Over 0.5 Goals YES; testele de asociere, linii alternative, ambiguitate și fixture-uri fără selecție AlohaScan au trecut în CI run `49426288692`.
- M3 Preț/order book: reconciliere REST periodică la ciclul de 10 secunde cât timp WebSocket este conectat; un eveniment WS mai nou câștigă în fața unui răspuns REST întârziat. Cotațiile mai vechi de 25 secunde sau neconfirmate sunt ascunse. Testele au trecut în CI run `49423700892`.
- M4 Tranzacționare/poziții: motor PAPER persistent implementat în test; capital virtual 50 USDC, intrare maximă 85¢, ieșire simulată la bid de minimum 99¢, comision sport inclus, o singură poziție globală. STOP oprește intrările noi, dar poziția activă este administrată în continuare. START/STOP controlează numai PAPER; ordinele reale rămân dezactivate. Testele de simulare/ledger au trecut în CI run `49425293952`; worker-ul PAPER, intrarea și administrarea poziției după STOP în run `49426726757`; mutarea meciului în poziția activă și badge-ul roșu în run `49426899710`.
- M5 Control/siguranță: heartbeat AlohaScan la ingestie, stale status după 90 secunde, blocare de intrare pentru snapshot mai vechi de 90 secunde, quote stale guard de 25 secunde și backoff WebSocket exponențial cu limită de 30 secunde. Teste de recuperare SQLite pentru poziție/capital sunt adăugate; validarea pe stocare persistentă Render rămâne limitată de planul Free și filesystem-ul temporar.
- Interfața: badge-ul roșu afișează numărul inclusiv pentru un singur cartonaș. Valorile întregi din capital/profit se afișează fără zecimale, iar separatorul de mii este localizat românește. Conectivitatea arată explicit „AȘTEAPTĂ FEED” pentru Aloha API și „AȘTEAPTĂ MECI” pentru Polymarket până la prima verificare reală; SQLite raportează starea bazei locale. Prețul rămâne în poziția actuală până la rafinarea finală. Validarea vizuală pe iPhone și testele browser/E2E încă nu au fost făcute.

## Următoarele acțiuni
1. Verificare HTTP externă pentru `/`, `/health`, `/api/v1/dashboard` și WebSocket.
2. Audit complet al modulelor și testelor existente.
3. Implementare incrementală în MEDIUL DE TEST, cu teste tehnice și actualizarea documentației.
4. Validare vizuală pe iPhone după ce aplicația este stabilă și populată cu fixture-uri de test.
5. Nicio promovare în STOCKHOLM fără aprobarea explicită a utilizatorului.

## Ultima actualizare
15 decembrie 2026. M1/M3/M4 au implementări și teste backend verzi pentru funcțiile validate anterior. Sesiunea 2: formatarea sumelor întregi fără zecimale și etichetele explicite de așteptare pentru Aloha API/Polymarket au fost implementate; testul pentru stările inițiale de conectivitate a trecut în CI run `49428741849`. Contractul Lambda a fost simplificat la `lambda_total` informativ: clientul suplimentar home/away și testele sale au fost eliminate, iar payload-ul este curățat de câmpurile home/away/V2. Testele pentru această simplificare sunt în CI run `49429030292` (în curs la ultima verificare). Render deploy pentru commitul `ec5de511` a devenit LIVE; commiturile ulterioare cu simplificarea Lambda sunt în coada de instalare. Feed-ul AlohaScan nu este încă conectat. Validarea vizuală pe iPhone rămâne necesară. Vezi [ENV_TEST_RENDER.md](ENV_TEST_RENDER.md) și [ARHITECTURA_MODULARA.md](ARHITECTURA_MODULARA.md).


## Blocaj prioritar identificat — AlohaScan → Render (15 decembrie 2026)

- Confirmare utilizator: același meci transmis din AlohaScan apare în AlohaBot PRODUCȚIE, dar nu apare în MEDIUL DE TEST.
- Inspecția read-only a scannerv2/api/utils/transmit-core.js arată că senderul are în prezent o singură destinație (TRANSMIT_BASE_URL) și un singur token (TRANSMIT_TOKEN). Nu există fan-out către două destinații. Prin urmare, transmiterea care ajunge în producție nu este transmisă automat și către Render.
- Render nu are setată cheia ALOHABOT_ALOHA_INGEST_TOKEN; endpointul de test răspunde 503 până când este configurată. Tokenul de producție nu va fi copiat în mediul de test.
- A fost identificată și corectată în Bot o neconcordanță independentă: AlohaScan trimite loturi de până la 50 de meciuri, în timp ce schema Bot accepta maximum 20. Limita Bot a fost ridicată la 50, cu teste pentru acceptarea a 50 și respingerea a 51. Commituri: f1a422e, cbf5126, c551eec, 02c1f6f; CI run 49430113228 în curs la ultima verificare.
- Nu este autorizată încă modificarea senderului sau a configurației FRANKFURT. Pentru a termina integrarea, este necesară autorizarea explicită pentru adăugarea unei a doua destinații exclusiv de test (Render), cu token separat, păstrând destinația de producție neschimbată. Nicio schimbare nu trebuie să redirecționeze sau să întrerupă feedul de producție.
- Nu declara integrarea verde până când un meci selectat este recepționat în Render, persistat în SQLite și afișat în dashboard, iar un update live ulterior actualizează același fixture.

## 2026-12-15 — Integrated stack prepared for TEST

- Integration branch: `work/complete-test-integration`, commit `c9b3360b3ca9b71be36a4dd1756eb4b803c2d89d`.
- Exact-head CI: 156/156 backend tests passed; full audit 14/14 checks passed with zero findings; read-only Polymarket public API smoke test passed. GitHub Actions run: `49545976061`.
- Aloha receiver: strict JSON Schema 1.0, batches up to 50, empty authenticated heartbeat supported, 90-second heartbeat timeout. Existing 5-minute VAR lifecycle retained. Per-match stale data is rejected by PAPER entry evaluation.
- Polymarket: Gamma V1/V2 discovery, keyset pagination, public CLOB, Market WebSocket primary stream, REST reconciliation every 10 seconds, discovery retry every 60 seconds, 30-second quote staleness, immediate discovery wake after Aloha selection changes.
- Dashboard: event-driven WebSocket pushes, 15-second keepalive/fallback, PAPER state updates, visible server quote-confirmation timestamp to milliseconds and live age estimate.
- PAPER: isolated tables and ledger, schema v5, token-protected controls; real order execution remains disabled.
- Telegram: durable outbox, delivery worker and authorized command polling are implemented; credentials remain unconfigured.
- Production Stockholm has not been modified. AlohaScan source/configuration has not been modified.
- The real AlohaScan-to-TEST feed remains unconfirmed because the sender currently targets Production and TEST has no separate ingest token. Do not mark the source integration operational until a selected fixture and a subsequent live update are received by TEST.
- Render TEST uses ephemeral local storage; isolated SQLite tests prove migration/restart behavior, but the free Render filesystem is not durable across redeploys.
- Next: merge this branch into `test-environment/render`, verify the Render deployment and public health/dashboard endpoints, then obtain iPhone Safari visual acceptance. No Production promotion before that acceptance and explicit approval.

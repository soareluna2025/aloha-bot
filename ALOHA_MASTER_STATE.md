# ALOHA MASTER STATE

Ultima actualizare: 18 decembrie 2026

## Update 2026-12-18 — eliminarea infrastructurii Polymarket public

Ramură izolată: `work/remove-public-polymarket-20261218`, bazată pe `feat/real-trading-deposit-wallet`. Draft PR #40 deschis pentru verificare; nu este merged. Nicio modificare nu a fost instalată în Production și nicio bază de date de pe server nu a fost atinsă.

Eliminate din această ramură:
- `backend/app/polymarket.py` — serviciul public de discovery/cotații/order book/rezoluții;
- `backend/app/polymarket_discovery.py`;
- `backend/app/polymarket_public_account.py`;
- `backend/app/polymarket_sdk.py`;
- rutele publice de status, discovery, refresh și price history;
- workerul public, sincronizarea publică de cont și callback-urile AlohaScan către serviciul public;
- scripturile și documentația dedicate testării API-urilor publice;
- testele care verificau fluxul public retras.

Păstrate: autentificarea privată, Deposit Wallet SDK, HMAC private-account sync, geoblock și relayer-ul privat. Aceste componente nu au fost încă unificate într-o singură instanță SDK; acesta este un pas ulterior.

Siguranță temporară:
- LIVE nu pornește workerul și endpoint-ul START răspunde 503 până la integrarea datelor de piață private;
- PAPER nu pornește monitorul și START este blocat;
- niciun motor nu folosește fallback public;
- AlohaScan rămâne sursa externă de fixture-uri, fără apel către serviciul public Polymarket.

Validare GitHub Actions: run #2057, commit `7e88fe55b044de3a1e331ac8e7429daa37e558ec` — 253 teste unitare PASS; audit complet PASS, 12 verificări, 0 findings (0 CRITICAL/HIGH). Ramura este verificată automat, dar PR #40 rămâne draft și nemerged; nu este instalată în Production.

Secțiunile istorice de mai jos descriu starea din 15 decembrie 2026 și nu mai reprezintă arhitectura codului din ramura de eliminare.


Ultima verificare: 15 decembrie 2026  
Scop: un singur registru de adevăr pentru continuarea proiectului. Acest document separă explicit codul din GitHub, codul testat și codul instalat efectiv. Nu deduce instalarea din existența unui commit sau dintr-un CI verde.

## 1. Reguli fixe

- **Singura destinație Production autorizată: STOCKHOLM (Suedia).**
- **FRANKFURT (Germania) este interzis:** nu se execută comenzi, nu se inspectează, nu se modifică serverul, serviciile, fișierele, bazele de date sau configurația.
- Nu se modifică AlohaScan și nu se schimbă endpoint-ul expeditorului.
- Nu se instalează nimic pe Stockholm fără inventarul de livrare, backup/rollback și aprobarea explicită a utilizatorului.
- Nu se activează ordine reale. Wallet, semnare, ordine, claim/redeem și retrageri reale sunt în afara implementării.
- Lambda: numai `lambda_total` static și informativ pe cardul meciului; fără `lambda_home`, `lambda_away`, recalculare live sau influență asupra deciziilor.

## 2. Repere GitHub verificate direct

Repository: `soareluna2025/aloha-bot` (privat), default branch `main`.

| Referință | SHA / stare | Ce înseamnă |
|---|---|---|
| `production/stockholm` | `c76eb292847724ca29b7da8f169cd394e1b1f8e5` | Baza de referință Production din GitHub; nu este o confirmare a SHA-ului live de pe server. |
| `fix/audit-critical-polymarket` | același SHA `c76eb292...` | În prezent identic cu referința Production; nu conține candidatul nou. |
| `work/complete-test-integration` | `d6d062c66f574ef77b05d563bbbf9e5013c60b93` | Candidat cu funcționalități suplimentare, dar istoric divergent față de Production. |
| PR #8 | Open, Draft, unmerged, `mergeable=false` | Bază `production/stockholm`, head `work/complete-test-integration`; **nu se integrează în forma actuală**. |
| PR #1 | Closed, fără merge formal | A fost închis manual pe 15 decembrie. Head-ul PR-ului era chiar SHA-ul `c76eb...`, iar referința `production/stockholm` fusese mutată direct la acel SHA prin fast-forward; deci codul din head a ajuns în referința GitHub Production fără butonul Merge al PR-ului. Nu există dovadă că a fost instalat pe server. |

Comparația GitHub dintre `production/stockholm` și `work/complete-test-integration` raportează `diverged`, 166 commit-uri ahead și 266 behind, cu baza comună `bd4787e304edfeb778a439a4d3e16ebb442e4607`. Acestea sunt numere de commit-uri, nu numere de funcționalități.

## 3. Ce conține baza Production din GitHub (arborele SHA c76eb292)

Fișierele backend prezente în arbore:
- `backend/app/aloha.py` — validare/normalizare ingestie Aloha.
- `backend/app/db.py` — SQLite și proiecția dashboard.
- `backend/app/main.py` — FastAPI, endpoint-uri, dashboard și monitorizare.
- `backend/app/paper.py` — modul PAPER de bază.
- `backend/app/polymarket.py` — integrare Polymarket read-only.
- `backend/app/polymarket_discovery.py` — discovery și asociere piețe.
- `backend/app/telegram.py` — outbox/integrare Telegram.

Frontend prezent: `frontend/index.html`, `frontend/assets/js/app.js`, `frontend/assets/css/app.css`.

Teste prezente: Aloha API, DB, PAPER, Polymarket, Polymarket discovery și Telegram.

Important: în acest arbore **nu există** fișierele candidate `backend/app/match_eligibility.py`, `backend/app/paper_engine.py`, `backend/app/paper_trading.py` sau schema JSON separată pentru batch-ul Aloha. Prezența modulului `paper.py` nu dovedește că monitorul automat, API-urile de control, Telegram inbound și panoul UI din candidatul nou sunt toate integrate aici.

Documentația Production conține rezultate istorice de audit live din 14 decembrie 2026: serviciul activ, SQLite integrity OK și endpoint-uri health/dashboard/Polymarket status HTTP 200. Aceste rezultate sunt snapshot-uri istorice, nu o verificare live făcută acum.

## 4. Ce aduce candidatul d6d062c6 față de Production

Comparația GitHub identifică aceste fișiere noi:
- `backend/app/match_eligibility.py`
- `backend/app/paper_engine.py`
- `backend/app/paper_trading.py`
- `backend/app/schemas/aloha-match-batch-1.0.schema.json`
- teste separate pentru contractul Aloha, schema JSON, migrarea DB, eligibilitate și PAPER engine/trading
- `docs/ARHITECTURA_MODULARA.md`
- `render.yaml` și `docs/ENV_TEST_RENDER.md` — strict legate de Render/test; **nu se promovează în Production**.

Fișierele comune modificate includ `aloha.py`, `db.py`, `main.py`, `polymarket.py`, `polymarket_discovery.py`, `telegram.py`, teste, README, documentație și frontend. Aceste diferențe trebuie reconciliate funcțional, nu copiate mecanic.

Funcționalități descrise și testate în candidatul nou:
1. Contract Aloha batch 1.0 cu validare JSON Schema, batch-uri și heartbeat autentificat.
2. Lifecycle eligibilitate meci, inclusiv fereastra de confirmare VAR de 5 minute.
3. Polymarket Gamma V1/V2, asociere strictă Over 0.5 Goals YES, CLOB read-only, Market WebSocket, REST reconciliation și Data API v2.
4. Validarea prospețimii cotațiilor și păstrarea fixture-ului cât timp există poziție PAPER deschisă.
5. Dashboard cu actualizări WebSocket și panou PAPER separat.
6. PAPER persistent, monitor automat, API de control protejat și ledger virtual; idle până la configurare și START manual.
7. Telegram outbox și comenzi PAPER cu allowlist numeric; neconfigurate până la introducerea securizată a credențialelor.
8. Teste de migrare SQLite și audit extins.

Acestea sunt capabilități ale candidatului din GitHub, **nu funcționalități confirmate ca instalate pe Stockholm**.

## 5. Dovezi CI disponibile

- Candidatul `d6d062c66f574ef77b05d563bbbf9e5013c60b93`: GitHub Actions run `49546603646`, SUCCESS.
- Înregistrarea de proiect pentru candidatul anterior `8ae7b01b139597c88634cf1f0d97adca723b51cd`: run `49473179185`, SUCCESS; 106/106 teste backend, audit 14/14, zero findings, live smoke public Polymarket PASS.
- Smoke-ul folosește payload-uri Aloha sintetice și API-uri publice Polymarket. Nu demonstrează transmiterea live din AlohaScan și nu demonstrează comportamentul pe Stockholm.
- CI verde nu înseamnă instalare Production și nu înlocuiește acceptanța vizuală Safari/iPhone.

## 6. Ce NU este confirmat

| Element | Stare corectă |
|---|---|
| SHA instalat efectiv pe Stockholm | NEVERIFICAT în această sesiune; SHA `c76eb...` este referința GitHub, nu dovadă de server. |
| Modificări locale pe checkout-ul Stockholm | NEVERIFICAT. |
| Versiunea reală a schemei SQLite de pe Stockholm în prezent | NEVERIFICAT acum; documentul vechi consemnează schema v2 la auditul din 14 decembrie. |
| Candidatul complet instalat pe Stockholm | NU există dovadă; documentația anterioară spune că nu a fost instalat. |
| Transmisie nouă reală AlohaScan → Aloha-Bot după integrarea nouă | NEVERIFICAT; nu s-a accesat AlohaScan. |
| Safari/iPhone visual acceptance | NEVERIFICAT. |
| Telegram live, token PAPER și balanță virtuală | Neconfigurate conform ultimului jurnal. |
| Ordine reale / wallet / claim / redeem / retrageri reale | NEIMPLEMENTATE și dezactivate. |

## 7. Configurația Stockholm de păstrat la orice livrare

Conform documentației și auditului istoric:
- checkout: `/home/alohabot/aloha-bot`
- serviciu: `aloha-bot-api.service`
- SQLite persistent: `/var/lib/aloha-bot/aloha-bot.sqlite3`
- env: `/etc/aloha-bot/aloha-bot.env` — secretele nu se afișează și nu se înlocuiesc
- Uvicorn privat Tailscale: `100.119.133.60:8081`
- Nginx: port public dashboard `8080`
- păstrează baza de date, fișierul env, unit overrides, Nginx și setările existente.
- orice migrare SQLite trebuie să aibă backup verificat și rollback înainte de restart.

Acestea sunt repere documentate; starea lor live trebuie verificată doar în pasul de pregătire a instalării, pe Stockholm.

## 8. Plan unic de finalizare

1. **Inventar live Stockholm (read-only):** confirmă SHA real, status Git, unit systemd/override, procese/porturi, schema SQLite și health. Nu se execută nimic pe Frankfurt.
2. **Reconciliere cod:** pornește din arborele Production și integrează selectiv fiecare funcție candidată; păstrează testele Production și adaugă testele candidate. Exclude configurația Render.
3. **Un singur candidat unificat:** un singur branch/PR de livrare; PR #8 nu se unește. Nu rescrie istoricul Production și nu mută referința Production înainte de acceptanță.
4. **Verificare exact-HEAD:** teste complete, audit, migrare SQLite v2→v4 pe DB temporară, smoke read-only și comparație de config. Niciun test nu folosește date/secrete reale.
5. **Raport de instalare:** inventar complet, SHA, fișiere/config afectate, migrare, backup și rollback.
6. **Aprobare explicită:** numai după raport se cere acordul pentru instalare pe STOCKHOLM.
7. **Instalare și confirmare:** backup, deploy controlat, health, dashboard, feed Aloha real și verificare iPhone. Actualizează acest document și jurnalul cu SHA instalat și probele reale.

## 9. Regula de continuitate între conversații

La începutul oricărei sesiuni Aloha-Bot:
1. Citește `ALOHA_MASTER_STATE.md`.
2. Citește numai completările ulterioare din `docs/EXECUTION_LOG.md`.
3. Verifică HEAD-urile GitHub și CI curente înainte de orice modificare.
4. Nu reia activități deja marcate finalizate cu dovezi.
5. Actualizează acest registru după fiecare etapă importantă, inclusiv SHA, rezultat CI, mediu și dacă s-a instalat sau nu.

**Următoarea acțiune unică:** reconcilierea atentă a codului candidat cu baza Production, după inventarul read-only al Stockholm. Nu cere utilizatorului comenzi repetitive; solicită o singură comandă doar dacă este indispensabilă pentru accesul la starea live. Nu atinge Frankfurt.

## 10. Explicația tehnică a PR #8 și PR #1 (verificată la 15 decembrie)

### PR #8 — de ce este `dirty`
GitHub marchează PR-ul ca `mergeable=false` / `mergeable_state=dirty`. Nu este o singură eroare de compilare; ramurile au editat independent aceleași fișiere critice și nu au o bază comună suficient de recentă pentru un merge automat sigur.

Fișiere cu modificări pe ambele părți și conflict de integrare funcțională:
- `backend/app/db.py`: Production are schema/migrarea și comportamentele sale SQLite; candidatul adaugă starea de eligibilitate și migrarea PAPER. Trebuie compuse fără pierderea datelor și a testelor Production.
- `backend/app/main.py`: ambele versiuni schimbă API-ul, ingestia și ciclul de viață FastAPI; trebuie reunite endpoint-urile și worker-ele fără dublare sau omiterea celor existente.
- `backend/app/polymarket.py`: ambele schimbă fluxurile de date/cotații; trebuie păstrate toate protecțiile Production și adăugate comportamentele candidate.
- `backend/tests/test_aloha_api.py`, `test_db.py`, `test_polymarket.py`: candidatul înlocuiește/reduce porțiuni din testele Production în loc să le păstreze pe toate. Exemple: testele Production pentru disconnect/heartbeat și late Lambda fill, migrarea v2→v4 și PAPER open-match, respectiv taxe/market resolution trebuie să rămână alături de testele noi.
- `deploy/aloha-bot.service`: diferență periculoasă: Production bind `100.119.133.60:8081`, timezone `Europe/Bucharest`; candidatul schimbă la `127.0.0.1:8081`, timezone `Europe/Stockholm`. Copierea candidatului ar rupe accesul Tailscale dacă nu se păstrează configurația live corectă.
- `frontend/assets/js/app.js`, CSS și HTML: ambele au modificări; trebuie păstrate comportamentele UI existente și adăugat panoul PAPER.
- `README.md`, `docs/SESSION_CONTEXT.md`, `docs/dashboard-api.md`: documentația Production este rescrisă/scurtată în candidat; trebuie îmbinată, nu înlocuită.
- `render.yaml` și `docs/ENV_TEST_RENDER.md` sunt exclusiv pentru Render și nu se livrează pe Stockholm.

`polymarket_discovery.py` este identic între cele două referințe la verificarea curentă; nu este un conflict de conținut în acel fișier. Lista de mai sus identifică suprapunerile critice observate, nu pretinde că fiecare fișier schimbat de PR are un conflict textual Git.

### PR #1 — de ce a fost închis fără Merge
Evenimentul GitHub arată că PR #1 a fost închis pe 15 decembrie de proprietarul repository-ului, fără motiv explicit în câmpul `state_reason`. PR-ul era Draft și descria explicit „no merge or deployment”. Head-ul lui era `c76eb...`; ulterior, `production/stockholm` a fost avansat direct la același SHA prin fast-forward. Prin urmare:
- nu a existat un merge formal al PR #1;
- codul din head-ul său este totuși prezent în referința GitHub `production/stockholm`;
- închiderea PR-ului nu demonstrează instalarea acelui cod pe serverul Stockholm.

Aceasta a fost o administrare neclară a PR-ului din partea mea; trebuia să documentez că referința Production fusese avansată direct și să nu las impresia că schimbările PR #1 au fost abandonate.


## 11. Audit tehnic inițial și stare confirmată după instalarea VAR — 15 decembrie 2026

**Raport detaliat:** [docs/AUDIT_TEHNIC_INITIAL.md](docs/AUDIT_TEHNIC_INITIAL.md). Acest raport este referința pentru auditul inițial; nu se reia auditul integral fără schimbări noi sau dovezi contradictorii.

- Production STOCKHOLM: utilizatorul a instalat commitul `b63d0ebafb5e16a8662be01d01e54dbf197a7933` pe `release/unified`; după restart, systemd a raportat `ActiveState=active`, PID `53223`, iar `/api/v1/polymarket/status` a răspuns HTTP 200 cu `mode=read_only` și `order_execution_enabled=false`. Aceste probe provin din terminalul utilizatorului, nu dintr-o nouă sesiune SSH efectuată în audit.
- Render TEST: `aloha-bot-test-n2hj`, ramura `test-environment/render`, deploy LIVE `a3c556aa20945f810e5e8d629bb564d75740bd4b`. Logurile consultate au înregistrat health-check `/health` 200; nu au fost returnate loguri error/warn în interogarea făcută.
- CI exact-head pentru Production commit `b63d0eb`: run `49589365955` SUCCESS, audit 14/14 PASS, backend 166/166 PASS.
- CI exact-head pentru TEST commit `a3c556a`: run `49585593718` SUCCESS, audit 14/14 PASS, backend 161/161 PASS.
- TEST și Production sunt divergente: TEST 131 commits ahead / 292 behind față de `b63d0eb`, bază comună `bd4787e304edfeb778a439a4d3e16ebb442e4607`. Nu se face merge mecanic.
- Auditul a identificat neconcordanțe între configurarea PAPER din `render.yaml` și modulul runtime importat din `backend.app.paper`, documentație Lambda V2 rămasă în `docs/aloha-integration.md`, documentație PAPER care indică alt modul runtime și persistență volatilă SQLite în Render Free `/tmp`.
- Feed-ul AlohaScan real nu este conectat la Render TEST; AlohaScan nu a fost accesat sau modificat. Contul personal Polymarket, ordinele reale și wallet-ul nu sunt implementate/activate.
- Acceptanța vizuală completă Safari/iPhone pe TEST rămâne deschisă.

**Această secțiune supersedează snapshot-urile istorice anterioare din acest fișier acolo unde acestea spun că commitul `b63d0eb` nu a fost instalat sau că serviciul Production nu a fost repornit.**

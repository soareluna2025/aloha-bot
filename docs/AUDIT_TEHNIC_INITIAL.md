# Aloha-Bot — audit tehnic inițial și inventar de continuitate

**Data auditului:** 15 decembrie 2026  
**Tip:** audit read-only; fără modificări de cod sau configurație în timpul inspecției  
**Scop:** păstrarea unei singure evidențe a stării verificate, pentru a nu repeta auditul integral fără motiv nou.

## 1. Rezumat executiv

Aloha-Bot are deja o bază funcțională consistentă: backend FastAPI, SQLite, recepție Aloha, logică de eligibilitate cu fereastră VAR, integrare publică Polymarket read-only, motor PAPER, outbox/worker Telegram și dashboard web. Există teste automate și audit static în CI.

Totuși, **nu toate componentele sunt validate operațional**. Codul și CI nu dovedesc singure că feed-ul real Aloha ajunge în TEST, că PAPER rulează cu configurația așteptată, că Telegram livrează mesaje sau că interfața TEST a trecut acceptanța vizuală pe iPhone.

Cel mai important rezultat al auditului este că **ramura Render TEST și ramura instalată în Production sunt divergente**. Nu trebuie tratate ca aceeași versiune și nu trebuie reunite mecanic.

## 2. Referințe și medii verificate

### Production — STOCKHOLM

- Repository code commit instalat: `b63d0ebafb5e16a8662be01d01e54dbf197a7933`, ramura `release/unified`.
- Dovadă furnizată în conversație: după instalare, `aloha-bot-api.service` a raportat `ActiveState=active`, PID `53223`.
- Dovadă furnizată în conversație: `GET /api/v1/polymarket/status` a răspuns `HTTP 200 OK`, cu `mode=read_only` și `order_execution_enabled=false`.
- Acestea sunt rezultate din terminalul utilizatorului; auditul de față nu a deschis sesiune SSH pe STOCKHOLM.
- Nu s-au efectuat modificări Production în cadrul auditului.

### TEST — Render Frankfurt

- Serviciu: `aloha-bot-test-n2hj`.
- Service ID: `srv-dcg7s38473hc739a83t0`.
- Ramură configurată: `test-environment/render`.
- Deploy curent la inspecție: `a3c556aa20945f810e5e8d629bb564d75740bd4b`, deploy `dep-dcgmd1p42hec7396t500`, stare Render `live`.
- Plan: Free; regiune Frankfurt; health-check `/health`; auto-deploy după verificările CI.
- Configurația declară SQLite la `/tmp/aloha-bot-test.sqlite3`. Nu există garanție de persistență după restart/redeploy pe filesystem-ul temporar al planului Free.
- Logurile Render consultate au inclus răspunsuri `GET /health` cu `200 OK`; interogarea logurilor `error/warn` nu a returnat înregistrări în fereastra consultată. Acesta este un snapshot, nu o garanție de uptime.
- Nu s-a modificat serviciul Render și nu s-a declanșat deploy.

## 3. Divergența dintre TEST și Production

Comparația GitHub dintre:

- Production/release: `b63d0ebafb5e16a8662be01d01e54dbf197a7933`
- TEST: `a3c556aa20945f810e5e8d629bb564d75740bd4b`

a raportat:

- status: `diverged`;
- TEST: 131 commit-uri ahead;
- TEST: 292 commit-uri behind;
- bază comună: `bd4787e304edfeb778a439a4d3e16ebb442e4607`.

Arborii conțin diferențe substanțiale în backend, teste, documentație și configurare. Exemple: TEST conține modulele `paper_engine.py` și `paper_trading.py`, în timp ce aplicația runtime din ambele ramuri importă `PaperEngine` din `backend.app.paper`. Această divergență trebuie reconciliată deliberat înainte de a considera TEST și Production echivalente sau de a promova cod între ramuri. Nu se face merge mecanic.

## 4. Dovezi CI și audit automat

### Commit Production — `b63d0eb`

- GitHub Actions run: [49589365955](https://github.com/soareluna2025/aloha-bot/actions/runs/49589365955) — SUCCESS.
- Raport audit atașat workflow-ului: 14/14 verificări PASS; zero findings CRITICAL/HIGH/MEDIUM/LOW/INFO.
- Teste backend: 166/166 PASS.
- JavaScript syntax, Python compileall, scanarea tiparelor de secrete și verificarea HTML ID/assets: PASS.
- Pasul de smoke test pentru API-urile publice Polymarket a fost executat cu succes.
- Smoke-ul public nu reprezintă o conectare la contul personal și nu testează ordine reale.

### Commit TEST — `a3c556a`

- GitHub Actions run: [49585593718](https://github.com/soareluna2025/aloha-bot/actions/runs/49585593718) — SUCCESS.
- Raport audit atașat workflow-ului: 14/14 verificări PASS; zero findings CRITICAL/HIGH/MEDIUM/LOW/INFO.
- Teste backend: 161/161 PASS.
- JavaScript syntax, Python compileall, scanarea tiparelor de secrete și verificarea HTML ID/assets: PASS.
- Aceste rezultate aparțin ramurilor/commit-urilor respective; nu sunt interschimbabile.

**Limita CI:** testele și smoke-ul folosesc teste automate, date sintetice și interfețe publice. Ele nu dovedesc transmiterea reală AlohaScan → Aloha-Bot, comportamentul pe un meci real, acceptanța Safari/iPhone sau livrarea Telegram live.

## 5. Inventarul componentelor

| Componentă | Ce există în cod | Stare verificată / limită |
|---|---|---|
| Backend FastAPI | Rute health, dashboard, ingestie, Polymarket, PAPER, Telegram și WebSocket | CI PASS; Production API health/status confirmate de utilizator |
| SQLite | Persistență pentru meciuri, stări, audit, PAPER și outbox | Teste de schemă/migrare PASS; baza Render TEST este pe `/tmp`, deci volatilă |
| Flux Aloha | Batch schema 1.0, Bearer auth, fixture ID stabil, deduplicare/ordine temporală, heartbeat | Cod/teste PASS; feed-ul real nu este conectat la Render TEST și nu a fost verificat în acest audit |
| Lambda | Se păstrează exclusiv `lambda_total`, static și informativ; câmpurile `lambda_v2_total`, `lambda_home`, `lambda_away` sunt eliminate la validare | Codul `aloha.py` confirmă limita; documentația `docs/aloha-integration.md` conține încă referințe vechi la Lambda V2 și trebuie corectată |
| Eligibilitate/VAR | Fereastră de 300 secunde, suspendarea cumpărării, revenire la 0-0 după anulare, excluderi pentru gol confirmat/roșu/FT și minut 70 la 0-0 | Teste CI PASS; observația pe un meci real rămâne validare separată |
| Polymarket | Discovery Gamma V1/V2, asociere strictă Over 0.5 Goals YES, CLOB public read-only, WebSocket, polling/reconciliere REST, istoric | Audit și smoke public PASS; nu există cont personal, wallet, API account, ordine sau stream autentificat |
| PAPER | `PaperEngine` din `backend/app/paper.py`, tabele virtuale persistente, monitor automat, API de configurare/control protejat prin token, ledger și protecții | Cod/teste PASS; configurarea și funcționarea efectivă în TEST nu au fost validate prin status API în acest audit |
| Telegram | Outbox persistent, worker, retry/deduplicare, status și comenzi PAPER cu allowlist numeric | Cod/teste PASS; livrarea reală și credențialele nu au fost verificate/configurate în acest audit |
| Frontend | HTML, CSS, JS, dashboard, panou PAPER și actualizări WebSocket | Verificările statice HTML ID/assets și JavaScript PASS; acceptanța vizuală TEST pe iPhone rămâne de făcut |
| Execuție reală | Nicio integrare de cont/ordine reale în pachetul curent | Dezactivată/neimplementată; în afara etapelor PAPER actuale |

## 6. Probleme și neconcordanțe identificate

### A. Divergență mare între ramuri — prioritate ridicată

TEST și Production au istoric divergent (131 ahead / 292 behind). Orice integrare între ele trebuie făcută prin reconciliere funcțională și teste, nu prin merge direct.

### B. Configurația PAPER din Render nu corespunde clar modulului runtime

`render.yaml` din ramura TEST declară `PAPER_TRADING_ENABLED=true`, `PAPER_INITIAL_CAPITAL_USDC=50`, `PAPER_MAX_BUY_PRICE=0.85`, `PAPER_MIN_SELL_PRICE=0.99` și `PAPER_MAX_MATCH_MINUTE=70`.

În schimb, `backend/app/main.py` importă `PaperEngine` din `backend.app.paper`, iar modulul `backend/app/paper.py` nu citește aceste variabile de mediu. Modulele `paper_engine.py` / `paper_trading.py` există în arbore, dar nu sunt importate de entrypoint-ul runtime observat. Prin urmare, valorile declarate în Render nu trebuie presupuse ca fiind aplicate motorului actual. Trebuie clarificat un singur contract de configurare PAPER înainte de testarea capitalului și pragurilor.

### C. Documentație rămasă în urmă

- `docs/aloha-integration.md` descrie încă păstrarea/afișarea `lambda_v2_total`, în contradicție cu limita actuală din cod și cerința proiectului: numai `lambda_total`.
- `docs/ARHITECTURA_MODULARA.md` indică `paper_engine.py` ca motor curent și descrie capital implicit de 50 USDC; entrypoint-ul runtime importă însă `PaperEngine` din `paper.py`.
- `docs/ENV_TEST_RENDER.md` descrie setările Render, dar trebuie sincronizat cu implementarea runtime reală și cu starea actuală a deploy-ului.
- Registrul istoric conține snapshot-uri dinaintea commiturilor curente; acest raport devine referința auditului inițial și trebuie legat din registrul principal.

### D. Persistență TEST

Render TEST folosește plan Free și SQLite în `/tmp`. Soldul PAPER, pozițiile și istoricul pot dispărea la restart/redeploy. Pentru testare de durată trebuie decis ulterior dacă se acceptă resetarea datelor sau se aprobă stocare persistentă. Nu s-a schimbat planul și nu s-a creat disk.

### E. Feed real Aloha și acceptanță iPhone

- Documentația TEST precizează că senderul AlohaScan încă trimite către receiverul Production; nu există feed real conectat la Render TEST.
- Nu s-a accesat sau modificat AlohaScan.
- Nu s-a făcut o verificare HTTP independentă completă a dashboard-ului Render și nici o acceptanță vizuală Safari/iPhone pe TEST.
- Captura Production analizată anterior confirmă afișarea dashboardului și a cardurilor, dar nu înlocuiește acceptanța completă a tuturor ecranelor și stărilor.

## 7. Ordinea de continuare — fără a repeta auditul

1. **Fluxul Aloha și datele sportive:** clarificăm o metodă sigură de testare în TEST fără a schimba senderul AlohaScan; verificăm contractul și maparea exclusiv `lambda_total`.
2. **Reconcilierea ramurilor și a documentației:** stabilim cum păstrăm baza Production și cum aducem TEST la o bază coerentă; corectăm contractul PAPER și referințele Lambda vechi.
3. **Polymarket de test:** validăm automatizarea de discovery, asociere, quote, order book, prospețime și reconectare pe fixture-uri de test.
4. **PAPER:** clarificăm variabilele de configurare, tokenul de control, capitalul virtual și comportamentul monitorului; apoi testăm complet fără ordine reale.
5. **Telegram:** configurare și verificare live numai după ce utilizatorul furnizează/introduce securizat credențialele.
6. **CSS și interfață:** audit vizual pe ecrane iPhone, apoi corecții controlate pentru aliniere, fonturi, cifre, linii, carduri, spațieri și responsive.
7. **Acceptanță integrală și documentație:** teste complete, capturi acceptate, registru sincronizat.

Verificarea VAR pe meci real rămâne separată și în așteptarea confirmării utilizatorului. Conectarea contului personal Polymarket și trecerea la tranzacții reale sunt un proiect ulterior, separat.

## 8. Limitele acestui audit

- Auditul a fost read-only: GitHub, CI, metadate Render și loguri Render.
- Nu s-au schimbat fișiere de cod, secrete, variabile Render, baze de date sau servicii.
- Nu s-a făcut deploy/restart.
- Nu s-a accesat AlohaScan.
- Nu s-a conectat un cont Polymarket, nu s-a accesat wallet și nu s-a plasat niciun ordin.
- Nu s-a activat PAPER și nu s-a configurat capital virtual în timpul auditului.

**Regulă de continuitate:** nu se reia auditul integral la fiecare conversație. Se pornește de la acest raport și se verifică numai schimbările de cod/deploy sau punctele care au rămas explicit neverificate.


## 9. Etapa 2 — revizie statică a fluxului Aloha și datelor sportive

**Revizuită:** ramura Render TEST `test-environment/render`, commit deploy `a3c556aa20945f810e5e8d629bb564d75740bd4b`. Aceasta este o verificare de cod și teste; nu este validare end-to-end cu feed real.

### Confirmat în cod și teste
- Endpoint: `POST /api/v1/integration/aloha/matches`, protejat cu Bearer token; comparația tokenului folosește `hmac.compare_digest`.
- Contractul JSON Schema este versiunea 1.0; batch-ul acceptă maximum 50 meciuri.
- `source_match_id` trebuie să fie egal cu `str(source.fixture_id)`; timestamp-urile trebuie să includă timezone.
- Batch gol este acceptat ca heartbeat autentificat; feed-ul Aloha devine stale/disconnected după 90 secunde fără ingestie.
- Actualizările mai vechi sunt ignorate; duplicatele identice sunt numărate; actualizările noi păstrează ordinea locală existentă.
- `lambda_total` este păstrat ca valoare pre-meci imuabilă; `lambda_v2_total`, `lambda_home` și `lambda_away` sunt eliminate.
- Datele scorului, minutului, cartonașelor și golurilor sunt mapate în dashboard; eligibilitatea este actualizată la ingestie.
- Există endpoint separat DELETE pentru eliminarea explicită a unui meci selectat.
- La inserare/actualizare, serviciul notifică monitorul Polymarket; dashboard-ul este difuzat prin WebSocket.

### Teste relevante existente
- autentificare Bearer și respingerea identificatorului fixture nepotrivit;
- ingestie payload reprezentativ, deduplicare și respingerea update-urilor vechi;
- batch gol ca heartbeat și limita de 50 / respingerea peste 50;
- eliminare explicită prin DELETE;
- fereastra VAR de 5 minute și restaurare după revenirea scorului la 0-0;
- pragul minutului 70;
- fallback de țară pentru competiții domestice;
- completarea tardivă o singură dată a `lambda_total`.

### Două puncte care trebuie confirmate înainte de validarea live

1. **Eliminarea din selecția Aloha:** un POST cu lista curentă adaugă/actualizează meciurile, dar omiterea unui meci din batch nu îl șterge automat din Bot. Ștergerea se face prin endpointul DELETE dedicat. Nu avem dovadă în repository-ul Aloha-Bot că senderul extern apelează DELETE când utilizatorul scoate un meci din selecție. Trebuie confirmat acest contract, fără a modifica AlohaScan în această etapă.
2. **Câmpurile cartonașelor roșii:** JSON Schema nu face obligatorii obiectul `cards` sau câmpurile `home_red` / `away_red`; modelul Pydantic le completează implicit cu zero. Dacă senderul omite aceste valori, aplicația poate interpreta lipsa datelor ca „zero cartonașe roșii”. Trebuie confirmat că senderul transmite explicit ambele numere la fiecare snapshot; dacă nu, contractul trebuie schimbat fail-closed înainte de PAPER.

### Starea reală a integrării
- Documentația TEST spune că feed-ul AlohaScan nu este conectat la Render TEST; senderul existent continuă să trimită către receiverul Production.
- Interogarea logurilor Render pentru ruta de ingestie nu a returnat înregistrări de request în fereastra consultată. Absența acestor loguri nu este, singură, dovadă că nu a existat trafic.
- Nu s-a accesat AlohaScan, nu s-a folosit token de producție și nu s-a trimis un payload către endpointul public TEST.
- Prin urmare: **revizia statică și acoperirea CI sunt PASS; fluxul real AlohaScan → Render TEST rămâne NEVERIFICAT.**

**Următorul pas pentru etapa 2:** confirmarea contractului de ștergere și a prezenței câmpurilor roșii, apoi o probă controlată de ingestie în TEST cu token de test separat. Nicio modificare AlohaScan și nicio schimbare Production.

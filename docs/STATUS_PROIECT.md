# ALOHA-BOT — Registrul de stare al proiectului

Acest document este registrul obligatoriu de lucru și de livrare. Pentru fiecare componentă separăm implementarea, testarea și instalarea în producție. VERDE înseamnă că funcționalitatea este instalată pe STOCKHOLM și funcționează confirmat în producție; un test reușit în GitHub/CI nu este suficient. Documentul conține snapshot-uri istorice; statusul curent este în secțiunea 10 de la final. Specificația activă a strategiei rămâne în secțiunea 5, iar limita Lambda în secțiunea 6.

## Legendă

- 🟢 **VERDE — ÎN PRODUCȚIE:** instalat pe STOCKHOLM, pornit și confirmat funcțional în producție.
- 🟡 **GALBEN — PREGĂTIT PENTRU INSTALARE:** implementat și verificat în GitHub/CI, dar încă neinstalat sau neconfirmat în producție. Asistentul trebuie să anunțe explicit utilizatorul că este pregătit pentru instalare și să solicite aprobarea pentru comandă.
- 🔴 **ROȘU — DEFECT / INCOMPLET:** lipsește, testele eșuează sau comportamentul nu respectă cerința.
- ⚪ **NEVERIFICAT:** nu există dovezi suficiente nici pentru confirmarea testării, nici pentru confirmarea funcționării.

## 1. Infrastructura aplicației

**Stare convenită: 🟢 VERDE — OK**

Baza acestei confirmări: auditul live executat pe STOCKHOLM (Suedia), la 14 decembrie 2026. Rezultatele de mai jos sunt cele observate la acel audit.

| Verificare | Stare | Dovadă / rezultat |
|---|---|---|
| Backend și serviciu systemd | 🟢 VERDE | Serviciul activ, `ActiveState=active`, `SubState=running`; ExecStart confirmat pe `100.119.133.60:8081`. |
| Baza SQLite | 🟢 VERDE | `integrity_check=ok`; zero erori foreign key; schema version 2; fără tabele lipsă. |
| API de health | 🟢 VERDE | `GET /health` a răspuns HTTP 200. |
| API dashboard | 🟢 VERDE | `GET /api/v1/dashboard` a răspuns HTTP 200; schema dashboard verificată. |
| API Polymarket status | 🟢 VERDE | `GET /api/v1/polymarket/status` a răspuns HTTP 200; stare read-only; execuția ordinelor dezactivată. |
| Rutele API principale | 🟢 VERDE | Rutele cerute de audit au fost găsite în aplicație. |
| Fișierele esențiale | 🟢 VERDE | Fișierele obligatorii au fost prezente. |
| Integritatea structurii frontend | 🟢 VERDE | ID-urile HTML verificate fără duplicate; asset-urile frontend prezente. |
| Scanarea secretelor hardcodate | 🟢 VERDE | Auditul nu a detectat secrete hardcodate în fișierele scanate. |
| Conexiunea inițială Dashboard WebSocket | 🟡 GALBEN — TEST PUNCTUAL | A fost observată conexiunea și recepția snapshot-ului inițial la audit; asta nu confirmă livrarea continuă și nu este acceptată ca funcționalitate complet livrată în producție. Rămâne de implementat/validat fluxul complet și apoi de instalat/confirmat. |

### Limita confirmării pentru infrastructură

- Confirmarea WebSocket de mai sus privește conexiunea și snapshot-ul inițial. Fluxul continuu și reconectarea sunt verificate separat la pilonul Polymarket / interfață.
- Verificările sunt rezultatele auditului din 14 decembrie 2026; nu reprezintă o nouă inspecție în timp real efectuată la fiecare actualizare a acestui document.
- Infrastructura este considerată închisă ca etapă de bază. Nu redeschidem acest punct fără o problemă nouă sau o verificare care contrazice dovezile.

## 2. Integrarea Polymarket

🟡 **ÎN LUCRU — verificare și remediere pe puncte**

Se verifică separat fiecare cerință: restricția exclusivă Over 0.5 Goals YES, discovery, V1/V2, CLOB Best Ask, WebSocket, polling, reconectare, validitatea cotației, precizie și timestamp, test comparativ și scalare. Nu se marchează verde până când fiecare cerință este bifată cu dovadă.

### 2.1 Actualizarea prețului — 🟡 GALBEN

**Comportamentul implementat în GitHub:**
- Polling REST CLOB la fiecare ciclu de 10 secunde pentru cartea YES și Best Ask.
- WebSocket actualizează cartea și prețul imediat la evenimentele primite.
- La conectarea/reconectarea WebSocket se face resynchronizare prin GET /book.
- Versiunile cărților împiedică răspunsurile REST întârziate să suprascrie actualizările WebSocket.
- Prețul nu este invalidat doar pentru că piața nu a emis schimbări; conexiunea este verificată separat prin heartbeat.
- Dacă un ciclu REST eșuează temporar, o cotație validă existentă este păstrată cât timp WebSocket rămâne conectat. Dacă nu există o cotație validă sau WebSocket este deconectat, prețul rămâne invalid/—.

**Remediere GitHub:**
- Commit cod: `3a5bfc149db378154e55198e1c26b8391c0fc54c` — nu mai șterge cotația validă la o eroare REST izolată cât timp WebSocket este activ.
- Commit test: `2516ffa6564c17028ba2005fd367213aae0d4f92` — test pentru păstrarea cotației valide la eșec REST temporar.
- Testul nou este adăugat. GitHub Actions pentru commitul de testare a trecut: workflow run `49404468084`, job `backend-tests`, toate etapele raportate cu succes (inclusiv auditul complet al aplicației).
- Aceste modificări sunt în branch-ul `fix/audit-critical-polymarket`; nu sunt confirmate ca instalate pe STOCKHOLM.
- Verificarea live a actualizării continue, a reconectării și a comportamentului în producție rămâne deschisă.

**Limită importantă:** polling-ul REST este la 10 secunde; actualizările dintre cicluri trebuie să vină prin WebSocket. Nu înseamnă că REST interoghează CLOB în fiecare secundă.

### 2.2 Starea terminală a meciurilor — 🟡 GALBEN, remediere în GitHub

**Defect identificat:** ciclul de monitorizare marca meciul terminat ca `finished`, îl elimina din selecția activă Aloha, apoi bucla de curățare îl putea suprascrie cu `not_selected`, deoarece ID-ul nu mai apărea în lista activă.

**Corecție implementată:**
- Curățarea folosește acum metoda `_mark_not_selected()`.
- Dacă starea persistată este `finished`, metoda nu o modifică.
- Meciurile nefinalizate care ies din selecția Aloha continuă să fie marcate `not_selected`.
- Cotația și order book-ul sunt deja invalidate la finalizare; această corecție păstrează starea terminală și motivul finalizării.

**Teste adăugate:**
- `test_finished_fixture_is_not_overwritten_as_not_selected`.
- `test_unselected_non_finished_fixture_is_marked_not_selected`.

**Dovezi și livrare:**
- Implementare inițială și teste pe branch-ul de remediere: commits `9ed6f78ad53cd9b00426df88ab4d02c93aceef0c` și `2dd59f57063abaa32eb6731d34df08896a764620`.
- Pentru a evita instalarea celor 50 de commituri din branch-ul larg, corecția a fost izolată pe baza exactă a commitului STOCKHOLM confirmat `be0462cb76ddd48049ed8d01e623aa1435234082`.
- Hotfix izolat: branch `hotfix/preserve-finished-fixtures`; cod `7a5448263a475f5d2bb46b35b2be89546495e803`; teste `09f6edde41c8253b7d2145c795f55147b788db16`; PR #2 către `production/stockholm`.
- GitHub Actions pe hotfix-ul izolat: run `49407095171`, job `backend-tests` — SUCCESS; compilarea și toate testele backend au trecut.
- PR #2 a fost integrat prin squash în `production/stockholm`, commit `bd4787e304edfeb778a439a4d3e16ebb442e4607`.
- Instalare STOCKHOLM: efectuată la 14 decembrie 2026; repository-ul serverului este pe branch `production/stockholm`, `HEAD=bd4787e304edfeb778a439a4d3e16ebb442e4607`.
- Backup Git creat înainte de checkout: `backup/pre-finished-hotfix-20261214222205`.
- Serviciul `aloha-bot-api.service` a fost repornit; `ActiveState=active`, PID `37537`, pornire `2026-12-14 22:23:04 UTC`; jurnalul confirmă startup complet fără eroare.
- Verificare live după restart: `GET /api/v1/polymarket/status` și `GET /api/v1/dashboard` au răspuns `200 OK`. API-ul raportează `mode=read_only`, `order_execution_enabled=false`, Polymarket `connected`, 4 meciuri urmărite, 2 piețe asociate și 0 `needs_review`.
- Confirmare limitată: commitul corect este instalat, serviciul și API-urile sunt funcționale, iar comportamentul este acoperit de testele CI. În momentul verificării nu exista un meci în stare `finished` pentru a observa direct ciclul de curățare în producție; prin urmare, comportamentul exact al tranziției terminale rămâne ⚪ NEVERIFICAT live. Nu declarăm încă această corecție VERDE funcțional; instalarea este efectuată, dar validarea scenariului real rămâne deschisă.

## 3. Modul obligatoriu de lucru și livrare

1. Lucrăm pe componente/puncte individuale, în ordinea stabilită de utilizator.
2. Pentru fiecare punct consemnăm separat: implementarea în GitHub, rezultatul testelor CI, starea instalării pe STOCKHOLM și rezultatul verificării live.
3. Un test local sau GitHub Actions reușit înseamnă doar că punctul este verificat în acel mediu. Nu înseamnă că este instalat și nu justifică status VERDE.
4. Când codul este complet și testele relevante trec, dar nu este instalat, statusul este GALBEN — PREGĂTIT PENTRU INSTALARE. Asistentul îi spune clar utilizatorului: „Este pregătit pentru instalare în producție pe STOCKHOLM.” Nu continuă să repete verificări deja trecute și nu îl prezintă ca fiind deja în producție.
5. Instalarea se face prin comanda convenită cu utilizatorul, numai după aprobarea lui explicită. După instalare se verifică serviciul și comportamentul real al funcționalității. Numai atunci punctul trece în VERDE.
6. Dacă funcționalitatea este deja în producție și funcționează confirmat, rămâne VERDE; nu se reia auditul fără o problemă nouă sau dovezi contradictorii.
7. Registrul se actualizează în repository după fiecare modificare de cod/configurație, test, instalare, verificare sau schimbare de status. Fiecare actualizare notează commitul, mediul și dovezile disponibile.
8. La fiecare etapă, asistentul comunică doar starea utilă: ce este verde în producție, ce este galben și pregătit pentru instalare, ce este roșu/neimplementat și care este următoarea comandă necesară.
9. Nu se face merge, deploy sau modificare pe STOCKHOLM fără autorizarea explicită necesară. AlohaScan/Frankfurt rămâne neatins fără autorizare separată.

## 4. Evidența sincronizării documentației — 14 decembrie 2026

A fost introdusă regula ca deciziile și modificările importante să fie vizibile din mai multe puncte de intrare ale repository-ului, nu doar dintr-un singur document.

- `README.md`, commit `ea5a3e5fae1a89f0f1eb5a5444f557d1a23a69a2`: adăugat ghidul „Project records and handoff rules”, rolul fiecărui document și legătura către registrul central.
- `PLANUL_PROIECTULUI.md`, commit `a8ea0368e18bd5115441e7792f01ec868b27d10a`: adăugată secțiunea „Registrul central și continuitatea lucrului”, cu aceleași reguli și roluri documentare.
- Acest fișier rămâne sursa autoritară pentru statusul componentelor, dovezi și instalarea în producție.
- Nu s-au modificat codul aplicației, configurația serverului sau producția Stockholm; acestea sunt modificări de documentație pe branch-ul `fix/audit-critical-polymarket`.
- Stare: 🟡 documentația este actualizată în GitHub; nu este instalare de aplicație și nu necesită deploy pe Stockholm.



## 5. Polymarket — public market-data integration (15 decembrie 2026)

**GALBEN — pregătit pentru instalare, neverificat în Production**

**Branch:** `fix/audit-critical-polymarket`  
**Commit verificat:** `505487f0`  
**PR:** #1 — Draft, nemerged  
**GitHub Actions:** run `49451498745` — success  
**Audit artifact:** `16838192215`

### Implementat

- Gamma `/events/keyset` cu cursor pagination și cereri explicite pentru V1 și V2, mai întâi prin Soccer tag, cu fallback pe series.
- Secondary `-more-markets` event prin keyset, tot cu V1 și V2.
- Kickoff bazat pe `startTime`/game-start, nu pe `endDate`.
- Asociere strictă a pieței full-match `O/U 0.5`; respinge team totals, halves și alte linii.
- Identificatori V1 și V2 separați: `tokenId/clobTokenIds` pentru V1 și `positionId/positionIds` pentru V2. Preferă identificatorii la nivel de outcome; folosește array-urile legacy ca fallback. Lipsa/conflictul protocolului, lipsa asset ID sau condition ID blochează asocierea.
- CLOB REST `/book`, market WebSocket pentru actualizări live și Data API v2 `/prices-history` pentru istoric V1/V2.
- Invalidează cota la `market_resolved`; șterge adâncimea veche la `best_bid_ask`; estimarea paper folosește numai depth complet.
- Retry limitat pentru erori tranzitorii 429/5xx și transport.
- Matching-ul pentru 200 fixture-uri este calculat o singură dată per snapshot și reutilizat.

### Dovezi

- Audit automat: **14 verificări**.
- Teste backend: **54/54 PASS**.
- Probleme CRITICAL/HIGH/MEDIUM/LOW: **0**.
- Singurul INFO: integrarea Telegram nu este implementată.
- Testul de 200 fixture-uri: aproximativ **2,0 secunde** în GitHub Actions.
- Smoke live public V1: Adelaide United–Brisbane Roar, `O/U 0.5`, CLOB best ask 0.96, WebSocket `book`, 24 puncte Data API history.
- Smoke live public V2: Al Hazem SC–Al Qadisiyah Saudi Club, `O/U 0.5`, CLOB best ask 0.989, WebSocket `book`, 24 puncte Data API history.
- Smoke-urile au folosit doar API-uri publice Polymarket din GitHub Actions. Nu au plasat ordine și nu au modificat aplicația sau datele Aloha-Bot.

### Limite și următorul pas

- Codul nu este instalat pe Stockholm/Production; de aceea statusul rămâne GALBEN, nu VERDE.
- Nu s-a făcut deploy nici pe Aloha-Bot TEST, nici pe Production.
- Nu a fost verificat încă un fixture real selectat în aplicația Aloha-Bot de la ingest până la piața Polymarket și nici interfața vizuală pe iPhone/Safari.
- Execuția reală rămâne dezactivată: fără wallet, semnare, plasare/anulare ordine sau User WebSocket autentificat.
- La acest snapshot istoric, Telegram rămânea neimplementat. Secțiunea 11 consemnează starea actuală: worker/outbox, notificări PAPER și comenzi PAPER cu allowlist numeric implementate, dar neconfigurate și neverificate live.
- AlohaScan este exclusiv sursă externă de date; repository-ul și infrastructura sa nu au fost accesate sau modificate.
- Instalarea pe Stockholm/Production necesită aprobarea explicită a utilizatorului.


## 6. Lambda field boundary — 15 decembrie 2026

**Status: GALBEN — corecție implementată, CI PASS; neverificată în Production.**

- Este păstrat și expus exclusiv `lambda_total`, ca informație statică pre-match pe cardul meciului.
- `lambda_v2_total`, `lambda_home` și `lambda_away` sunt eliminate din payload la validare; nu sunt persistate și nu apar în dashboard.
- Prima valoare validă `lambda_total` devine imuabilă. Dacă valoarea inițială este null, prima valoare validă ulterioară poate completa câmpul o singură dată.
- `lambda_total` nu influențează eligibilitatea, cumpărarea, vânzarea sau deciziile botului.
- Testele de ingestie verifică explicit că variantele interzise nu ajung în baza de date sau în răspunsul dashboard-ului.


## 7. Actualizare finală — integrare Aloha, Polymarket și Telegram (15 decembrie 2026)

**Branch:** `fix/audit-critical-polymarket`  
**Commit verificat:** `37a1ac85a3f8d74170df5d574ea5bd661e00824f`  
**PR:** #1 — Draft, deschis, nemerged  
**GitHub Actions:** run `49455438057` — success pe exact commitul verificat  
**Audit artifact:** `16838969536`

### Rezultat verificat
- Audit: **14/14 PASS**.
- Teste backend: **66/66 PASS**.
- Findings CRITICAL/HIGH/MEDIUM/LOW/INFO: **0**.
- Flux end-to-end în CI: ingestie autentificată Aloha-Bot → SQLite → Gamma V1/V2 → CLOB `/book` → WebSocket-ul aplicației → Data API v2 → dashboard.
- Două fixture-uri sintetice au fost procesate în baza izolată CI.
- V1: Adelaide United–Brisbane Roar; best ask 0.96; quote valid prin WebSocket; 25 puncte Data API.
- V2: Al Hazem SC–Al Qadisiyah; best ask 0.989; quote valid prin WebSocket; 25 puncte Data API.
- Dashboard-ul a expus ambele cotații cu `quote_valid=true` și `quote_connection=websocket`.
- `order_execution_enabled=false` a fost verificat; nu s-a plasat niciun ordin.

### Corecții suplimentare
- Matcher-ul nu mai acceptă o coincidență de kickoff când numai o echipă este recunoscută.
- Candidații multipli echivalenți din Aloha sau Gamma sunt marcați ambigui; nu se selectează arbitrar o piață.
- Au fost adăugate teste pentru toate aceste cazuri.
- Telegram are acum worker Bot API opțional și outbox SQLite persistent: deduplicare la enqueue, recuperare după restart, retry cu backoff, tratarea HTTP 429 și erorilor permanente, referință de eveniment și endpoint `GET /api/v1/telegram/status`.
- Notificările operaționale sunt legate de selecția/eliminarea meciurilor, starea Aloha API, starea Polymarket, asocierea pieței și rezolvarea pieței.

### Starea reală și limite
- Telegram: **GALBEN — implementat în cod și testat cu MockTransport; neconfigurat și neverificat live**. Lipsesc valorile `TELEGRAM_BOT_TOKEN` și `TELEGRAM_CHAT_ID` în environment-ul serverului.
- Testul de integrare a folosit payload-uri Aloha sintetice; nu a fost verificată o nouă transmisie reală provenită de la AlohaScan. Repository-ul și infrastructura AlohaScan nu au fost accesate sau modificate.
- PAPER core există acum separat în tabele SQLite dedicate și este CI-verificat; integrarea cu monitorizarea automată a tuturor meciurilor, controlul autentificat și dashboard-ul rămâne incompletă. Nu există ordine reale, API de cont, claim/redeem sau retrageri reale.
- Niciun deploy Aloha-Bot TEST/Production nu a fost efectuat. Stockholm/Production a rămas neatins.
- Nicio tranzacție reală nu a fost executată.
- PR #1 rămâne Draft/open/unmerged. Instalarea și activarea necesită aprobarea explicită a utilizatorului.


## 8. Reconfirmare finală a branch-ului — 15 decembrie 2026

**HEAD verificat înaintea actualizărilor exclusiv documentare:** `45a150b86292680d95dae97089755a54077378e5`  
**GitHub Actions:** `49455702262` — success pe exact HEAD  
**Audit artifact:** `16838963751`

- Audit complet: **14/14 PASS**.
- Teste backend: **66/66 PASS**, 3,774 secunde.
- Findings: **0**, inclusiv INFO.
- Test live integrat: două fixture-uri sintetice Aloha-Bot, asociere Gamma V1/V2, CLOB, WebSocket-ul aplicației, Data API v2 și dashboard.
- V1: best ask 0.96, 24 puncte Data API.
- V2: best ask 0.989, 24 puncte Data API.
- Telegram: cod și teste MockTransport PASS; `telegram_configured=false`, livrarea reală nu este verificată.
- Nu s-a accesat/modificat AlohaScan; nu s-a făcut deploy Aloha-Bot TEST/Production; nu s-au plasat ordine.
- PR #1 rămâne Draft/open/unmerged. Orice instalare pe Stockholm necesită aprobare explicită.


## 9. Ultima reverificare a branch-ului — 15 decembrie 2026

**HEAD verificat înaintea acestei actualizări documentare:** `11fd5319edc2dcd43af6834def865eb06259ae9b`  
**GitHub Actions:** `49455914478` — success pe exact HEAD  
**Audit artifact:** `16838529665`

- 14/14 verificări PASS; 66/66 teste backend PASS; 0 findings, inclusiv INFO.
- Live end-to-end Aloha-Bot PASS cu două fixture-uri sintetice și API-urile publice Polymarket.
- V1: best ask 0.96, cotație WebSocket validă în dashboard, 25 puncte Data API.
- V2: best ask 0.989, cotație WebSocket validă în dashboard, 25 puncte Data API.
- Telegram: implementat și testat cu transport simulat, dar neconfigurat; nu s-a trimis un mesaj real.
- Fără acces/modificări AlohaScan, fără deploy Aloha-Bot, fără acces la wallet/cont și fără ordine reale.
- PR #1 rămâne Draft/open/unmerged.


## 5. Specificația de tranzacționare primită de la utilizator — 15 decembrie 2026

**Stare: GALBEN — PAPER engine, monitor automat, API de control și comenzi Telegram cu allowlist implementate și testate; neconfigurate și neinstalate în TEST. Execuția reală nu este implementată și nu este activată.**

Specificația de referință păstrează numerotarea pozițiilor completate din lista inițială; pozițiile goale 1, 4, 6 și 34 au fost eliminate fără renumerotarea celorlalte reguli. Referința completă și interpretările sunt în `docs/SESSION_CONTEXT.md`, secțiunea 29.

Cerințe-cheie:
- wallet dedicat; cheia privată exclusiv pe server, niciodată în GitHub/loguri/Telegram/API;
- exclusiv meciuri selectate și trimise de AlohaScan; numai Over 0.5 Goals total meci, YES;
- intrare numai live, scor 0-0, fără roșu, minut <70; monitorizare simultană a tuturor meciurilor selectate;
- preț maxim 85¢ și cumpărare FOK; verificare finală a datelor și order book-ului imediat înainte de ordin;
- o singură poziție globală și o singură intrare per meci; capitalul disponibil integral, comision inclus;
- vânzare la Bid ≥99¢; dacă nu se vinde, păstrare până la rezolvare; fără stop-loss, mediere sau cumpărări suplimentare;
- pierderea oprește botul, iar repornirea este manuală;
- reconciliere obligatorie la restart; orice neconcordanță blochează intrările/retragerile;
- după fiecare 10 tranzacții închise, dacă balanța depășește 100 USDC și nu există poziții deschise, retragere doar a surplusului, lăsând exact 100 USDC pentru compunere;
- STOP blochează intrările și retragerile noi, dar continuă gestionarea poziției deschise;
- Telegram limitat la ID-ul autorizat; notificări și jurnal cu timestamp și motiv.

**Puncte deschise:** trebuie configurat securizat ID-ul Telegram și validate operațiunile de claim/redeem/retragere. Regula 32 a fost eliminată la cererea utilizatorului și nu face parte din implementare.

**Nu s-a schimbat codul, wallet-ul, configurația serverului sau Production.** Nu s-au plasat ordine și nu s-au efectuat retrageri. Execuția reală rămâne dezactivată.


## 7. SNAPSHOT AUTORITATIV — 15 decembrie 2026

**Branch:** `fix/audit-critical-polymarket`  
**HEAD:** `fc354a011c722efbe250fb4e2787de06d53c386f`  
**PR #1:** Draft, open, unmerged; fără merge/deploy.  
**Ultima verificare exact-HEAD înregistrată:** GitHub Actions `49456105535` pe `9ed86d82561e1bb4fae078a78b632d6e298a3774`; documentele ulterioare au fost actualizate separat, iar CI-ul exact pe `fc354a...` trebuie verificat după următoarele modificări.

| Componentă | Stare curentă | Limită verificării |
|---|---|---|
| Polymarket public read-only V1/V2, matcher, CLOB, Market WebSocket, Data API history | 🟡 Implementat și CI verificat | Nu este instalat/validat pe STOCKHOLM; nu există API de cont/ordine autentificat. |
| Aloha-Bot ingestion, SQLite, dashboard projection, Lambda boundary | 🟡 Implementat și CI verificat în teste sintetice | Nu există dovadă nouă de transmisie reală AlohaScan; AlohaScan rămâne în afara scope-ului. |
| Telegram outbox/worker | 🟡 Implementat și testat cu transport simulat | `TELEGRAM_BOT_TOKEN`/`TELEGRAM_CHAT_ID` nu sunt configurate; livrarea reală și allowlist-ul de control nu sunt validate. |
| Paper trading/state machine/ledger | 🔴 Neimplementat | Urmează implementarea și testele în mediu izolat, fără ordine reale. |
| API de cont, ordine reale, redeem/claim și retrageri | 🔴 Neimplementat/nevalidat | Necesită documentație oficială actuală, testare sigură și aprobare separată; fără wallet/secrete. |
| Dashboard final și validare Safari/iPhone | ⚪ Neverificat complet | Nu se pretinde acceptanță vizuală fără verificare pe dispozitiv. |
| Aloha-Bot TEST / STOCKHOLM Production | ⚪ Nicio instalare nouă autorizată | Production nu se modifică fără aprobare explicită. |

**Reguli active:** minut strict sub 70; doar `lambda_total` static/informativ; specificația de strategie din secțiunea 29. Orice text istoric contrar din acest document este supersedat. Telegram este implementat în cod, nu live-configurat. Nu s-au efectuat ordine, retrageri sau deploy.


## 10. SNAPSHOT AUTORITATIV CURENT — 15 decembrie 2026

*Snapshot anterior; secțiunea 11 de mai jos este actualizarea ulterioară și are prioritate pentru integrarea PAPER/Telegram.*

**Branch:** `fix/audit-critical-polymarket`  
**Latest code-bearing commit at this historical snapshot:** `c8c84607bd4d71a0fbc561038c64f5d03d5b4604`  
**PR #1:** Draft, open, unmerged; fără merge/deploy.  
**CI exact code HEAD:** run `49470477636` — SUCCESS.  
**Audit artifact:** `16846613293` (14/14 checks, 105/105 tests, zero findings, live public smoke PASS).

### Verificare exactă
- Full audit: **14/14 PASS**, zero findings.
- Backend tests: **105/105 PASS**.
- Live public Polymarket smoke: **PASS**; 377 evenimente Soccer, 368 cu metadate V2, două fixture-uri sintetice V1/V2 procesate prin ingestion SQLite, Gamma, CLOB, WebSocket-ul aplicației, Data API v2 și dashboard.
- V1 sample: Adelaide United–Brisbane Roar, best ask 0.96, 24 puncte Data API.
- V2 sample: Al Hazem SC–Al Qadisiyah, best ask 0.979, 24 puncte Data API.
- `telegram_configured=false`; `order_execution=disabled`.

### Status componente

| Componentă | Status | Limită |
|---|---|---|
| Polymarket public read-only V1/V2, matcher, CLOB, WebSocket, Data API | 🟡 Implementat și CI/live-smoke verificat | Nu este instalat/validat pe STOCKHOLM după această serie de modificări. |
| Aloha-Bot ingestion, SQLite, dashboard projection, Lambda boundary | 🟡 CI/live-smoke verificat cu payload-uri sintetice | Nu există transmisie nouă din AlohaScan; AlohaScan este în afara scope-ului. |
| Telegram worker/outbox + inbound PAPER commands | 🟡 Implementat și testat cu transport simulat | Fără token/chat ID și fără ID autorizat configurate; fără livrare sau comandă live verificată. |
| PAPER persistent core | 🟡 Core implementat și 91 teste trecute | Nu este legat de bucla automată de monitorizare, API/control UI sau dashboard; nu este activat în niciun mediu. |
| Paper monitor loop + control/auth + UI | 🔴 Incomplet | Necesită implementare și validare în TEST. |
| Cont Polymarket, ordine reale, claim/redeem, retrageri reale | 🔴 Neimplementat | Nicio cheie/wallet autorizată; nicio ordine permisă. |
| Safari/iPhone visual acceptance | ⚪ Neverificat | Necesită testare efectivă pe dispozitivul utilizatorului. |
| Aloha-Bot TEST / STOCKHOLM Production | ⚪ Nicio instalare nouă | Nu s-a făcut deploy; Production rămâne neatinsă în această etapă. |

### Limite și siguranță
- Fee model: V1/V2 citesc schedule-ul specific pieței din Gamma; lipsa sau invaliditatea metadatelor blochează simularea. Rezoluția este acceptată numai din piață Gamma închisă, cu outcome YES/NO exact 1/0.
- Paper withdrawal este doar o mișcare virtuală în ledger; nu există apel către wallet sau rețea.
- PaperEngine nu trimite ordine reale și nu are integrare cu API-uri autentificate de cont/ordine. API-urile de control PAPER sunt protejate separat cu token.
- Nu s-a accesat sau modificat AlohaScan, nu s-a configurat Telegram, nu s-a configurat wallet, nu s-au plasat ordine și nu s-au efectuat retrageri.
- PR #1 rămâne Draft/open/unmerged. Niciun merge sau deploy nu este autorizat de această etapă.


## 11. SNAPSHOT DE INTEGRARE PAPER + TELEGRAM — 15 decembrie 2026

**Latest code-bearing commit:** `4e33ff55e11395651cc907f81015901bee874305`  
**Exact-head CI:** `49471494429` SUCCESS — 106/106 teste, audit 14/14, live smoke PASS.  
**Audit artifact:** `16847406844`.  
**PR #1:** Draft/open/unmerged.

### Ce este implementat în cod
- PAPER monitor loop în FastAPI lifespan, idle implicit.
- Selecție exclusiv din meciurile trimise de Aloha; primul candidat eligibil observat câștigă, iar simultanele se departajează după kickoff și fixture ID.
- Persistență și monitorizare a poziției după FT sau eliminarea meciului din lista Aloha.
- Fee schedule Gamma V1/V2, simulare FOK cu balanța virtuală integrală și fee, vânzare completă la Bid ≥99¢, rezoluție Gamma YES/NO exactă.
- Ledger PAPER separat, reconciliere la restart, loss latch, STOP care continuă gestionarea poziției deschise, verificarea retragerii virtuale la fiecare 10 tranzacții închise.
- API PAPER protejat cu `ALOHABOT_PAPER_CONTROL_TOKEN`.
- Comenzi Telegram PAPER acceptate doar de la ID numeric configurat prin `TELEGRAM_AUTHORIZED_USER_ID`; update offset persistent și refuzuri neautorizate auditate. Controlul Telegram este considerat activ numai după un poll reușit în ultimele 15 secunde.
- Notificări în outbox pentru buy/sell/result/withdrawal virtual/stop/errors și pragul de 10 meciuri.

### Ce rămâne neconfigurat sau neverificat
- `ALOHABOT_PAPER_CONTROL_TOKEN` nu este setat; `TELEGRAM_AUTHORIZED_USER_ID` nu este setat.
- `TELEGRAM_BOT_TOKEN` și `TELEGRAM_CHAT_ID` nu sunt configurate; nu există livrare Telegram live.
- Balanța virtuală PAPER nu este configurată; PAPER nu este pornit.
- Dashboard UI pentru PAPER și validarea vizuală Safari/iPhone nu sunt finalizate.
- Nu s-a instalat sau testat această versiune în TEST; nu s-a modificat STOCKHOLM Production.
- Nu există ordine reale, API de cont/ordine, claim/redeem sau retrageri reale; nicio cheie/wallet nu este configurată.
- AlohaScan nu a fost accesat sau modificat; CI a folosit payload-uri sintetice.


## 12. PAPER dashboard controls — 15 decembrie 2026

**Status implementare GitHub: GALBEN — interfață PAPER adăugată pe branch; validarea exact-HEAD CI și verificarea Safari/iPhone trebuie confirmate separat.**

- Dashboard-ul are acum panou PAPER separat: balanță virtuală disponibilă/blocată, număr de tranzacții închise, stare și poziție virtuală deschisă.
- Sunt expuse doar acțiunile protejate PAPER: verificare status, configurare sold virtual, START, STOP și resetarea manuală a loss latch-ului cu motiv.
- Tokenul este introdus explicit și rămâne numai în memoria paginii curente; nu este salvat în browser. Comenzile mutative rămân dezactivate până la un status autentificat cu succes.
- Interfața nu apelează endpointurile live /api/v1/bot/start sau /api/v1/bot/stop. Execuția reală rămâne dezactivată.
- Nu s-au configurat tokenuri, Telegram, balanță virtuală și nu s-a făcut deploy în MEDIUL DE TEST sau în PRODUCȚIE.
- Acceptanța vizuală Safari/iPhone rămâne neconfirmată și necesită verificare pe dispozitiv. TEST și Production rămân neatinse până la aprobarea explicită.
- API-uri de cont/ordine reale, wallet, claim/redeem și retrageri reale: NEIMPLEMENTATE.
- AlohaScan nu a fost accesat sau modificat.

### Verificare CI și delimitarea exactă

- Workflow run 49472829189 — SUCCESS pentru commitul aec70613544debae49741f144be410c0b3ea99f9.
- Audit: 14/14 verificări PASS, zero findings; JavaScript syntax (node --check), HTML ID/assets, compileall, secret scan și backend tests incluse.
- Backend tests: 106/106 PASS în 5,051 secunde.
- Live public Polymarket smoke: PASS pe două fixture-uri sintetice; V1/V2, CLOB, Market WebSocket, Data API v2 și proiecția dashboard confirmate; execuția reală dezactivată.
- HEAD-ul curent PR #1 este a8c22e3eaeac4f6d8e8e6c29d0620a10e3ab349f; acesta conține ulterior doar o ajustare CSS pentru grila desktop, care nu este inclusă în run-ul de mai sus. Prin urmare, run-ul nu este prezentat ca exact-HEAD CI.
- Niciun deploy TEST/Production, nicio configurare de token/sold/Telegram și nicio operațiune reală. Acceptanța iPhone rămâne nevalidată.
### Corecție suplimentară de siguranță UI

- Commit `d6bcfc191ce3b1a2c8f9bd1b6f175e73469e8a82`: UI diferențiază răspunsul POST confirmat de eșecul reîncărcării statusului; după un status necunoscut, toate comenzile mutative rămân dezactivate până la reverificare autentificată.
- Această modificare este mai nouă decât CI run `49472829189`; verificarea exactă a commitului nu este încă disponibilă. Nu declarăm commitul verde până la CI.
- Nu s-a făcut deploy sau configurare.
### Reverificare finală exactă — PAPER dashboard

- Commit verificat: `8ae7b01b139597c88634cf1f0d97adca723b51cd`; GitHub Actions run `49473179185` — SUCCESS pe exact commit.
- Audit: 14/14 PASS, zero findings; HTML IDs/assets, JavaScript syntax, Python compileall, secret scan și teste backend PASS.
- Backend tests: 106/106 PASS în 4,357 secunde.
- Live public Polymarket smoke: PASS — 378 evenimente Soccer, 369 cu metadate V2, două fixture-uri sintetice; V1/V2, CLOB, Market WebSocket, Data API v2 și dashboard validate.
- Include panoul PAPER și corecția pentru confirmarea POST separată de refresh-ul statusului. Execuția reală rămâne disabled; Telegram neconfigurat.
- Acest CI nu validează transmisia reală AlohaScan, deploy-ul TEST, acceptanța Safari/iPhone sau Production. Acestea rămân porți separate; nu s-a făcut deploy.

## 13. Starea curentă după reconcilierea cu STOCKHOLM Production — 15 decembrie 2026

**Branch candidat:** fix/audit-critical-polymarket  
**PR #1:** https://github.com/soareluna2025/aloha-bot/pull/1 — deschis, Draft, neintegrat  
**Head verificat funcțional:** f03c42e4bdd64c817931903decd8b58976d9e35c  
**CI exact-head:** run 49475464621 — SUCCESS  
**Audit:** 14/14 verificări PASS, zero findings  
**Polymarket public smoke:** PASS — 378 evenimente Soccer, 369 cu metadate V2, două fixture-uri sintetice; V1/V2, CLOB, Market WebSocket, Data API v2 și proiecția dashboard validate.

### Reconciliere și corecții
- PR #1 a fost retargetat de la feat/realtime-over05-v1-v2 la production/stockholm.
- Istoricul candidatului a fost reconciliat cu HEAD-ul production/stockholm printr-un merge commit, fără suprascrierea codului funcțional. Compare: ahead 254, behind 0; GitHub raportează PR mergeable.
- A fost verificată configurația operațională documentată în README: Uvicorn trebuie să rămână pe 100.119.133.60:8081, iar Nginx servește dashboard-ul public pe 8080. O încercare intermediară de revenire la vechiul unit file 0.0.0.0:8080 a fost respinsă de auditul static cu un finding HIGH; configurația privată Tailscale a fost restaurată și exact-head audit a trecut.
- Fișierul deploy/aloha-bot.service din candidatul actual păstrează bind-ul privat Tailscale.

### Pachet candidat inclus
- Aloha receiver/SQLite/dashboard și păstrarea Lambda total.
- Polymarket Gamma V1/V2, potrivirea exclusivă full-match Over 0.5 YES, CLOB, WebSocket și Data API v2.
- PAPER engine persistent, monitor automat, API de control și interfață PAPER.
- Telegram outbox și control opțional prin allowlist; încă neconfigurat.
- Execuția reală rămâne dezactivată; nu există wallet, ordine reale, claim/redeem sau retrageri reale.

### Decizie și limite de instalare
- Utilizatorul a ales explicit prima instalare completă direct în STOCKHOLM Production deoarece numai acel endpoint primește transmisiunile reale AlohaScan. MEDIUL DE TEST nu primește datele sursei în configurația actuală. Nu modifica AlohaScan.
- Aceasta este pregătire de cod, nu deploy: Production nu a fost modificată, PR #1 nu a fost integrat, niciun serviciu nu a fost repornit.
- Instalarea efectivă va necesita acces securizat la server pentru backup SQLite, verificarea statusului/versiunii curente, păstrarea fișierului de environment, instalarea dependențelor, restart controlat și verificarea health + Nginx + transmisiune Aloha. Rollback-ul trebuie pregătit înainte de restart.
- Telegram, ID autorizat, tokenul PAPER și orice setări/chei de wallet sau retragere se configurează ulterior, după ce aplicația este instalată și funcționează, conform instrucțiunii utilizatorului. Nicio cheie nu se pune în Git sau chat.
- Smoke-ul CI a folosit payload-uri Aloha sintetice și API-uri Polymarket publice; nu a testat încă o transmitere nouă din AlohaScan. Safari/iPhone visual acceptance rămâne de făcut după instalare.

**Stare:** cod candidat GALBEN (CI exact-head PASS); instalarea Production, fluxul Aloha real și acceptanța iPhone rămân NEVERIFICATE.


## 14. Test de migrare SQLite și ultima validare a candidatului — 15 decembrie 2026

**Ultimul commit cu cod/teste:** 8800450af0cf4fc18da4faf161604b944a72676f  
**Exact-head CI:** run 49475789337 — SUCCESS  
**Audit:** 14/14 PASS, zero findings  
**Polymarket live smoke:** PASS; două fixture-uri sintetice V1/V2, 378 Soccer events, 369 cu metadata V2; CLOB, Market WebSocket, Data API v2 și dashboard projection verificate.

- Adăugat test de migrare care reproduce schema Stockholm v2, păstrează o selecție existentă cu lambda_total și confirmă upgrade-ul către schema v4 cu tabelele PAPER și Telegram.
- Candidatul continuă să păstreze serviciul pe 100.119.133.60:8081 privat Tailscale; Nginx public rămâne pe 8080.
- PR #1 este open/Draft/unmerged, target production/stockholm; compare: ahead 260, behind 0; GitHub raportează mergeable.
- Codul PAPER rămâne izolat și idle implicit. Control token și sold virtual neconfigurate. Telegram, ID autorizat, wallet, cheia/adresa retragerii și orice execuție reală sunt amânate conform instrucțiunii utilizatorului.
- Nicio instalare Production, nicio repornire de serviciu, nicio modificare AlohaScan și nicio operațiune reală.

**Stare actuală:** candidatul de cod este GALBEN și verificat la nivel GitHub/CI. Instalarea și verificarea fluxului real AlohaScan trebuie făcute împreună cu utilizatorul pe STOCKHOLM Production, cu backup și rollback înainte de restart. Acceptanța vizuală Safari/iPhone rămâne după instalare.


## 15. Audit tehnic inițial — stare verificată la 15 decembrie 2026

**Raport complet:** [AUDIT_TEHNIC_INITIAL.md](AUDIT_TEHNIC_INITIAL.md). Nu reluăm auditul integral fără modificări noi sau dovezi contradictorii.

### Production — STOCKHOLM
- Commit instalat de utilizator: `b63d0ebafb5e16a8662be01d01e54dbf197a7933` (`release/unified`).
- După restart: `aloha-bot-api.service` active, PID `53223`.
- `GET /api/v1/polymarket/status`: HTTP 200; `mode=read_only`; `order_execution_enabled=false`.
- Dovezile de mai sus sunt output-uri furnizate de utilizator în conversație.

### TEST — Render Frankfurt
- Serviciu `aloha-bot-test-n2hj`, branch `test-environment/render`, deploy LIVE la commit `a3c556aa20945f810e5e8d629bb564d75740bd4b`.
- Health-check `/health` a apărut cu HTTP 200 în logurile Render; interogarea error/warn nu a returnat înregistrări.
- SQLite este configurată în `/tmp/aloha-bot-test.sqlite3` pe plan Free; persistența după restart/redeploy nu este garantată.

### CI
- Production `b63d0eb`: run `49589365955` SUCCESS; audit 14/14; backend 166/166.
- TEST `a3c556a`: run `49585593718` SUCCESS; audit 14/14; backend 161/161.
- CI nu validează feed-ul real AlohaScan, contul Polymarket personal, Telegram live sau acceptanța vizuală iPhone.

### Constatări prioritare
1. Ramurile TEST și Production sunt divergente (131 ahead / 292 behind; merge-base `bd4787e304edfeb778a439a4d3e16ebb442e4607`); necesită reconciliere deliberată.
2. `render.yaml` declară setări PAPER pe care `backend/app/paper.py`, importat de runtime din `main.py`, nu le citește. Modulele `paper_engine.py` / `paper_trading.py` nu sunt importate de entrypoint-ul runtime observat.
3. `docs/aloha-integration.md` încă descrie Lambda V2, în contradicție cu contractul curent: numai `lambda_total`.
4. Documentația PAPER indică alt modul runtime și capital inițial 50 USDC fără dovadă că setarea este aplicată de motorul curent.
5. TEST folosește SQLite în `/tmp`, deci capitalul și istoricul virtual pot fi pierdute la restart/redeploy.
6. Feed-ul real AlohaScan nu este conectat la TEST; nu a fost accesat AlohaScan.
7. Acceptanța vizuală completă pe iPhone pentru TEST rămâne de făcut.

**Nu s-au modificat codul aplicației, setările Render, bazele de date, Production, AlohaScan, wallet-ul sau contul Polymarket în cadrul auditului.**


## 16. Etapa 2 — revizie statică flux Aloha (15 decembrie 2026)

**Stare: GALBEN — codul și testele CI PASS; feed-ul real în Render TEST NEVERIFICAT.**

- Ramura examinată: `test-environment/render`, deploy `a3c556aa20945f810e5e8d629bb564d75740bd4b`.
- Confirmate în cod: Bearer auth, JSON Schema 1.0, batch max 50, fixture ID consistency, timestamp timezone, deduplicare, respingerea update-urilor vechi, păstrarea ordinii, `lambda_total` imuabil, eliminarea Lambda V2/home/away, heartbeat 90 secunde, update dashboard/WebSocket și eligibilitate VAR.
- Testele CI includ payload reprezentativ, duplicate/stale, batch gol heartbeat, limită 50, DELETE explicit, VAR, minut 70, fallback țară și late Lambda fill.
- **Limită de ștergere:** POST-ul nu șterge automat meciurile omise din batch; eliminarea se face prin DELETE. Trebuie confirmat dacă senderul extern trimite această cerere la scoaterea unui meci din selecție.
- **Limită de siguranță:** schema nu cere `cards.home_red` și `cards.away_red`; modelul le completează implicit cu 0. Trebuie confirmat că senderul transmite explicit ambele câmpuri la fiecare snapshot; dacă nu, lipsa datelor trebuie tratată fail-closed.
- Feed-ul AlohaScan nu este conectat la Render TEST conform documentației mediului; nu s-a accesat AlohaScan și nu s-a trimis un payload real.
- Revizia codului și CI sunt PASS; validarea end-to-end a feed-ului real rămâne deschisă.

**Următorul pas:** confirmarea contractului DELETE și a câmpurilor red-card, apoi probă de ingestie pe TEST cu token separat de test. Fără modificări AlohaScan sau Production.


## 17. Real Deposit Wallet — API security and SDK read-only (16 decembrie 2026)

**Stare: CI PASS; verificarea live pe server Stockholm PENDING.**

- Branch: `feat/real-trading-deposit-wallet`; commit după implementarea SDK: `70807b1b786a7157285bdefe9080c0adfb6dfe88`.
- API: Bearer auth fail-closed pentru dashboard, setările BOT, START/STOP, refresh Polymarket și toate rutele account; WebSocket cere autentificare în primul mesaj, înainte de snapshot.
- Frontend-ul cere tokenul la runtime și îl ține numai în sesiunea browserului. Nu există token real în surse.
- Endpoint-ul de ingestie AlohaScan a rămas neschimbat.
- Scriptul de instalare pregătește UFW: portul 8080 permis doar prin `tailscale0`, deny general. Scriptul nu a fost rulat.
- SDK 0.24.0 acceptă `credentials=ApiKeyCreds`. Adapterul verifică read-only credențialele CLOB active și obligatoriu `GET relayer-v2 /deployed?address=...&type=WALLET`; numai `deployed: true` permite `AsyncSecureClient.create()`.
- Identitatea este verificată după create: signer `0xC9a322421D9107986A6Da226214D4e541ED9741C`, wallet `0xe3de7d713fac453f61ff4cd6a82292d17ff33aca`, tip `DEPOSIT_WALLET`.
- Endpoint protejat de verificare: `GET /api/v1/polymarket/account/sdk-identity`. Adapterul nu este apelat automat de dashboard.
- Secretul owner key este permis doar ca `polymarket-owner-private-key` în systemd credentials; nu a fost creat/provizionat. MetaMask rămâne activ până la validarea SDK pe server.
- CI pe commitul `0043f21`: audit 14/14, 0 findings; CI pe commitul `70807b1` a trecut. Testele live Polymarket au rămas SKIPPED.
- Nu s-au rulat instalarea, UFW, deploy/restart, tranzacții, ordine, transferuri sau retrageri.

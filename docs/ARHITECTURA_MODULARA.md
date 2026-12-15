# Arhitectura modulară Aloha-Bot

> Document de lucru pentru MEDIUL DE TEST. Nu autorizează modificări în AlohaScan/FRANKFURT, Cartelinho/Lambda sau PRODUCȚIE/STOCKHOLM și nu autorizează ordine reale.

## Principii fixe

- AlohaScan este sursa unică pentru selecția meciurilor și datele de fotbal. Aloha-Bot nu calculează xG, Lambda sau alte statistici sportive.
- Aloha-Bot urmărește exclusiv piața Polymarket **Over 0.5 Goals — YES** pentru meciurile primite de la AlohaScan.
- Interfața este stratul de prezentare comun, nu un al șaselea modul funcțional.
- Telegram este canal auxiliar de notificare/monitorizare, nu modul funcțional de bază.
- Un singur serviciu/aplicație, cu module separate și contracte explicite.
- Execuția ordinelor rămâne dezactivată până la validarea completă și autorizarea separată a utilizatorului.
- Dezvoltarea și testele au loc numai în MEDIUL DE TEST. Nicio promovare în STOCKHOLM fără validare tehnică, validare vizuală pe iPhone și aprobare explicită.

## Module și contracte

### M1 — Integrare AlohaScan

**Intrare:** push-ul AlohaScan pentru lista „Următorul meci”, identificator fixture, competiție/sezon, echipe și ID-uri, kickoff UTC, Lambda furnizat de AlohaScan, stare live, scor, cronometru, cartonașe și evenimente gol.

**Ieșire:** snapshot normalizat și versionat al fiecărui meci; păstrează ordinea selecției; ignoră actualizările mai vechi; păstrează Lambda pre-meci imuabilă; expune prospețimea datelor și starea feed-ului.

**Reguli:** golul detectat inițial intră în confirmare VAR de 5 minute și suspendă cumpărarea; dacă este anulat și scorul revine la 0-0, meciul poate redeveni eligibil. Gol confirmat, cartonaș roșu sau FT elimină meciul din coada eligibilă. Cartonașele galbene se păstrează intern, fără afișare pe card. Cartonașele roșii se păstrează per echipă și se afișează ca marcaj roșu cu număr inclusiv la un singur cartonaș.

**Contract curent observat:** `AlohaMatchBatch` include fixture ID, competiție, echipe, kickoff, status, scor, minut, added_time, cartonașe și goluri. Schema Aloha-Bot modelează acum explicit `lambda_home`, `lambda_away`, `lambda_total` și `lambda_v2_total`; componentele home/away sunt păstrate imuabile la actualizările live și expuse în dashboard API. Testele de ingestie verifică păstrarea lor. Senderul AlohaScan existent transmite prin POST periodic, dar `fromPick()` trimite momentan doar `lambda_total`; endpoint-ul său suplimentar read-only `/api/pre-lambda?ids=...` furnizează perechile Lambda. Clientul suplimentar din Bot către acest endpoint este implementat în `backend/app/aloha_lambda.py`. Este activat numai când `ALOHASCAN_API_BASE_URL` este configurat cu un URL public HTTPS; poate transmite `ALOHASCAN_API_TOKEN` dacă endpointul îl cere. Completează numai componentele lipsă, păstrează valorile imuabile și eșecul enrichment-ului nu anulează ingestia principală. Testele de integrare verifică umplerea valorilor lipsă și protecția la suprascriere; testele de client verifică HTTPS obligatoriu, bearer token opțional, răspuns invalid și noop când URL-ul nu este configurat. Conectarea live rămâne neefectuată până la disponibilitatea/configurarea URL-ului public accesibil din Render. Nu se modifică senderul Frankfurt fără aprobare explicită.

**Criteriu de acceptare:** replay de payload-uri reale anonimizate, actualizări duplicate/întârziate, schimbări de scor, gol anulat/confirmat, cartonaș roșu, HT/FT și minut cu prelungiri; niciun meci neeligibil nu poate ajunge la modulul de cumpărare.

### M2 — Identificare piețe Polymarket

**Intrare:** doar meciuri active/eligibile furnizate de M1.

**Ieșire:** asociere unică fixture → eveniment/piață → token YES, cu nivel de încredere, motivul asocierii și stare de revizuire.

**Reguli:** acceptă numai totalul meciului Over 0.5, nu reprize, totaluri de echipă sau alte linii; asocierile ambigue nu sunt eligibile pentru tranzacționare; un eveniment nu poate fi alocat la două fixture-uri.

**Criteriu de acceptare:** set de teste pozitiv/negativ pentru denumiri, echipe inversate, kickoff, ligi, linii alternative, duplicate și evenimente ambigue. Descoperirea nu trebuie să introducă meciuri care nu există în coada AlohaScan.

### M3 — Preț și order book

**Intrare:** token YES validat de M2.

**Ieșire:** best bid/ask, spread, adâncime, timestamp, sursă, conexiune WebSocket, stare de prospețime și istoric de preț.

**Reguli:** WebSocket este fluxul principal; reconectarea cere resynchronizare completă a order book-ului. Datele expirate, lipsa snapshot-ului sau WebSocket deconectat ascund cota și blochează cumpărarea. Polling-ul REST este mecanism de reconciliere/fallback, nu justificare pentru a afișa o cotație veche drept actuală.

**Implementare curentă:** reconciliere REST la fiecare ciclu de 10 secunde când WS este conectat; un update WS mai nou nu este suprascris de un răspuns REST început anterior. Quote mai vechi de 25 secunde sau fără confirmare este invalidat/ascuns. Reconectarea WS folosește backoff exponențial cu plafon de 30 secunde.

**Criteriu de acceptare:** teste pentru disconnect/reconnect, snapshot întârziat, update concurent, carte goală, quote stale, schimbare token și diferențe REST/WS.

### M4 — Tranzacționare și poziții

**Intrare:** candidat validat de M1–M3 și reguli de risc aprobate.

**Ieșire:** intenție de ordin, ordin, fill-uri, poziție, cost, comisioane, capital blocat/disponibil și rezultat de închidere.

**Reguli de eligibilitate cumpărare:** scor 0-0, fără roșu, date live valide, în limita minutului configurat, Over 0.5 YES la sau sub pragul configurat, fără poziție activă pe meci. Dacă prețul depășește pragul, meciul rămâne în coadă dacă celelalte condiții sunt îndeplinite. Maximum o poziție activă globală; toate celelalte meciuri eligibile continuă să fie monitorizate. Numai un fill confirmat mută meciul în „Poziție activă”; eliminarea din eligibilitate nu creează poziție.

**Stare curentă:** motor PAPER persistent implementat în `backend/app/paper_engine.py`, cu cont virtual 50 USDC, BUY maxim 85¢, SELL minim 99¢, comision sport calculat la nivel de fill, poziție unică globală, ledger, ordine/fill-uri simulate și settlement. START/STOP controlează numai intrările PAPER; STOP nu închide automat poziția, iar managerul continuă să o monitorizeze până la ieșire sau settlement. După fill, fixture-ul este scos din „Următorul meci” și apare în „Poziție activă”; badge-ul roșu este afișat lângă echipa sancționată. `PAPER_TRADING_ENABLED=true` numai în Render test. Nicio comandă reală nu este transmisă.

**Criteriu de acceptare:** simulare deterministică fără bani reali, idempotency, ordine parțial executate, anulare, retry, reconciliere, comisioane, settlement, limită globală de poziție și teste de crash/restart. Activarea ordinelor reale este un proiect separat, cu aprobare explicită.

### M5 — Control, persistență și siguranță

**Intrare:** starea modulelor M1–M4, heartbeat-uri, erori, versiuni de date și acțiuni operator.

**Ieșire:** stare coerentă persistentă, audit log, health/readiness, alerte și blocări fail-safe.

**Reguli:** stale-data guard, retry cu backoff, reconnect/resync, protecție la duplicate, recuperare după restart și oprire sigură. Dacă oricare condiție critică nu este verificată, cumpărarea este blocată.

**Implementare curentă:** heartbeat AlohaScan înregistrat la fiecare batch acceptat; starea devine stale după 90 secunde. Intrările PAPER sunt blocate dacă timestamp-ul fixture-ului este mai vechi de 90 secunde. Backoff WS exponențial (1–30 secunde), tranzacții SQLite, chei de idempotency pentru ordine/fill/ledger și teste de recuperare a poziției/capitalului după redeschiderea DB.

**Limitare test:** Render Free folosește filesystem temporar (`/tmp`), deci persistența după redeploy/înlocuirea instanței nu este garantată; stocarea persistentă poate implica cost și necesită aprobare.

**Criteriu de acceptare:** teste de restart, indisponibilitate API, DB indisponibilă, feed întârziat, websocket căzut, mesaje duplicate și contradicții de stare.

## Interfața — strat comun de prezentare

Interfața consumă un view-model stabil, fără să schimbe contractele backend pentru a ascunde, afișa sau repoziționa câmpuri. Cardul de meci păstrează structura existentă; galbenele nu se afișează; roșul se afișează lângă echipa sancționată cu numărul de cartonașe. Repoziționarea prețului este o rafinare vizuală separată, fără efect asupra logicii de date.

Ecrane: „Următorul meci”, „Poziție activă”, „Istoric”, capital și conectivitate. Interfața nu trebuie să sugereze că START este funcțional cât timp motorul nu este validat și execuția este dezactivată.

## Ordinea implementării

1. Stabilirea contractelor și test fixtures pentru M1–M5.
2. Închiderea lacunelor M1 și integrarea feed-ului în test, fără modificări Frankfurt.
3. Izolarea și validarea asocierii M2 exclusiv pe fixture-urile primite.
4. Validarea M3, inclusiv reconectare și prospețime quote.
5. Motor M4 în simulare/paper-only, fără ordine reale.
6. Control M5, audit, watchdog și recovery.
7. Integrare completă și testare end-to-end.
8. Testare vizuală pe iPhone Safari și ajustări finale de interfață.
9. Revizie finală a întregului sistem; numai după aprobare explicită se discută promovarea în STOCKHOLM.

## Stare la 15 decembrie 2026

- MEDIUL DE TEST Render: serviciu creat; primul deploy a devenit LIVE.
- CI pentru commitul inițial al mediului de test: SUCCESS.
- URL: https://aloha-bot-test-n2hj.onrender.com
- Deploy Render LIVE: `dep-dcg8c7e0dq7c73abuqf0` (commit `45c13fff`).
- Testul extern al endpoint-urilor și validarea vizuală pe iPhone: încă necesare.
- AlohaScan: neconectat la mediul de test; nu există token de ingestie de producție în Render.
- Polymarket: numai citire; nicio execuție reală.
- M1: limită de 20, fereastră live/36h, Lambda enrichment opțional, eligibilitate persistentă, VAR 5 minute, cartonaș roșu, FT, minut cu prelungiri și stale-feed guards implementate/testate; endpointul public AlohaScan nu este încă configurat, deci integrarea live rămâne neconfirmată.
- M3: reconciliere quote și stale guard implementate/testate; validarea live cu order book real rămâne necesară.
- M4: motor PAPER persistent și testat în CI; validarea completă end-to-end cu date de meci și order book reale rămâne necesară.
- M5: persistență și control de bază există; watchdog/recovery/observabilitate end-to-end rămân de completat.
- PRODUCȚIE/STOCKHOLM: neatinsă.

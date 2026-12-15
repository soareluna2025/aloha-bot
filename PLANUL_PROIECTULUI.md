# PLANUL PROIECTULUI ALOHA-BOT

**Document de referință pentru dezvoltarea aplicației Aloha-Bot**  
**Repository:** `soareluna2025/aloha-bot`  
**Branch de lucru cunoscut:** `feat/realtime-over05-v1-v2`  
**Ultima versiune instalată confirmată în conversație:** `be0462cb76ddd48049ed8d01e623aa1435234082`  
**Server de producție:** STOCKHOLM (Suedia)  
**Scop:** o aplicație completă, integrată și controlabilă dintr-o singură interfață, care primește meciuri din AlohaScan, citește exclusiv piața Polymarket Over 0.5 Goals YES, raportează prin Telegram și execută strategia de cumpărare/vânzare aprobată.

> Acest document este planul funcțional și tehnic al proiectului. Nu reprezintă o certificare că toate funcțiile descrise sunt deja implementate sau funcționale în producție. Starea fiecărei funcții trebuie confirmată prin cod, teste și verificări în aplicația instalată.

---

## 1. Obiectivul final

Aloha-Bot trebuie să devină o aplicație operațională completă, formată din cinci piloni interconectați:

1. Interfața aplicației — frontend și backend conectate complet.
2. API-ul AlohaScan → Aloha-Bot — recepționarea și sincronizarea meciurilor și datelor sportive.
3. API-ul Polymarket — descoperirea exclusivă a pieței Over 0.5 Goals YES, prețuri și ulterior operațiuni de cont și ordine.
4. Telegram — notificări, alerte și rapoarte operaționale.
5. Motorul de tranzacționare — aplicarea exactă a regulilor aprobate de cumpărare, vânzare și gestionare a capitalului.

Toate cele cinci componente trebuie să funcționeze împreună. Aplicația nu este considerată finalizată dacă un pilon funcționează izolat, dar nu este conectat corect la celelalte.

## 2. Principii obligatorii ale proiectului

- Nu se fac presupuneri și nu se prezintă funcții neverificate ca fiind funcționale.
- O funcție este declarată terminată numai după verificarea codului, testelor și comportamentului în mediul instalat, unde este cazul.
- AlohaScan rămâne sursa datelor sportive și a valorii Lambda. Aloha-Bot nu recalculează, nu estimează și nu modifică Lambda.
- Identificarea meciurilor se face prin `fixture_id`.
- Piața accesibilă botului este exclusiv Polymarket **Over 0.5 Goals — YES**. Restricția este una de acces la date și de execuție, nu doar o regulă de afișare.
- Botul nu trebuie să descopere, să citească, să afișeze sau să tranzacționeze piețe 1X2, egal, alte linii de total goluri sau piețe de goluri individuale ale echipelor.
- Lipsa sau incertitudinea datelor critice trebuie să blocheze cumpărarea; nu se completează prin presupuneri.
- O singură poziție activă; nu se deschid poziții simultane.
- Ordinele reale rămân dezactivate până la finalizarea implementării, testării și autorizarea explicită a utilizatorului.
- Nu se modifică AlohaScan/Frankfurt fără autorizare separată.
- Nu se modifică interfața aprobată decât pentru cerințe explicite.
- Nu se introduc chei API sau tokenuri noi dacă nu sunt necesare și aprobate. Se păstrează mecanismul de autentificare existent.

---

# PILONUL 1 — INTERFAȚA APLICAȚIEI

## 3. Scop

Interfața web este punctul unic de control și monitorizare al Aloha-Bot. Trebuie conectată la backend și la toate componentele aplicației. Valorile afișate trebuie să provină din starea reală a backend-ului, nu din valori demonstrative sau calculate separat în frontend.

## 4. Structura dashboard-ului aprobată

Dashboard-ul administrativ trebuie să păstreze un model simplu și funcțional. Secțiunile aprobate sunt:

- Controale START și STOP.
- Capital disponibil.
- Capital blocat într-o poziție.
- Profit net.
- Poziția activă.
- Următorul meci selectat manual în AlohaScan.
- Istoricul operațiunilor.
- Starea conexiunilor: Polymarket, Aloha API, Telegram și SQLite.

Nu se adaugă grafice decorative, animații, statistici inutile sau secțiuni care nu au fost solicitate.

## 5. Cardul de meci — structură aprobată

- Un singur card unificat pentru fiecare meci.
- Antetul conține țara și competiția, fără steaguri.
- Prețul Polymarket este afișat în zona echipelor, în colțul absolut stânga-sus al zonei albastre, lipit de marginile de sus și stânga.
- Prețul este suprapus prin poziționare absolută și nu trebuie să deplaseze logo-ul echipei gazdă.
- Prețul este afișat cu maximum o zecimală, de exemplu `96,7¢`, `99,0¢`, `52,0¢`.
- Nu se afișează etichete suplimentare „Over 0.5” sau „Polymarket”.
- Simbolul Lambda și valoarea primită de la AlohaScan sunt afișate ca `λ 2.94`; dacă valoarea lipsește, se afișează `λ —`.
- Logo-urile echipelor au dimensiuni uniforme.
- Logo-ul gazdelor apare deasupra numelui echipei, în stânga; echipa oaspete apare în dreapta.
- Scorul este în centru, cu cronometru/decontor de timp deasupra.
- Cartonașele roșii sunt afișate lângă logo-ul echipei sancționate, orientate spre centru.
- Nu se afișează pictograme sau numărători pentru cartonașe galbene.
- Cronometrul trebuie să distingă între meci programat, LIVE și pauză. Dacă ora de start lipsește, timpul rămas este indisponibil.
- Actualizarea automată a dashboard-ului și actualizarea de o secundă a cronometrelor trebuie păstrate.

## 6. Funcționalitatea interfeței

Toate controalele trebuie să execute acțiunea declarată. În special:

- START trebuie să pornească motorul numai când condițiile de siguranță sunt îndeplinite.
- STOP trebuie să blocheze intrările noi și să păstreze gestionarea poziției deschise.
- Capitalul, poziția și profitul trebuie sincronizate cu registrul intern și reconciliate cu starea Polymarket.
- Istoricul trebuie să reflecte operațiunile efectiv executate, nu doar intențiile sau ordinele trimise.
- Stările conexiunilor trebuie să indice starea reală a serviciilor.
- Interfața trebuie să se actualizeze fără refresh manual și fără pierderea stării la reconectare.

## 7. Starea cunoscută a pilonului 1

În istoricul proiectului există o interfață web instalată pe Stockholm, cu carduri de meci, Lambda, preț Polymarket, actualizări dashboard și structura administrativă. Ultima instalare confirmată în conversație a fost commitul `be0462cb76ddd48049ed8d01e623aa1435234082`, cu serviciul `aloha-bot-api.service` activ după restart.

Nu este demonstrat încă faptul că toate comenzile administrative, capitalul, pozițiile, istoricul și stările Telegram sunt conectate la un motor real. START/STOP au fost dezactivate în backend, iar execuția reală este oprită.

---

# PILONUL 2 — API ALOHASCAN → ALOHA-BOT

## 8. Rolul integrării

AlohaScan este sursa meciurilor selectate manual și a datelor sportive. Aloha-Bot primește informațiile prin API, le validează, le stochează și le transmite către interfață și motor.

Aloha-Bot nu trebuie să calculeze Lambda sau să înlocuiască datele AlohaScan cu estimări proprii.

## 9. Date și reguli de integrare

- Endpoint existent: `POST /api/v1/integration/aloha/matches`.
- Identificarea unică a meciului: `fixture_id`.
- Autentificare prin mecanismul Bearer token existent.
- Se transmit date complete despre meci, nu doar numele echipelor.
- Se preiau competiția, echipele, data/ora, starea, scorul și câmpurile sportive disponibile.
- Se preia exact `lambda_total` furnizat de AlohaScan.
- `lambda_total` este distinct de `pick.probability` și `p_cal`.
- Se păstrează exclusiv `lambda_total` ca informație statică pre-match. După prima valoare validă, actualizările live nu o pot modifica; un `null` ulterior nu o șterge.
- `lambda_total` se afișează numai informativ pe cardul meciului și nu influențează eligibilitatea, cumpărarea, vânzarea sau deciziile botului.
- `lambda_v2_total`, `lambda_home` și `lambda_away` sunt ignorate: nu se persistă și nu se expun.
- Dacă prima actualizare are Lambda `null`, o valoare validă primită ulterior trebuie acceptată.
- Datele lipsă rămân indisponibile; nu se inventează valori.
- Retrimiterile aceluiași meci nu trebuie să creeze duplicate.
- Actualizările trebuie să modifice meciul identificat, nu să creeze altă înregistrare.
- Meciurile sunt furnizate de selecția manuală/favoritele AlohaScan și sunt procesate de bot conform regulilor strategiei.
- Meciurile terminate trebuie eliminate din lista activă conform regulilor stabilite, fără pierderea istoricului operațiunilor.
- O eliminare din selecția activă nu trebuie să șteargă istoricul tranzacțiilor sau să închidă automat o poziție.

## 10. Fluxul care trebuie demonstrat

`AlohaScan → endpoint autentificat → validare payload → SQLite → serviciile interne → dashboard`

Pentru fiecare actualizare trebuie să existe trasabilitate prin `fixture_id`, timestamp și rezultat. Trebuie testate duplicatele, actualizările parțiale, câmpurile lipsă, retransmiterile, întreruperile și recuperarea.

## 11. Starea cunoscută a pilonului 2

Endpointul, autentificarea, identificarea prin `fixture_id`, salvarea în SQLite și păstrarea Lambda au fost implementate în istoricul proiectului. Senderul AlohaScan a fost inspectat anterior și trimite periodic date, cu retry la erori HTTP.

Integrarea completă cap-coadă și încărcarea cu 200 de meciuri nu sunt încă demonstrate în această specificație. Nu se modifică AlohaScan/Frankfurt fără autorizare separată.

---

# PILONUL 3 — API POLYMARKET

## 12. Rolul integrării

Polymarket furnizează piețele permise, prețurile și order book-ul. În etapa ulterioară va furniza și operațiunile de cont și execuție.

Restricția de piață este absolută: **Over 0.5 Goals — YES, match total**.

## 13. Accesul la piețe

- Descoperirea evenimentelor prin Gamma.
- Citirea order book-ului prin CLOB.
- Suport pentru piețe V1 și V2.
- Pentru V1 se folosește tokenul YES identificat după eticheta outcome-ului.
- Pentru V2 se folosește position ID-ul YES identificat după eticheta outcome-ului.
- Nu se salvează și nu se solicită asset/token ID pentru NO.
- Nu se solicită order book pentru NO.
- Se acceptă numai piața Over 0.5 Goals YES pentru totalul meciului.
- Se resping 1X2, egal, alte linii Over/Under și piețele individuale ale echipelor.
- Nu se folosesc prețuri de fallback din Gamma sau din alte surse pentru decizia de cumpărare.
- Dacă piața sau cotația nu este disponibilă, prețul este `—`, iar cumpărarea este blocată.

## 14. Preț și order book

- Prețul afișat provine din Best Ask YES.
- Se păstrează precizia reală a prețului în backend.
- Interfața îl formatează la maximum o zecimală.
- Prețul nu trebuie confundat cu prețul mediu efectiv al unei cumpărări.
- Pentru cumpărare și vânzare se verifică nivelurile order book-ului și volumul disponibil.
- Cotațiile vechi nu trebuie prezentate ca fiind valide după pierderea conexiunii.
- La întreruperea WebSocket, cotația se invalidează și interfața afișează `—`.
- La reconectare se reîncarcă order book-ul prin REST înainte ca prețul să fie considerat din nou sincronizat.
- Liniștea pieței nu înseamnă automat că prețul este expirat. Validitatea se bazează pe sănătatea conexiunii și pe confirmarea sincronizării, nu pe lipsa modificărilor de preț timp de 30 de secunde.
- Trebuie păstrat timpul ultimei confirmări valide a cotației și afișat în interfață conform designului aprobat.

## 15. WebSocket

Evenimentele ce trebuie gestionate corect:

- `book`
- `price_change`
- `best_bid_ask`
- `tick_size_change`

Cerințe:

- Un singur flux autoritar de actualizare a prețurilor în memorie.
- Fără două surse concurente care suprascriu aceeași cotație.
- Actualizările trebuie propagate imediat către dashboard.
- PING/PONG periodic și detectarea deconectărilor.
- La reconectare, resincronizare completă prin `/book`.
- Trebuie verificate separat comportamentul V1 și V2 și schema reală a evenimentelor.
- `best_bid_ask` și `price_change` trebuie să păstreze coerența order book-ului local. Dacă un eveniment nu oferă suficiente date pentru actualizarea sigură a nivelurilor, trebuie folosită o resincronizare, nu o estimare.
- Schimbarea setului de asset IDs urmărite trebuie să actualizeze abonamentul fără a păstra cotații pentru asset-uri vechi.
- Evenimentele duplicate sau întârziate nu trebuie să readucă o stare mai veche peste una nouă.

## 16. Descoperirea și ciclul meciurilor

- O singură operațiune de descoperire per ciclu, conform planului de optimizare.
- O piață deja identificată trebuie păstrată și nu trebuie redescoperită inutil la fiecare ciclu.
- Meciurile terminate, anulate sau abandonate trebuie eliminate din lista activă conform stărilor recunoscute.
- Eliminarea din lista activă nu șterge istoricul.
- Trebuie verificat comportamentul la modificarea selecției din AlohaScan.
- Trebuie verificată scalarea la 200 de meciuri.

## 17. Extinderea Polymarket pentru tranzacționare

Partea read-only nu este suficientă pentru motorul final. Va trebui implementată și validată separat:

- identificarea contului și citirea soldului disponibil;
- citirea pozițiilor și ordinelor deschise;
- plasarea ordinelor;
- anularea ordinelor;
- verificarea statusului ordinelor;
- confirmarea executărilor și a executărilor parțiale;
- reconcilierea cu tranzacțiile și pozițiile raportate de Polymarket;
- gestionarea erorilor, timeout-urilor și răspunsurilor ambigue;
- protecție împotriva ordinelor duplicate după retry sau restart.

Operațiunile de cont și execuție trebuie să respecte exclusiv piața permisă. Nicio funcție de trading nu poate ocoli filtrul Over 0.5 Goals YES.

## 18. Starea cunoscută a pilonului 3

În istoricul proiectului au fost implementate Gamma, CLOB, identificarea piețelor V1/V2, filtrarea strictă Over 0.5 YES, Best Ask, WebSocket și mecanisme de invalidare/reconectare. Într-un test de producție au fost observate trei piețe V2 cu cotații marcate valide prin WebSocket.

Există însă o observație ulterioară a utilizatorului: corecțiile sale pentru suportul WebSocket V2 și procesarea `price_change` nu erau încă urcate în branch. Prin urmare, aceste două puncte trebuie verificate în codul efectiv și nu trebuie declarate finalizate doar pe baza testelor sau discuțiilor anterioare.

Integrarea soldului, ordinelor, pozițiilor și execuțiilor reale nu este încă implementată complet. `order_execution_enabled=false` trebuie păstrat până la autorizare explicită.

---

# PILONUL 4 — TELEGRAM ȘI RAPOARTE

## 19. Scop

Telegram este canalul de notificare și raportare operațională al aplicației. Trebuie să informeze utilizatorul despre starea botului, evenimentele importante și rezultatul operațiunilor.

Telegram nu înlocuiește dashboard-ul. Cele două trebuie să prezinte date coerente provenite din aceeași stare backend.

## 20. Funcții necesare

### Conectare și stare
- Configurarea conexiunii Telegram prin credențiale păstrate în siguranță.
- Verificarea conexiunii și afișarea stării în dashboard.
- Detectarea și raportarea erorilor de livrare.
- Retry controlat pentru notificările care nu au fost livrate.

### Notificări operaționale
- Bot pornit.
- Bot oprit.
- STOP automat după pierdere.
- Conexiune AlohaScan pierdută/restabilită.
- Conexiune Polymarket pierdută/restabilită.
- Probleme de sincronizare a prețului.
- Probleme de bază de date.
- Erori de ordin sau de reconciliere.

### Rapoarte de tranzacționare
- Poziție cumpărată: meci, piață, cantitate, preț mediu, cost și taxe.
- Ordin de cumpărare neexecutat sau executat parțial.
- Ordin de vânzare plasat.
- Vânzare executată: cantitate, preț mediu, încasare, taxe și rezultat net.
- Poziție închisă.
- Capital disponibil și capital blocat.
- Profit/pierdere realizată.
- Motivul pentru care o cumpărare a fost refuzată.
- Motivul pentru care motorul a intrat în STOP.

## 21. Cerințe de fiabilitate

- Notificările trebuie generate din evenimente persistate sau dintr-un mecanism sigur de outbox, pentru a nu se pierde la restart.
- Retry-ul nu trebuie să trimită notificări duplicate fără control.
- O notificare nu trebuie să declare ordinul executat înainte de confirmarea reală.
- Erorile Telegram nu trebuie să blocheze motorul de tranzacționare.
- Se păstrează loguri și identificatori de eveniment pentru audit.

## 22. Starea cunoscută a pilonului 4

**Telegram Bot API — implementat în cod, dar neconfigurat și neverificat live.**

- Backend-ul are un worker Telegram opțional, cu verificare `getMe` și `getChat`.
- Notificările sunt persistate înainte de trimitere într-un SQLite outbox cu `event_id` unic.
- Outbox-ul recuperează înregistrările rămase în `sending` după restart, aplică retry cu backoff, respectă `retry_after` la HTTP 429 și marchează erorile permanente 400/401/403 ca `failed`.
- Sunt conectate notificări pentru adăugarea/eliminarea meciurilor, schimbările conexiunii Aloha API, schimbările conexiunii Polymarket, schimbările stării asocierii și rezolvarea pieței.
- Endpointul `GET /api/v1/telegram/status` expune configurarea, conectivitatea și numărul notificărilor din outbox.
- Configurația necesită `TELEGRAM_BOT_TOKEN` și `TELEGRAM_CHAT_ID`, păstrate numai în environment-ul serverului. Aceste credențiale nu au fost furnizate/configurate în această etapă; prin urmare, Telegram rămâne `unknown` și nu a fost verificată livrarea reală.
- Livrarea este at-least-once: ID-urile unice previn dublarea la enqueue; o întrerupere ambiguă după acceptarea mesajului de către Telegram, dar înainte de confirmarea locală, poate produce o retrimitere. Referința evenimentului este inclusă în mesaj pentru identificarea unei eventuale duplicate.
- Rapoartele de cumpărare/vânzare și notificările de ordin rămân neimplementate până la validarea motorului de tranzacționare.


---

# PILONUL 5 — MOTORUL DE CUMPĂRARE ȘI VÂNZARE

## 23. Scop

Motorul este componenta care aplică automat strategia aprobată. El trebuie să folosească datele AlohaScan, cotațiile și volumele Polymarket, soldul contului și regulile de risc.

Motorul nu trebuie să execute ordine doar pentru că un preț apare în interfață. Înainte de orice ordin trebuie să valideze toate condițiile relevante și să înregistreze decizia.

## 24. Reguli de piață

- Exclusiv Over 0.5 Goals — YES.
- Exclusiv totalul meciului, nu goluri ale unei singure echipe.
- Nicio altă piață nu poate fi accesată sau tranzacționată.
- O singură poziție activă.
- Procesare secvențială.
- Nu se deschid poziții simultane.

## 25. Reguli de cumpărare stabilite

- Preț maxim de intrare: **85¢**.
- 85¢ este plafon maxim, nu prag minim.
- Cumpărarea este permisă la preț efectiv de 85¢ sau mai mic.
- Prețul mediu efectiv de cumpărare trebuie verificat în raport cu plafonul.
- Taxa se calculează separat de prețul acțiunii.
- Înainte de cumpărare se verifică volumul disponibil în order book.
- Dacă volumul este insuficient pentru suma/ cantitatea stabilită, propunerea actuală este regula **totul sau nimic**, fără cumpărare parțială. Necesită confirmarea finală a utilizatorului.
- Dacă prețul depășește 85¢, nu se cumpără.
- Prețul și scorul trebuie să fie confirmate și suficient de recente.
- Dacă prețul sau scorul nu poate fi confirmat, nu se cumpără.
- Nu se cumpără niciodată după primul gol.
- Se iau în calcul atât meciurile pre-meci, cât și cele live, dar numai înainte de primul gol. Această regulă necesită confirmarea finală a utilizatorului și validarea sincronizării scorului.
- Propunerea de selecție este primul meci eligibil care ajunge la maximum 85¢, nu neapărat meciul cel mai vechi. Necesită confirmarea finală a utilizatorului.
- Meciurile provin exclusiv din selecția manuală transmisă de AlohaScan.

## 26. Confirmarea cumpărării

- Motorul verifică soldul disponibil.
- Motorul verifică volumul și prețurile din order book.
- Motorul calculează cantitatea și costul estimat, inclusiv taxele.
- Motorul trimite ordinul numai dacă toate limitele sunt respectate.
- După trimitere, motorul verifică starea ordinului.
- Poziția este considerată cumpărată numai în baza executării confirmate.
- Trebuie gestionate executările parțiale, anulările, timeout-urile și răspunsurile ambigue.
- Nu se trimite un ordin duplicat doar pentru că răspunsul inițial a întârziat.
- După cumpărare se înregistrează cantitatea, prețul mediu, costul, taxele, ID-urile ordinelor și timpul executării.

## 27. Regula de vânzare propusă

- Propunere: ordin limită de vânzare la **99¢**.
- Ordinul ar urma să fie plasat imediat după confirmarea cumpărării.
- Ordinul trebuie să fie un ordin în așteptare, nu o vânzare la piață.
- Motorul urmărește executarea și executările parțiale.
- Profitul se calculează numai după confirmarea executării și scăderea tuturor taxelor aplicabile.
- Pragul de 99¢ și comportamentul exact al ordinului trebuie confirmate de utilizator înainte de implementarea finală.

## 28. Poziția rămasă la 0–0

Nu este încă stabilită regula finală dacă meciul rămâne 0–0 și ordinul de vânzare la 99¢ nu se execută.

Opțiunile aflate în discuție:
- menținerea poziției până la finalul meciului;
- ieșire automată la un minut prestabilit;
- o condiție de ieșire în funcție de prețul pieței și timpul rămas.

Nu se implementează o regulă de ieșire fără alegerea explicită a utilizatorului.

## 29. Gestionarea capitalului

- Propunere: sumă fixă pentru fiecare meci, nu întregul capital disponibil.
- Suma exactă per poziție nu este încă stabilită.
- Capitalul utilizat rămâne blocat până la închiderea poziției.
- Următoarea cumpărare poate începe numai după închiderea poziției precedente.
- Capitalul disponibil, capitalul blocat și profitul net trebuie să reflecte operațiunile confirmate.
- Reinvestirea capitalului trebuie definită explicit; nu se presupune automat reinvestire integrală.
- Motorul nu trebuie să folosească bani care nu sunt disponibili sau deja blocați într-o altă poziție.

## 30. Protecția după pierdere și STOP

- Propunere: STOP automat după prima poziție pierzătoare.
- După activarea STOP, nu se mai deschid poziții noi.
- Poziția deja deschisă continuă să fie gestionată.
- STOP nu vinde automat poziția activă.
- Reactivarea după o pierdere necesită intervenție și autorizare explicită.
- Trebuie definit exact ce constituie o pierdere: rezoluție fără gol, vânzare în pierdere, pierdere parțială sau alt rezultat.
- Trebuie definită tratarea anulărilor, refund-urilor și piețelor invalidate.

## 31. Estimarea cumpărării și lichiditatea

Există funcția `estimate_paper_buy`, destinată estimării cumpărării prin parcurgerea nivelurilor ASK. Aceasta nu este echivalentă cu un motor complet de tranzacționare.

Trebuie validate:
- prețul mediu estimat;
- cantitatea disponibilă la fiecare nivel;
- costul și taxele;
- respectarea plafonului de 85¢;
- regula totul sau nimic;
- diferența dintre estimare și executarea reală;
- modificarea order book-ului între verificare și plasarea ordinului.

## 32. Starea cunoscută a pilonului 5

Motorul complet de cumpărare/vânzare nu este implementat. Funcția de estimare paper există. Execuția reală este dezactivată prin `order_execution_enabled=false`. START/STOP nu controlează încă un motor real și au fost dezactivate în backend.

---

# 33. TELEMETRIE, BAZĂ DE DATE ȘI CONSISTENȚĂ

SQLite este registrul persistent al aplicației, dar starea locală trebuie reconciliată cu Polymarket pentru solduri, ordine și poziții.

Trebuie păstrate, cu identificatori unici și timestamp-uri:
- meciurile și actualizările lor;
- asocierile meci–eveniment–piață;
- starea cotațiilor și timpul ultimei confirmări;
- ordinele trimise;
- executările;
- pozițiile;
- taxele;
- modificările de capital;
- rezultatele închiderii pozițiilor;
- evenimentele motorului;
- notificările Telegram;
- erorile și reconectările.

Cerințe:
- operațiunile critice trebuie să fie idempotente;
- un restart nu trebuie să dubleze ordine sau tranzacții;
- după restart se recuperează și se reconciliază starea;
- nu se marchează o poziție închisă înainte de confirmarea rezultatului;
- logurile nu trebuie să expună tokenuri sau secrete.

---

# 34. REGULI ECONOMICE ȘI CALCULUL TAXELOR

A fost discutat exemplul de cumpărare la 85¢ folosind formula de taxă sportivă:

`fee = 0.05 × p × (1 − p)`

Pentru `p = 0.85`:
- preț acțiune: 85¢;
- taxă calculată: 0,6375¢;
- cost total estimat: 85,6375¢.

La vânzare la 99¢, trebuie calculată și taxa aplicabilă vânzării, dacă se aplică pentru tipul de ordin și piața respectivă. Calculul profitului net nu trebuie să presupună că încasarea brută este încasarea netă.

Formula, regulile de taxare și tratamentul ordinelor maker/taker trebuie verificate în documentația și răspunsurile API actuale înainte de implementare. Calculele discutate sunt estimări de lucru, nu o validare a taxelor curente pentru fiecare ordin.

Riscul discutat:
- o poziție pierzătoare poate șterge aproximativ șase câștiguri mici;
- rata de reușită necesară pentru break-even trebuie calculată folosind profitul net după toate taxele și pierderea efectivă;
- reinvestirea integrală crește puternic riscul de ruină;
- strategia propusă este o sumă fixă per meci, dar suma nu a fost încă decisă.

Orice proiecție de compunere sau rată de reușită trebuie prezentată ca scenariu matematic, nu ca promisiune de randament.

---

# 35. SECURITATE ȘI CONTROLUL RISCULUI

- Tokenurile și secretele rămân în fișierul de environment, nu în cod, loguri sau interfață.
- Nu se creează chei API noi fără necesitate și aprobare.
- Se păstrează autentificarea existentă pentru API-ul AlohaScan.
- Execuția ordinelor trebuie să fie dezactivată implicit.
- Nicio eroare de date, preț, scor, conexiune, volum sau reconciliere nu trebuie să declanșeze o cumpărare.
- Nicio piață în afara Over 0.5 Goals YES nu trebuie să poată ajunge la motor.
- Motorul trebuie să prevină ordinele duplicate și să gestioneze timeout-urile în siguranță.
- STOP blochează intrările noi, dar nu abandonează gestionarea poziției active.
- Restartul serviciului nu trebuie să creeze ordine noi din nou fără reconcilierea stării.
- Modificările de producție se fac pe STOCKHOLM (Suedia) pentru Aloha-Bot.
- AlohaScan/FRANKFURT (Germania) nu se modifică fără autorizare separată.

---

# 36. PLANUL DE IMPLEMENTARE

## Etapa 0 — Audit tehnic fără modificări

Verificare în repository și pe server:
- branch și commit instalat;
- codul efectiv al fiecărui pilon;
- fișierele și serviciile active;
- configurația și endpoint-urile;
- schema SQLite și starea datelor;
- teste existente și rezultatele lor;
- diferențe între codul din branch și codul instalat;
- corecții discutate, dar încă neurcate.

Rezultatul auditului trebuie să fie o matrice cu: implementat în cod, conectat, instalat, testat și confirmat în producție.

Auditul nu modifică fișiere, servicii sau baze de date.

## Etapa 1 — Specificația funcțională finală

Se închid toate deciziile încă deschise:
- suma fixă per meci;
- confirmarea vânzării la 99¢;
- conduita când meciul rămâne 0–0;
- selecția primului meci eligibil versus ordinea cronologică;
- confirmarea cumpărărilor pre-meci și live;
- regula totul sau nimic;
- definiția exactă a pierderii și STOP automat;
- reinvestirea capitalului;
- rapoartele Telegram;
- comportamentul ordinelor parțiale și al erorilor.

## Etapa 2 — Contracte și arhitectură integrată

Se definesc fluxurile și responsabilitățile:
- AlohaScan → API bot → SQLite → dashboard/motor;
- Polymarket → discovery/order book/WebSocket → dashboard/motor;
- motor → SQLite → dashboard și Telegram;
- START/STOP → controlul motorului;
- reconciliere la restart și după întreruperi.

## Etapa 3 — Finalizarea pilonilor de infrastructură

- verificarea și finalizarea interfeței;
- validarea completă AlohaScan API;
- finalizarea WebSocket V1/V2 și a prețurilor;
- implementarea Telegram;
- pregătirea funcțiilor de cont și ordine Polymarket.

Fiecare pilon se testează înainte de a fi declarat finalizat.

## Etapa 4 — Motor paper trading

- implementarea logicii de selecție și intrare;
- verificarea scorului și prețului;
- estimarea volumului;
- simularea cumpărării;
- plasarea simulată a vânzării;
- gestionarea poziției și capitalului;
- STOP și recuperare după restart;
- notificări Telegram;
- verificarea dashboard-ului.

Nicio tranzacție reală în această etapă.

## Etapa 5 — Testare integrată și de încărcare

Testele trebuie să includă:
- flux complet AlohaScan → dashboard;
- actualizări live și Lambda;
- piețe V1 și V2;
- toate evenimentele WebSocket;
- deconectare, PING/PONG și resincronizare;
- 200 de meciuri simultan;
- ordine simulate și volume insuficiente;
- executări parțiale și timeout;
- restart în timpul unei poziții;
- Telegram indisponibil;
- SQLite și reconcilierea stării;
- comparație între cotația botului și Polymarket.

## Etapa 6 — Validare de acceptanță

Un pilon este acceptat numai când:
- funcțiile cerute sunt implementate;
- testele unitare relevante trec;
- testele de integrare trec;
- comportamentul în producție este demonstrat, dacă este cazul;
- logurile confirmă fluxul;
- nu există defecte critice deschise;
- utilizatorul confirmă că interfața și comportamentul corespund cerințelor.

## Etapa 7 — Activare controlată

Ordinele reale se activează numai după:
- toate cele cinci piloni validați;
- simulare completă;
- verificarea taxelor și a lichidității;
- reconcilierea soldului și pozițiilor;
- autorizarea explicită a utilizatorului.

---

# 37. CRITERII FINALE DE ACCEPTANȚĂ — APLICAȚIA 100%

Aplicația poate fi considerată operațională numai când toate condițiile de mai jos sunt demonstrate:

1. Interfața afișează date reale și controlează efectiv backend-ul.
2. AlohaScan transmite meciurile și actualizările fără pierderi sau duplicate.
3. Lambda este exact valoarea furnizată de AlohaScan.
4. Botul accesează exclusiv Over 0.5 Goals YES.
5. Prețurile și order book-ul sunt sincronizate corect pentru V1 și V2.
6. Cotațiile se invalidează la pierderea conexiunii și se resincronizează la reconectare.
7. Telegram trimite rapoarte exacte și alerte fără duplicate necontrolate.
8. Motorul respectă toate regulile aprobate de cumpărare și vânzare.
9. Capitalul, pozițiile, ordinele și profitul sunt reconciliate cu Polymarket.
10. START/STOP funcționează conform specificației.
11. Restartul și erorile nu produc ordine duplicate sau pierderea stării.
12. Testul integrat cu 200 de meciuri trece.
13. Nu există defecte critice sau de securitate cunoscute și nerezolvate.
14. Utilizatorul confirmă acceptarea funcționalității.

Nu se promite absența absolută a oricărui bug. Obiectivul este o aplicație verificată sistematic, cu erorile critice prevenite, detectate, logate și recuperate controlat.

---

# 38. DECIZII ÎNCĂ DESCHISE — NU SUNT REGULI FINALE

Următoarele sunt propuneri sau întrebări care necesită confirmarea utilizatorului:

| Decizie | Propunere discutată | Stare |
|---|---|---|
| Preț maxim cumpărare | 85¢ | Stabilit |
| Piață | Over 0.5 Goals YES exclusiv | Stabilit |
| Poziții simultane | 1 | Stabilit |
| Procesare | Secvențială | Stabilit |
| Pre-meci și live | Ambele, numai înainte de primul gol | Necesită confirmare finală |
| Selectarea meciului | Primul care ajunge la maximum 85¢ | Necesită confirmare |
| Volum insuficient | Totul sau nimic | Necesită confirmare |
| Preț vânzare | 99¢, ordin limită imediat după cumpărare | Necesită confirmare |
| Poziție la 0–0 | Până la final / minut fix / condiție de preț și timp | Nedecis |
| Sumă fixă per meci | Nu se investește tot capitalul | Suma nedecisă |
| STOP după pierdere | STOP automat după prima pierdere | Necesită confirmare |
| Definiția pierderii | Rezoluție fără gol / ieșire în pierdere / alt caz | Nedecis |
| Reinvestire | Capitalul se reutilizează după închiderea poziției | Regulă exactă nedecisă |
| Taxe la cumpărare și vânzare | Formula sportivă discutată | De verificat pentru API și tipul ordinului |

Nicio propunere din tabel nu trebuie implementată ca regulă finală înainte de confirmarea utilizatorului.

---

# 39. REGULA DE LUCRU PENTRU DEZVOLTARE

- Se lucrează etapizat și se păstrează un istoric clar al modificărilor.
- Nu se sar etape și nu se declară finalizată o funcție neverificată.
- Înainte de modificări pe server se verifică starea Git și se oprește deploy-ul dacă există modificări locale neprevăzute.
- Nu se resetează sau suprascriu modificări locale.
- Pentru Aloha-Bot, comenzile de server se execută pe STOCKHOLM (Suedia).
- Pentru fiecare comandă de server se indică explicit locația.
- Comenzile pentru Termius se furnizează pe o singură linie.
- Nu se fac modificări pe Frankfurt/AlohaScan fără autorizare explicită.
- La fiecare etapă se raportează: ce s-a schimbat, commitul, testele executate, rezultatele și ce rămâne.
- Documentul se actualizează când utilizatorul aprobă o regulă sau când starea tehnică este demonstrată prin dovezi.

**Principiu final:** Aloha-Bot trebuie să fie o singură aplicație complet integrată. Interfața, AlohaScan, Polymarket, Telegram și motorul de tranzacționare nu sunt proiecte independente; sunt cei cinci piloni ai aceluiași sistem.


---

# 40. REGISTRUL AUDITULUI COMPLET — 14 DECEMBRIE 2026

Această secțiune păstrează rezultatele auditului static și live, pentru ca problemele identificate să nu fie uitate sau confundate cu funcții deja reparate. Este un registru de lucru: fiecare problemă rămâne DESCHISĂ până când există modificare în cod, teste relevante și verificare pe STOCKHOLM, după caz.

## 40.1 Identificarea auditului și rezultatul general

- Repository: `soareluna2025/aloha-bot`
- Branch auditat: `feat/realtime-over05-v1-v2`
- Script: `scripts/full_audit.py`
- Audit live executat pe: STOCKHOLM (Suedia)
- API verificat: `http://100.119.133.60:8081`
- Baza SQLite verificată: `/var/lib/aloha-bot/aloha-bot.sqlite3`
- Raport JSON: `/tmp/aloha-bot-audit/audit_report.json`
- Raport Markdown: `/tmp/aloha-bot-audit/audit_report.md`
- Rezultat: 25 verificări, 12 constatări.
- Severitate: 3 CRITICAL, 4 HIGH, 4 MEDIUM, 0 LOW, 1 INFO.

Auditul a rulat și a generat rapoartele. Faptul că scriptul a terminat execuția nu înseamnă că aplicația a trecut auditul: constatările CRITICAL/HIGH au produs rezultat FAIL intenționat.

## 40.2 Probleme deschise — registru obligatoriu de remediere

### A-01 — CRITICAL — Resincronizarea WebSocket nu reîncarcă order book-ul

**Dovadă din audit:** verificarea `WebSocket reconnect resync` a eșuat; rutina internă `sync()` are zero apeluri.

**Risc:** după pierderea și restabilirea conexiunii, cotația poate rămâne invalidată sau nesincronizată deoarece order book-ul nu este reîncărcat efectiv.

**Remediere necesară:**
- apelarea efectivă a rutinei de sincronizare pentru toate asset-urile YES urmărite;
- reîncărcarea order book-ului prin CLOB `/book` după reconectare;
- validarea cotației numai după sincronizarea reușită;
- păstrarea izolării stricte Over 0.5 Goals YES.

**Test de acceptanță:** simulare disconnect → invalidare cotație → reconnect → cerere REST `/book` → cotație YES validă și actualizată. Test separat pentru V1 și V2.

**Stare:** REMEDIAT ÎN COD — testele de reconnect sunt incluse; validarea live pe STOCKHOLM rămâne necesară.

### A-02 — CRITICAL — Lipsește polling-ul REST repetat al order book-ului

**Constatare din inspecția codului:** `refresh_match()` citește order book-ul numai când `initial_book_loaded` este fals. După încărcarea inițială, ciclurile ulterioare nu garantează o nouă citire CLOB pentru piața deja asociată.

**Risc:** prețul poate deveni depășit fără ca botul să observe schimbarea, chiar dacă procesul și WebSocket-ul par active.

**Remediere necesară:**
- polling REST periodic la intervalul aprobat de 10 secunde pentru piețele urmărite;
- o singură sursă autoritară pentru actualizarea stării cotației în memorie;
- coordonare cu WebSocket, fără ca un răspuns REST întârziat să suprascrie o stare mai nouă;
- la eroare, invalidarea prețului și afișarea `—`, fără fallback și fără reutilizarea unei cotații vechi.

**Test de acceptanță:** order book se modifică fără eveniment WebSocket; polling-ul detectează noul Best Ask. Test și pentru timeout/eroare REST.

**Stare:** REMEDIAT ÎN COD — polling CLOB la fiecare ciclu de 10 secunde și test dedicat; validarea live rămâne necesară.

### A-03 — CRITICAL — Sanitizarea poate expune prețul exact vechi

**Constatare din inspecția codului:** `get_match_state()` elimină prețul rotunjit și book-ul pentru stările care nu sunt `matched`, dar nu elimină și câmpul `over_05_yes_best_ask_cents_exact`.

**Risc:** un consumator API poate primi o cotație exactă veche chiar dacă piața nu mai este validă sau nu mai este găsită.

**Remediere necesară:**
- eliminarea tuturor câmpurilor de preț și order book când piața nu este validă/matched;
- verificarea tuturor răspunsurilor publice și a stării persistate;
- invalidarea completă a cotației la refresh eșuat sau market not found.

**Test de acceptanță:** după trecerea matched → not_found/error, niciun endpoint și niciun payload dashboard nu expune preț rotunjit, exact sau book vechi.

**Stare:** REMEDIAT ÎN COD — prețul exact, book-ul și estimarea sunt ascunse când piața/cotația nu este validă; test dedicat inclus.

### A-04 — HIGH — Discovery retry interval este declarat, dar neaplicat

**Dovadă din audit:** verificarea `Discovery retry constant` a eșuat. `DISCOVERY_RETRY_SECONDS` este definită, dar nu există gating efectiv.

**Risc:** evenimentele fără piață sau cu erori pot declanșa cereri Gamma repetate la fiecare ciclu de 10 secunde, crescând traficul și riscul de rate limiting.

**Remediere necesară:**
- aplicarea intervalului de retry pentru stările not_found/error;
- păstrarea piețelor deja asociate, fără discovery inutil la fiecare ciclu;
- resetarea retry-ului când se schimbă fixture-ul sau când apare un motiv justificat de reîncercare;
- eliminarea meciurilor terminate conform regulilor proiectului, păstrând istoricul.

**Test de acceptanță:** un meci fără piață nu este redescoperit înainte de expirarea intervalului; după interval, retry-ul se execută. Piața deja matched nu este redescoperită inutil.

**Stare:** REMEDIAT ÎN COD — retry-ul este limitat la 60 de secunde pentru stările fără piață/eroare; schimbarea identității fixture-ului permite discovery imediat. Teste dedicate incluse; CI/live încă necesare.

### A-05 — HIGH — Starea Aloha API nu are writer/heartbeat verificabil

**Dovadă din audit:** verificarea `Aloha API connectivity writer` a eșuat; nu a fost identificat mecanismul care actualizează `service_checks.aloha_api`.

**Risc:** dashboard-ul poate afișa o stare conectată sau necunoscută care nu reflectă recepționarea recentă a datelor AlohaScan.

**Remediere necesară:**
- actualizarea stării la ingestia autentificată reușită;
- păstrarea timestamp-ului ultimei recepții valide;
- trecerea la stale/disconnected după un timeout definit și documentat;
- diferențierea dintre serviciul HTTP disponibil și fluxul de date AlohaScan funcțional.

**Test de acceptanță:** ingestie validă → connected cu timestamp; lipsă heartbeat peste timeout → stale/disconnected; ingestie reluată → connected.

**Stare:** REMEDIAT ÎN COD — ingestia autentificată actualizează atomic `aloha_api=connected`; monitorul marchează `disconnected` după 30 secunde fără ingestie. Teste incluse; validarea live pe STOCKHOLM rămâne necesară.

### A-06 — HIGH — Validarea prețului în frontend este permisivă

**Constatare din inspecția codului:** frontend-ul acceptă cotația când `quote_valid !== false`; astfel, lipsa câmpului poate fi interpretată ca preț valid.

**Risc:** un preț poate fi afișat în lipsa confirmării explicite a backend-ului.

**Remediere necesară:** frontend-ul trebuie să accepte prețul numai când `quote_valid === true`, iar valoarea numerică este prezentă și validă. În orice alt caz afișează `—`.

**Test de acceptanță:** `quote_valid=true` afișează prețul; false, null, lipsă sau valoare numerică invalidă afișează `—`.

**Stare:** REMEDIAT ÎN COD — frontend-ul cere `quote_valid === true`; verificarea în Safari/production rămâne necesară.

### A-07 — HIGH — Template-ul systemd are bind pe toate interfețele

**Dovadă din audit:** template-ul `deploy/aloha-bot.service` folosește `0.0.0.0`.

**Clarificare esențială:** auditul live a verificat unitatea activă și a confirmat:
`--host 100.119.133.60 --port 8081`, `ActiveState=active`, `SubState=running`, PID 31984 la momentul verificării.

Prin urmare, constatarea privește template-ul din repository, nu demonstrează că serviciul activ din producție ascultă pe toate interfețele.

**Remediere necesară:** corectarea template-ului la bind-ul privat aprobat și verificarea că instrucțiunile de instalare/deploy nu îl suprascriu cu `0.0.0.0`.

**Test de acceptanță:** unitatea generată/instalată folosește `100.119.133.60:8081`; serviciul activ nu este expus accidental pe interfețe publice.

**Stare:** REMEDIAT ÎN COD — template-ul folosește acum `--host 100.119.133.60 --port 8081`, identic cu bind-ul live verificat. Template-ul corectat nu a fost instalat în producție.

### A-08 — MEDIUM — Starea Polymarket poate fi marcată connected fără cerere de rețea nouă

**Constatare din inspecția codului:** o ramură de refresh poate seta starea connected chiar dacă în ciclul curent nu a fost efectuată o cerere de rețea care să confirme conexiunea.

**Risc:** indicatorul connected poate rămâne pozitiv fără dovadă recentă a conectivității.

**Remediere necesară:** starea trebuie legată de ultima verificare de rețea reușită și de un timestamp/heartbeat; ciclurile fără request nu trebuie să reînnoiască artificial confirmarea.

**Test de acceptanță:** request reușit actualizează connected și timestamp; request eșuat sau heartbeat expirat schimbă starea; ciclu fără request nu reînnoiește starea.

**Stare:** REMEDIAT ÎN COD — connected este actualizat numai după răspuns Gamma/CLOB reușit sau PONG WebSocket; starea devine degraded după 30 secunde fără confirmare de rețea. Test inclus; validarea live rămâne necesară.

### A-09 — MEDIUM — SQLite apare unknown în dashboard, deși Health API confirmă connected

**Dovadă live:** `/health` a returnat HTTP 200 și `database.status=connected`, `schema_version=2`; în schimb, secțiunea de service checks a raportat `sqlite=unknown`.

**Risc:** monitorizarea dashboard-ului nu reflectă starea reală a bazei de date.

**Remediere necesară:** o singură sursă coerentă de health pentru SQLite sau actualizarea corectă a `service_checks.sqlite` la verificarea reușită a bazei de date.

**Test de acceptanță:** aceeași stare și același timestamp logic sunt reflectate în health și dashboard; la eroare DB, ambele raportează indisponibilitatea.

**Stare:** REMEDIAT ÎN COD — `Database.initialize()` și `health()` scriu starea SQLite și timestamp-ul în `service_checks`; dashboard-ul citește aceeași înregistrare. Test inclus; validarea live rămâne necesară.

### A-10 — MEDIUM — Contradicție latentă între starea STOP și endpoint

**Constatare din inspecția codului:** dashboard/DB poate permite `can_stop=true` pentru anumite stări running/stopping, în timp ce endpoint-ul `stop_bot()` răspunde întotdeauna HTTP 409.

**Risc:** când motorul va fi implementat, UI poate activa STOP fără ca backend-ul să execute acțiunea.

**Remediere necesară:** până la implementarea motorului, `can_stop=false` în toate stările; ulterior, endpoint-ul și dashboard-ul trebuie să folosească aceeași mașină de stări. STOP trebuie să blocheze intrările noi, dar să continue gestionarea poziției deschise; nu vinde automat poziția.

**Test de acceptanță:** matrice de stări START/STOP și verificarea codurilor HTTP, a stării persistate și a comportamentului worker-ului.

**Stare:** REMEDIAT ÎN COD — `can_stop` rămâne false în dashboard până la implementarea worker-ului; endpoint-ul STOP rămâne dezactivat. Test inclus.

### A-11 — MEDIUM — Documentație README învechită

**Constatare din inspecția repository-ului:** README descrie un milestone inițial și nu reflectă fidel structura și starea actuală a proiectului.

**Remediere necesară:** actualizare README cu arhitectura actuală, instrucțiuni verificate, endpoint-uri și delimitarea clară între funcții implementate, dezactivate și planificate.

**Stare:** REMEDIAT ÎN COD — README reflectă acum arhitectura, capabilitățile actuale, restricțiile, verificările și limitele de producție.

### A-12 — MEDIUM — Documentația API este învechită

**Constatare din inspecția documentației:** există avertismente că unele rute ar putea să nu existe, deși rutele respective sunt declarate în `backend/app/main.py`.

**Remediere necesară:** compararea documentației cu rutele efectiv declarate și actualizarea exemplelor și răspunsurilor. Nu se documentează funcții doar planificate ca fiind disponibile.

**Stare:** REMEDIAT ÎN COD — documentația API separă rutele implementate, parțiale și dezactivate și descrie contractele actuale.

### A-13 — INFO / NOT IMPLEMENTED — Telegram

**Dovadă din audit:** writer-ul de conectivitate Telegram nu este implementat; statusul live este `unknown`.

**Clarificare:** aceasta este o funcționalitate neimplementată, nu o defecțiune a unei integrări funcționale.

**Remediere viitoare:** implementarea integrării Telegram, a verificării conexiunii, notificărilor persistente/outbox, retry controlat și protecției împotriva duplicatelor, conform pilonului 4.

**Stare:** NEIMPLEMENTAT — nu se consideră defect reparat.

## 40.3 Verificări live care au trecut

La data auditului, scriptul a confirmat:

- fișiere esențiale prezente;
- rutele API cerute declarate;
- restricție Over 0.5 YES activă și execuția ordinelor dezactivată;
- ID-uri HTML fără duplicate și asset-uri frontend existente;
- scanarea tiparelor de secrete fără detecții;
- serviciul systemd activ și în execuție;
- SQLite integrity `ok`, zero erori foreign key, schema version 2, fără tabele lipsă;
- HTTP `/health`: 200, baza de date connected;
- HTTP `/api/v1/dashboard`: 200, schema dashboard completă;
- HTTP `/api/v1/polymarket/status`: 200;
- starea Polymarket read-only și execuția dezactivată;
- 4 meciuri urmărite, 3 piețe matched, zero piețe cu scope invalid, zero câmpuri interzise și zero payload-uri de cotație invalide în datele stocate la momentul verificării;
- WebSocket dashboard: snapshot inițial primit.

Aceste verificări nu demonstrează singure funcționarea corectă a fluxului continuu de preț, a reconectării Polymarket sau a integrării Telegram.

## 40.4 Verificări neexecutate sau limitate

- JavaScript syntax: `NOT_RUN`, deoarece mediul de audit nu a găsit Node.js sau fișierul frontend necesar în contextul execuției. Nu este PASS.
- WebSocket dashboard: a fost confirmată doar conexiunea și primirea snapshot-ului inițial; nu a fost demonstrat fluxul continuu și reconectarea.
- Nu a fost demonstrat încă testul de încărcare cu 200 de meciuri.
- Nu a fost demonstrată comparația continuă între cotația botului și Best Ask din Polymarket.
- Nu au fost demonstrate scenariile complete de întrerupere/revenire pentru WebSocket Polymarket.
- Auditul nu certifică executarea ordinelor reale; aceasta rămâne dezactivată.

## 40.5 Ordinea obligatorie de remediere

1. A-01: WebSocket reconnect — resincronizare reală a order book-ului.
2. A-02: polling REST la 10 secunde pentru piețele deja urmărite.
3. A-03: eliminarea tuturor cotațiilor exacte/vechi din stările invalide.
4. A-06: frontend acceptă preț numai cu `quote_valid === true`.
5. A-04: retry discovery aplicat efectiv.
6. A-05 și A-08: monitorizare corectă Aloha API și Polymarket.
7. A-09: consistență SQLite health între endpoint și dashboard.
8. A-10: alinierea contractului STOP cu mașina de stări; execuția rămâne dezactivată.
9. A-07: corectarea template-ului systemd, fără schimbarea bind-ului live deja verificat.
10. A-11 și A-12: actualizarea documentației.
11. A-13: Telegram, ca etapă de implementare separată.

După remedieri se rulează din nou scriptul complet de audit, testele unitare și testele de integrare relevante. Problemele nu se marchează rezolvate doar pentru că un commit a fost creat; este necesară dovada testelor și, pentru comportamentul live, verificarea pe STOCKHOLM.

## 40.6 Reguli de actualizare a registrului

Pentru fiecare constatare se păstrează:
- ID-ul A-01…A-13;
- severitatea;
- descrierea și dovada inițială;
- commitul care conține remedierea;
- testele executate și rezultatele;
- verificarea pe STOCKHOLM, dacă este relevantă;
- starea finală: DESCHIS, ÎN LUCRU, REMEDIAT ÎN COD, VALIDAT LIVE.

Nu se șterg constatările istorice după remediere. Se marchează starea și se păstrează dovada, pentru a putea urmări ce s-a întâmplat și când.

**Starea registrului la 14 decembrie 2026: 12 constatări de audit deschise/în așteptare și Telegram neimplementat. Nicio remediere din acest registru nu este presupusă efectuată prin simpla documentare.**


## 40.7 Progres remedieri — PR #1 (14 decembrie 2026)

- Branch de remediere: \`fix/audit-critical-polymarket\`.
- Pull request draft: https://github.com/soareluna2025/aloha-bot/pull/1
- Ultimul commit verificat în această actualizare: \`c1b57f879b539b52de339b78e4369adac8ea9b21\`.
- A-01: rutina de reconnect apelează efectiv sincronizarea pentru asset-urile YES și persistă snapshot-ul REST.
- A-02: fiecare ciclu \`POLL_SECONDS=10\` cere din nou CLOB order book pentru piața matched; răspunsul REST nu suprascrie un update WebSocket mai nou.
- A-03: API-ul nu mai expune book/preț exact/rotunjit sau estimare dacă piața nu este matched ori \`quote_valid\` nu este true.
- A-06: cardul frontend afișează preț numai dacă \`quote_valid === true\`.
- Au fost adăugate teste pentru polling repetat, reconnect resync, sanitizarea cotației vechi și comportamentul când WebSocket este deconectat.
- Scriptul de audit CI nu mai raportează A-01/A-02/A-03 ca findings. Rămân alte constatări deschise, astfel încât workflow-ul complet se încheie cu exit code 1 în mod intenționat până la remedierea lor.
- Nu s-a făcut merge și nu s-a făcut deploy. STOCKHOLM (Suedia) și baza SQLite de producție nu au fost modificate.
- Statusurile REMEDIAT ÎN COD nu înseamnă VALIDAT LIVE. Pentru închidere completă sunt necesare verificări pe server după aprobarea și instalarea modificărilor.



## 40.8 Rezultatul CI după primul lot de remedieri

- Branch: \`fix/audit-critical-polymarket\`.
- Commit verificat: \`8c4649b55f2e3f427a44c5fd3eed54aec19903c6\`.
- GitHub Actions run: https://github.com/soareluna2025/aloha-bot/actions/runs/49377672630
- Rezultat: SUCCESS.
- Audit CI: 14 verificări, 1 constatare INFO, 0 CRITICAL, 0 HIGH, 0 MEDIUM, 0 LOW.
- Singura constatare rămasă: Telegram nu este implementat; este funcționalitate planificată, nu bug al unei funcții existente.
- Pasul CI include Python compileall și testele backend; job-ul a trecut integral.
- Auditul CI este static și de testare. Nu înlocuiește auditul live pe STOCKHOLM după instalarea explicit aprobată.
- Niciun cod nu a fost instalat pe STOCKHOLM; nicio bază de date de producție nu a fost modificată; execuția ordinelor rămâne dezactivată.

**Stare generală:** primul lot de remedieri A-01…A-12 este implementat și trece CI. Validarea live rămâne obligatorie înainte de deploy/închiderea completă. A-13 Telegram rămâne neimplementat.

## REGISTRUL CENTRAL ȘI CONTINUITATEA LUCRULUI

**Înainte de orice sesiune de lucru, se citește [registrul de stare](docs/STATUS_PROIECT.md).** Acesta este sursa autoritară pentru starea reală a fiecărei componente și pentru diferența dintre GitHub/CI și producția STOCKHOLM.

Reguli obligatorii:
- Orice modificare de cod/configurație, test, audit, instalare, verificare live sau schimbare de status se notează în `docs/STATUS_PROIECT.md`, cu commitul, mediul și dovada disponibilă.
- Dacă modificarea afectează arhitectura, API-urile, contractele de date, securitatea, deploy-ul sau modul de reluare a lucrului, se actualizează și documentul tehnic relevant.
- README, planul, registrul de status și documentele tehnice trebuie să se trimită reciproc prin linkuri; informația nu trebuie să existe doar într-un singur loc izolat.
- La reluarea lucrului din orice fișier sau componentă, se urmăresc linkurile către registrul central și către documentul tehnic relevant. Nu se presupune că o modificare este instalată doar pentru că apare în repository.
- **VERDE** = instalat și confirmat funcțional în producție pe STOCKHOLM.
- **GALBEN** = implementat și verificat în GitHub/CI, pregătit pentru instalare; utilizatorul este informat și aprobă explicit comanda de instalare.
- **ROȘU** = defect sau incomplet; **NEVERIFICAT** = fără dovezi suficiente.
- Nu se face deploy fără aprobarea utilizatorului. Frankfurt/AlohaScan nu se modifică fără autorizare separată.

Rolul documentelor:
- `docs/STATUS_PROIECT.md` — statusul real, dovezile, commiturile, mediul, instalarea și următoarea acțiune.
- `PLANUL_PROIECTULUI.md` — cerințe, arhitectură, domeniu și criterii de acceptare.
- `README.md` — punctul de intrare și harta documentației.
- `docs/` și `audit-output/` — contracte tehnice, constatări și dovezi detaliate.



## 22. Clarificare de domeniu — 15 decembrie 2026

Aloha-Bot este singura aplicație asupra căreia se lucrează. AlohaScan este exclusiv sursa externă a selecției de meciuri și a câmpurilor sportive prin API-ul său existent. Repository-ul, serverul, baza de date, configurația, deploy-urile și infrastructura AlohaScan sunt în afara domeniului și nu trebuie accesate sau modificate în cadrul lucrului Aloha-Bot.

Pentru Lambda, Aloha-Bot păstrează exclusiv `lambda_total` ca informație statică pre-match. Valoarea nu se recalculează, nu se actualizează din snapshot-uri live după prima valoare validă și nu influențează eligibilitatea sau deciziile de cumpărare/vânzare. `lambda_v2_total`, `lambda_home` și `lambda_away` sunt ignorate.

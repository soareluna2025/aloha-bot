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
- Valoarea Lambda primită trebuie păstrată la actualizările live. Un `null` ulterior nu trebuie să suprascrie o valoare validă deja primită.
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

În dashboard există o secțiune/stare prevăzută pentru conectivitatea Telegram. Integrarea completă de trimitere, notificare și raportare nu este demonstrată ca implementată și funcțională. Trebuie construită și testată.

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

# Regula obligatorie: două medii separate de lucru

**Stare:** regulă aprobată  
**Domeniu:** întregul proiect Aloha-Bot  
**Aplicare:** obligatorie pentru toate obiectivele, modulele, modificările UI și integrările viitoare

## 1. Cele două medii

Aloha-Bot va avea permanent două medii distincte:

- **Mediul 1 — PRODUCȚIE:** versiunea stabilă, destinată utilizării permanente. Nu se folosește pentru dezvoltare, experimente sau verificări care pot afecta utilizarea reală.
- **Mediul 2 — STAGING / TESTARE:** mediul de dezvoltare continuă. Aici se implementează, modifică, integrează și verifică obiectivele și modulele până la finalizare.

Cele două medii trebuie să fie separate astfel încât modificările, erorile, datele de test și repornirile din STAGING să nu afecteze PRODUCȚIA. Configurațiile și credențialele se gestionează separat; secretele nu se copiază în cod sau documentație.

## 2. Regula de dezvoltare și promovare

1. Obiectivele se implementează în STAGING, nu direct în PRODUCȚIE.
2. Fiecare obiectiv nou se integrează în STAGING cu modulele și funcțiile deja construite.
3. După fiecare etapă se execută testele specifice, testele de integrare și verificările de regresie în STAGING.
4. Versiunea STAGING rămâne disponibilă pentru verificarea vizuală de către utilizator pe iPhone. Se verifică toate ecranele și stările relevante, afișarea datelor, tranzițiile dintre categorii, pozițiile și istoricul, precum și adaptarea la dimensiunea ecranului.
5. Problemele găsite se corectează tot în STAGING și se repetă verificările afectate.
6. Finalizarea unui obiectiv individual **nu** autorizează instalarea lui separată în PRODUCȚIE.
7. Promovarea în PRODUCȚIE se face numai după ce întregul sistem planificat este integrat și trece validarea tehnică și vizuală completă.
8. Instalarea în PRODUCȚIE necesită aprobarea explicită a utilizatorului. Niciun rezultat CI verde și nicio validare parțială nu reprezintă, singure, permisiune de instalare.

## 3. Validarea vizuală pe iPhone

Validarea vizuală este obligatorie și distinctă de testele automate. Versiunea STAGING trebuie să poată fi deschisă de utilizator pe iPhone, pentru a verifica aplicația în condiții reale de utilizare.

Se verifică cel puțin:
- toate ecranele și navigarea dintre ele;
- dimensiunile, alinierea, spațierea, fonturile și lizibilitatea;
- butoanele și zonele interactive, inclusiv ușurința apăsării;
- cardurile meciurilor și afișarea corectă a echipelor, scorului, cronometrului și prețului;
- tranzițiile corecte între „Următorul meci”, „Poziție activă” și „Istoric”, inclusiv dispariția meciurilor descalificate;
- afișarea corectă a pozițiilor și rezultatelor;
- lipsa elementelor tăiate, suprapuse sau ieșite din ecran;
- comportamentul la dimensiunea și orientarea ecranului iPhone folosit la verificare.

Utilizatorul inspectează versiunea STAGING și confirmă dacă aspectul corespunde cerințelor. Orice ajustare solicitată se face în STAGING și se reverifică înainte de promovare.

## 4. Condiții cumulative pentru PRODUCȚIE

Promovarea este permisă numai când sunt îndeplinite toate condițiile:
- toate obiectivele planificate sunt implementate și integrate;
- contractele dintre module și fluxurile de date sunt verificate;
- testele unitare, de integrare, de regresie și verificările end-to-end relevante trec;
- scenariile de siguranță și recuperare au fost verificate;
- validarea vizuală completă pe iPhone a fost efectuată;
- utilizatorul confirmă versiunea finală din STAGING;
- utilizatorul aprobă explicit instalarea în PRODUCȚIE;
- există o procedură de revenire la versiunea stabilă anterioară.

## 5. Reguli de protecție

- PRODUCȚIA rămâne stabilă pe toată durata dezvoltării și validării.
- Nu se livrează incremental în PRODUCȚIE după fiecare obiectiv.
- Nu se testează funcții experimentale sau execuții reale de ordine în PRODUCȚIE.
- Datele și acțiunile din STAGING nu trebuie să poată declanșa tranzacții reale.
- Orice diferență între STAGING și PRODUCȚIE se documentează; nu se presupune că mediile sunt identice.
- Orice instalare în PRODUCȚIE se consemnează în jurnalul proiectului, cu commit-ul, verificările efectuate, aprobarea și rezultatul verificării live.

## 6. Semnificația mediilor

**STAGING = mediul în care construim și definitivăm aplicația.**  
**PRODUCȚIE = mediul în care instalăm versiunea finală aprobată și stabilă.**

Această regulă prevalează asupra oricărei proceduri anterioare care ar sugera instalarea fiecărui obiectiv separat în PRODUCȚIE.

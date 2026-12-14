# ALOHA-BOT — Registrul de stare al proiectului

Acest document este registrul vizual de lucru. Actualizăm fiecare pilon separat, pe măsură ce este verificat împreună cu utilizatorul. O componentă devine VERDE numai pe baza dovezilor consemnate.

## Legendă

- 🟢 **VERDE — VALIDAT:** verificat în mediul indicat și trecut.
- 🟡 **GALBEN — ÎN LUCRU:** există implementare sau remediere în GitHub, dar nu este încă validată în producție.
- 🔴 **ROȘU — NEIMPLEMENTAT / DEFECT:** lipsește sau nu funcționează.
- ⚪ **NEVERIFICAT:** nu există încă dovadă suficientă.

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
| Conexiunea inițială Dashboard WebSocket | 🟢 VERDE | Conexiunea a fost stabilită și snapshot-ul inițial a fost primit. |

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

## 3. Regula de actualizare

- Se lucrează pe câte un pilon, în ordinea stabilită de utilizator.
- Nu se schimbă un punct în VERDE doar pentru că există un commit sau un test automat; nivelul de verificare se notează explicit.
- Când utilizatorul confirmă că un pilon a fost parcurs și toate cerințele lui au trecut, actualizăm registrul din repository cu starea VERDE și dovezile.
- Nu se face merge, deploy sau modificare pe STOCKHOLM fără autorizarea explicită necesară.
- AlohaScan/Frankfurt rămâne neatins fără autorizare separată.

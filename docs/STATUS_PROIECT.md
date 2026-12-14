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
- Nu se execută ordine reale; modul rămâne read-only.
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
- M1 Integrare AlohaScan: schema Bot modelează și expune acum lambda_home/lambda_away; testele de ingestie și păstrare imuabilă sunt SUCCESS. Senderul AlohaScan nu trimite încă aceste două valori. Clientul suplimentar read-only către `/api/pre-lambda?ids=...` este implementat opțional în Bot (`ALOHASCAN_API_BASE_URL`, HTTPS obligatoriu, `ALOHASCAN_API_TOKEN` opțional); completează numai valorile home/away lipsă și nu le suprascrie. Conectarea reală rămâne blocată până există un endpoint public HTTPS accesibil din Render și configurarea lui. Testele dedicate au fost adăugate; rezultatul CI pentru ultimul commit este în așteptare.
- M2 Identificare piețe: logică existentă; trebuie demonstrată asocierea exclusivă pe meciurile primite și testate cazurile ambigue.
- M3 Preț/order book: WebSocket și polling există; reconectarea, resynchronizarea și prospețimea quote necesită audit/teste complete.
- M4 Tranzacționare/poziții: motorul de execuție nu este implementat/validat; START/STOP sunt intenționat blocate.
- M5 Control/siguranță: există bază de persistență și health checks; watchdog/recovery/audit end-to-end rămân de completat.
- Interfața: servită de aplicație; validarea vizuală reală pe iPhone nu a fost încă făcută.

## Următoarele acțiuni
1. Verificare HTTP externă pentru `/`, `/health`, `/api/v1/dashboard` și WebSocket.
2. Audit complet al modulelor și testelor existente.
3. Implementare incrementală în MEDIUL DE TEST, cu teste tehnice și actualizarea documentației.
4. Validare vizuală pe iPhone după ce aplicația este stabilă și populată cu fixture-uri de test.
5. Nicio promovare în STOCKHOLM fără aprobarea explicită a utilizatorului.

## Ultima actualizare
15 decembrie 2026. Clientul opțional de îmbogățire Lambda M1 și persistența imuabilă au fost adăugate pe ramura de test; verificarea CI pentru aceste modificări este în curs. Deploy-ul Render live curent include commitul documentației `ae1b7c62`; modificările ulterioare așteaptă CI și deploy. Vezi [ENV_TEST_RENDER.md](ENV_TEST_RENDER.md) și [ARHITECTURA_MODULARA.md](ARHITECTURA_MODULARA.md).

# MEDIUL DE TEST — Render

## Scop
Instanță web separată pentru dezvoltarea continuă și verificarea interfeței Aloha-Bot în Safari pe iPhone. Nu înlocuiește și nu modifică producția STOCKHOLM.

## Izolare
- Codul este publicat din ramura `test-environment/render`.
- Configurația Render este definită în `render.yaml`.
- Baza SQLite de test folosește `/tmp/aloha-bot-test.sqlite3`; datele se pot pierde la restart/redeploy sau înlocuirea instanței. Testele verifică recuperarea poziției în SQLite, dar planul Free nu oferă stocare persistentă garantată.
- Nu se copiază secretele, tokenurile sau datele bazei de producție.
- `PAPER_TRADING_ENABLED=true`; contul virtual pornește cu 50 USDC, BUY maxim 0.85, SELL minim 0.99 și minut maxim 70.
- START/STOP controlează exclusiv PAPER; pozițiile deschise sunt administrate și după STOP.
- Nu sunt configurate chei de tranzacționare; ordinele reale rămân dezactivate.
- Nu se modifică AlohaScan/Frankfurt și nu se schimbă endpointul de producție.
- Feed-ul push AlohaScan nu este încă conectat la acest mediu.
- Clientul suplimentar read-only pentru `/api/pre-lambda?ids=...` este implementat în Bot și se activează numai prin `ALOHASCAN_API_BASE_URL` (URL public HTTPS); `ALOHASCAN_API_TOKEN` este opțional dacă endpointul îl cere.
- Clientul completează numai `lambda_home`/`lambda_away` lipsă, nu suprascrie valorile deja primite și nu blochează ingestia dacă sursa suplimentară este temporar indisponibilă.
- Nicio adresă Tailscale privată și niciun secret din producție nu sunt presupuse sau copiate. Configurarea efectivă a endpointului public rămâne necesară.

## Publicare
- Repository: `soareluna2025/aloha-bot`
- Ramură: `test-environment/render`
- Serviciu Render: `aloha-bot-test-n2hj`
- Regiune: Frankfurt
- Plan: Free
- URL: https://aloha-bot-test-n2hj.onrender.com
- Deploy inițial: `dep-dcg7s3o473hc739a8630`, stare LIVE.
- Deploy funcțional curent: `dep-dcg8bo4l0ons73ee0q50`, commit `c344389e`, stare LIVE.
- Python Render este fixat la 3.12.16 pentru a corespunde CI.
- Auto-deploy: activ după verificările CI.

## Verificări încă necesare
- Test HTTP independent pentru pagina principală, `/health` și `/api/v1/dashboard`.
- Test WebSocket.
- Verificare vizuală pe iPhone Safari.
- Teste cu date fixture anonimizate și fără conectare la AlohaScan de producție.
- Test HTTP independent pentru `/` și `/api/v1/dashboard` nu a putut fi confirmat cu instrumentele disponibile; Render health-check `/health` răspunde 200 în logurile de serviciu.

## Limitări ale planului gratuit
Instanța gratuită poate intra în repaus după o perioadă fără trafic și poate necesita timp pentru repornire. Sistemul de fișiere este temporar; capitalul PAPER și pozițiile pot fi resetate la redeploy/restart. Recuperarea după restart este testată la nivel SQLite, dar persistența garantată în Render necesită o opțiune de stocare persistentă, care poate implica un cost și nu va fi activată fără aprobare.

## Stare
- Serviciul Render: LIVE.
- URL public: alocat și serviciul pornit; validarea HTTP/browser și iPhone rămâne în curs.
- Feed AlohaScan: neconectat; clientul suplimentar Lambda este implementat, dar neconfigurat.
- Selecție: maximum 20 de fixture-uri, live sau kickoff în următoarele 36 de ore.
- Heartbeat: AlohaScan marcat stale după 90 secunde; intrările PAPER sunt blocate dacă snapshotul fixture-ului este stale.
- PAPER: activat, dar botul pornește în stare STOPPED; capitalul virtual este inițializat la 50 USDC.
- Ordine reale: dezactivate.
- Producția STOCKHOLM: neatinsă.

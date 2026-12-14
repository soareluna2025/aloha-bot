# MEDIUL DE TEST — Render

## Scop
Instanță web separată pentru dezvoltarea continuă și verificarea interfeței Aloha-Bot în Safari pe iPhone. Nu înlocuiește și nu modifică producția STOCKHOLM.

## Izolare
- Codul este publicat din ramura `test-environment/render`.
- Configurația Render este definită în `render.yaml`.
- Baza SQLite de test folosește `/tmp/aloha-bot-test.sqlite3`; datele se pot pierde la restart sau înlocuirea instanței.
- Nu se copiază secretele, tokenurile sau datele bazei de producție.
- Nu sunt configurate chei de tranzacționare; executarea ordinelor rămâne dezactivată.
- Nu se modifică AlohaScan/Frankfurt și nu se schimbă endpointul de producție.
- Feed-ul AlohaScan nu este conectat la acest mediu; integrarea va fi făcută separat, cu un contract de test și fără secrete de producție.

## Publicare
- Repository: `soareluna2025/aloha-bot`
- Ramură: `test-environment/render`
- Serviciu Render: `aloha-bot-test-n2hj`
- Regiune: Frankfurt
- Plan: Free
- URL: https://aloha-bot-test-n2hj.onrender.com
- Deploy inițial: `dep-dcg7s3o473hc739a8630`, stare LIVE.
- CI pentru commitul inițial: SUCCESS.
- Auto-deploy: activ după verificările CI.

## Verificări încă necesare
- Test HTTP independent pentru pagina principală, `/health` și `/api/v1/dashboard`.
- Test WebSocket.
- Verificare vizuală pe iPhone Safari.
- Teste cu date fixture anonimizate și fără conectare la AlohaScan de producție.

## Limitări ale planului gratuit
Instanța gratuită poate intra în repaus după o perioadă fără trafic și poate necesita timp pentru repornire. Sistemul de fișiere este temporar; această instanță este pentru dezvoltare și validare, nu pentru producție.

## Stare
- Serviciul Render: LIVE.
- URL public: alocat și serviciul pornit; validarea HTTP/browser și iPhone rămâne în curs.
- Feed AlohaScan: neconectat.
- Ordine reale: dezactivate.
- Producția STOCKHOLM: neatinsă.

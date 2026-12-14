# MEDIUL DE TEST — Render

## Scop
Instanță web separată pentru verificarea continuă a interfeței Aloha-Bot în Safari pe iPhone. Nu înlocuiește și nu modifică producția STOCKHOLM.

## Izolare
- Codul este publicat din ramura `test-environment/render`.
- Configurația Render este definită în `render.yaml`.
- Baza SQLite de test folosește `/tmp/aloha-bot-test.sqlite3`; datele pot fi șterse la repornirea instanței.
- Nu se copiază secretele, tokenurile sau datele bazei de producție.
- Nu se configurează chei de tranzacționare și nu se activează executarea ordinelor.
- Nu se modifică AlohaScan/Frankfurt și nu se schimbă endpointul de producție.
- Feed-ul AlohaScan nu este conectat automat la acest mediu; până la aprobarea unei integrări separate, testarea vizuală folosește starea izolată a aplicației.

## Publicare
Render este configurat să redeployeze automat după fiecare push pe această ramură. URL-ul permanent este generat de Render după conectarea repository-ului și crearea serviciului; nu este considerat activ până când ruta `/health` și interfața sunt verificate efectiv.

## Limitări ale planului gratuit
Instanța gratuită poate intra în repaus după 15 minute fără trafic și poate necesita aproximativ un minut pentru repornire. Sistemul de fișiere este temporar; această instanță este pentru dezvoltare și validare vizuală, nu pentru producție.

## Stare
- Configurația din GitHub: pregătită.
- Serviciul Render: necreat / neautorizat.
- URL public: încă nealocat.
- Verificare iPhone: în așteptare.
- Producția STOCKHOLM: neatinsă.

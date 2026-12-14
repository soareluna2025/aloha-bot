# STATUS PROIECT ALOHA-BOT

## Medii
| Mediu | Stare | Observații |
|---|---|---|
| PRODUCȚIE — STOCKHOLM | Stabilă, separată | Nu se modifică în timpul dezvoltării. |
| MEDIUL DE TEST — Render | Configurație pregătită; serviciu necreat | Ramura `test-environment/render`; URL-ul nu este încă disponibil. |

## Reguli obligatorii
- Dezvoltarea și verificările vizuale se fac în MEDIUL DE TEST.
- Producția nu se modifică până când aplicația completă nu trece verificările tehnice și vizuale și utilizatorul nu aprobă explicit promovarea.
- Nu se folosesc secrete, tokenuri, baze de date sau chei de producție în test.
- Nu se execută ordine reale; modul rămâne read-only.
- Modificările din MEDIUL DE TEST se publică automat prin ramura dedicată.
- Starea GREEN înseamnă instalat și verificat live; configurația pregătită, fără URL funcțional, nu este GREEN.

## Ultima actualizare
Pregătită configurația inițială Render și documentată izolarea mediului. Serviciul extern încă necesită conectarea contului Render la repository-ul GitHub. Vezi [ENV_TEST_RENDER.md](ENV_TEST_RENDER.md).

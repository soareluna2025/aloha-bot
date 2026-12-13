# Aloha-Bot

Private project for the Aloha-Bot control dashboard and its backend.

## Current milestone: interface first

The first implementation milestone is the dashboard interface, using the visual language of the Lambda match-detail screen in `soareluna2025/cartelinho` as a read-only design reference.

### Design rules

- Near-black background, dark navy surfaces, restrained teal accent.
- Compact typography, tabular figures, subtle borders, rounded cards and consistent spacing.
- Mobile-first layout for Safari on iPhone, with a wider desktop layout.
- No decorative charts, animations, invented statistics or placeholder trading activity.
- Only the agreed dashboard sections: START/STOP, capital, active position, next manually selected Aloha match, operations history, and four connection states.

### Truthful initial state

Until the backend and integrations are implemented, the interface displays unavailable/unchecked values. It must not fabricate capital, positions, matches, executions, profit or connection health. START and STOP remain unavailable unless the backend explicitly reports that the action is allowed.

## Proposed frontend/backend contract

The frontend expects:

- `GET /api/v1/dashboard` — complete dashboard snapshot.
- `POST /api/v1/bot/start` — request bot start.
- `POST /api/v1/bot/stop` — request bot stop.
- `WS /ws/dashboard` — push dashboard updates.

The exact response schema and trading-state transitions will be defined and tested before real trading is enabled.

## Project layout

- `frontend/index.html` — dashboard structure.
- `frontend/assets/css/app.css` — responsive visual system.
- `frontend/assets/js/app.js` — API-driven rendering and controls.

No connection to the Frankfurt AlohaScan/Elefant server is configured by this initial interface milestone.

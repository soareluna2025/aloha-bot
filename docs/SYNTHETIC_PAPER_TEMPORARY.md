# Temporary Synthetic PAPER Module

This feature is temporary and must remain isolated from the real-feed PAPER engine and LIVE.

## Runtime switch

Environment variable: `ALOHABOT_SYNTHETIC_PAPER_ENABLED`

- `1` (default): load the synthetic simulator, start its monitor, expose its three API routes, and show its dashboard panel.
- `0`: do not import the simulator module, instantiate it, start its monitor, register its API routes, or show its dashboard panel. The existing PAPER and LIVE code paths are unchanged.

The flag is read at application startup; restart the API service after changing it.

## Removal manifest

The simulator can be removed in one dedicated commit. Delete:

- `backend/app/synthetic_paper.py`
- `backend/tests/test_synthetic_paper.py`
- `backend/tests/test_synthetic_paper_flag.py`
- `docs/SYNTHETIC_PAPER_TEMPORARY.md`

Revert only the synthetic-specific marked changes in these shared files to their pre-feature versions:

- `backend/app/main.py`: feature flag/lazy import, simulator instance, monitor task, dashboard projection, guarded endpoint functions and conditional route registration.
- `frontend/index.html`: the `syntheticPaperSection` panel and its cache-version change if no longer needed.
- `frontend/assets/js/app.js`: synthetic status rendering and start/stop handlers, plus the dashboard flag gate.
- `frontend/assets/css/app.css`: the block beginning `/* Isolated synthetic PAPER lab */`.

Do not revert unrelated PAPER, Polymarket, Aloha selection, or dashboard changes. No database migration or persistent synthetic data is created by this feature.

## Isolation guarantees

Synthetic events, virtual balance, and virtual position live only in process memory. The simulator does not read AlohaScan or Polymarket, write to the real PAPER ledger, send Telegram transaction notifications, or place real orders.

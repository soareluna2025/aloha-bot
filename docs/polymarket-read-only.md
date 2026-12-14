# Polymarket read-only integration

## Scope and safety

This milestone connects Aloha-Bot to Polymarket's public market-data interfaces only.

- Gamma public search/event endpoints are used to discover markets.
- CLOB public order-book reads are used for executable YES-side bid/ask and visible depth.
- The public market WebSocket is used for live book/top-of-book/last-trade updates.
- No Polymarket account, wallet, API key, signature, balance endpoint, order endpoint, cancellation endpoint, or authenticated user stream is configured or called.
- The service exposes `order_execution_enabled: false`; Aloha-Bot START and STOP remain disabled.
- Aloha remains the only source of selected fixtures. The service only searches for a Polymarket market for fixtures already present in Aloha's selected queue.

Official references:
- https://docs.polymarket.com/market-data/overview
- https://docs.polymarket.com/market-data/discover-markets
- https://docs.polymarket.com/market-data/prices-order-books
- https://docs.polymarket.com/market-data/realtime-data

## Automatic workflow

1. Aloha ingestion stores the selected fixture as before.
2. The background service reads only the stored Aloha selection queue.
3. Gamma `/public-search?q=<home team> <away team>` discovers candidate events.
4. The service fetches event details and requires both team names in the event title/slug.
5. It requires exactly one active market whose question explicitly identifies Over 0.5 Goals and whose outcomes contain unambiguous YES and NO labels.
6. It stores event, market, condition and outcome asset identifiers in the same SQLite database, in a dedicated `polymarket_market_state` table.
7. For supported CTF/Protocol V1 markets, it reads the YES order book from CLOB `GET /book?token_id=<YES asset id>`.
8. The market WebSocket subscribes to the YES asset ID and updates the stored book/top-of-book/last-trade values. REST polling remains the recovery path.
9. If the fixture is removed from Aloha's selected queue, its Polymarket record is marked `not_selected`; no new fixture is independently selected.

## Matching policy

The service does not choose a fixture. It correlates the Aloha fixture to a market.

- Both Aloha team names must be present in the event title or slug.
- The market question must explicitly include Over 0.5 and Goals.
- Outcomes must contain YES and NO; the YES asset is selected by the outcome label, not by assuming array position.
- Exactly one matching active market is required.
- Zero matches become `not_found`; multiple matches become `ambiguous` and require manual review.
- Missing identifiers or ambiguous outcomes are rejected.
- Protocol V2 is recognized separately. Its `positionIds` are never passed to the legacy CTF `token_id` REST endpoint. The current adapter marks these as `unsupported_protocol` pending a verified V2-compatible public client path.

## Read-only market data

For a supported market the stored book includes:
- full visible bid and ask levels;
- best bid and best ask (derived from sorted price levels, not assumed response order);
- spread and midpoint (only when both sides exist);
- visible bid/ask depth in shares;
- last trade price, book hash/timestamp, minimum order size and tick size when supplied;
- Gamma volume, 24-hour volume, liquidity, fee flags and maker/taker fee metadata.

Best ask is the lowest visible ask and is the relevant public quote for a hypothetical buy. Midpoint and last trade are reference values, not executable buy prices. Empty asks mean no visible buy quote.

The optional `budget_usdc` query on the match endpoint walks visible asks and estimates shares, spend, average price and any unfilled budget. It is explicitly marked `read_only_estimate_not_an_order`; it does not reserve funds, account for private account state, or create an order. It only estimates against the visible snapshot, excludes fees and private account balance, and can change immediately.

## API endpoints

- `GET /api/v1/polymarket/status` — integration mode and all tracked market states.
- `GET /api/v1/polymarket/matches/{source_match_id}` — one Aloha fixture's market mapping and latest book.
- `GET /api/v1/polymarket/matches/{source_match_id}/history?interval=1d` — public YES-token price history from the Data API v2 (`1h`, `1d`, `1w`, `max`).
- `GET /api/v1/polymarket/matches/{source_match_id}?budget_usdc=100` — optional hypothetical visible-book buy estimate.
- `POST /api/v1/polymarket/matches/{source_match_id}/refresh` — force a read-only Gamma/CLOB refresh for a fixture already in Aloha's queue.
- `GET /api/v1/dashboard` — now includes a `polymarket` read-only summary; connectivity remains in `connectivity.polymarket`.

Discovery retries every 60 seconds when there is no supported unique match. Supported market books are refreshed by REST polling every 10 seconds and by the WebSocket stream when available.

## Persisted states

- `matched`: one verified supported market and YES/NO asset IDs.
- `not_found`: no qualifying event/market found.
- `ambiguous`: more than one candidate; manual review required.
- `unsupported_protocol`: matching market found but its protocol cannot be safely read by this adapter.
- `unmatched`: missing or ambiguous required market metadata.
- `error`: Gamma/CLOB request failed; retried after the discovery backoff.
- `not_selected`: fixture no longer exists in Aloha's selection queue.

## Later account integration

The read-only public market-data service is separate from the future account adapter. When the user authorizes account connection, a separate module can add authenticated balance, positions, orders and fills. No user account credentials are needed or stored for this milestone. Paper capital remains a separate simulation ledger and must not be presented as a real Polymarket balance.

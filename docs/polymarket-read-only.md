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
5. It requires exactly one active market whose question explicitly identifies Over 0.5 Goals and which exposes an unambiguous YES outcome label.
6. It stores the matched event and market metadata plus only the Over 0.5 YES asset identifier in the same SQLite database, in a dedicated `polymarket_market_state` table.
7. For supported Protocol V1 and V2 markets, it reads only the Over 0.5 YES order book from CLOB `GET /book?token_id=<YES asset id or position id>`. V2 position-ID book access was verified with live HTTP 200 responses.
8. For Protocol V1, the market WebSocket subscribes only to the Over 0.5 YES asset ID. Protocol V2 is refreshed by REST polling every 10 seconds. REST polling remains the recovery path.
9. If the fixture is removed from Aloha's selected queue, its Polymarket record is marked `not_selected`; no new fixture is independently selected.

## Matching policy

The service does not choose a fixture. It correlates the Aloha fixture to a market.

- Both Aloha team names must be present in the event title or slug.
- The market question must explicitly include Over 0.5 and Goals.
- The market must expose an unambiguous YES outcome; only its YES asset identifier is selected. No NO asset identifier is stored or used.
- Exactly one matching active market is required.
- Zero matches become `not_found`; multiple matches become `ambiguous` and require manual review.
- Missing identifiers or ambiguous outcomes are rejected.
- Protocol V1 uses the YES `clobTokenIds` entry; Protocol V2 uses only the YES `positionIds` entry. Both are read through the public CLOB book endpoint, with the V2 position-ID path verified against live HTTP 200 responses.
- The adapter stores and polls only the Over 0.5 Goals YES asset. It does not retain the NO asset ID, subscribe to NO, fetch another market's order book, or expose other market outcomes.
- Gamma event metadata may contain multiple markets in its event response; the adapter filters this response in memory and persists only the single qualifying Over 0.5 Goals market. No other market's order book or quote is requested.

## Read-only market data

For a supported market the stored book includes:
- full visible bid and ask levels for the Over 0.5 Goals YES asset only;
- best bid and best ask (derived from sorted price levels, not assumed response order);
- spread and midpoint (only when both sides exist);
- visible bid/ask depth in shares;
- last trade price, book hash/timestamp, minimum order size and tick size when supplied;
- Gamma volume, 24-hour volume, liquidity, fee flags and maker/taker fee metadata.

Best ask is the lowest visible ask and is the only quote eligible for the Aloha-Bot Over 0.5 YES price field. The adapter also returns its rounded cents value as `over_05_yes_best_ask_cents`. Midpoint and last trade are reference values and must not be substituted. Empty asks mean no visible buy quote; the UI must show `—`. No price from another market may ever be used as a fallback.

The optional `budget_usdc` query on the match endpoint walks visible asks and estimates shares, spend, average price and any unfilled budget. It is explicitly marked `read_only_estimate_not_an_order`; it does not reserve funds, account for private account state, or create an order. It only estimates against the visible snapshot, excludes fees and private account balance, and can change immediately.

## API endpoints

- `GET /api/v1/polymarket/status` — integration mode and all tracked market states.
- `GET /api/v1/polymarket/matches/{source_match_id}` — one Aloha fixture's market mapping and latest book.
- `GET /api/v1/polymarket/matches/{source_match_id}/history?interval=1d` — public YES-token price history from the Data API v2 (`1h`, `1d`, `1w`, `max`).
- `GET /api/v1/polymarket/matches/{source_match_id}?budget_usdc=100` — optional hypothetical visible-book buy estimate.
- `POST /api/v1/polymarket/matches/{source_match_id}/refresh` — force a read-only Gamma/CLOB refresh for a fixture already in Aloha's queue.
- `GET /api/v1/dashboard` — now includes a `polymarket` read-only summary; connectivity remains in `connectivity.polymarket`.

Discovery retries every 60 seconds when there is no unique Over 0.5 Goals market. Protocol V1 books use REST polling every 10 seconds and the WebSocket stream; Protocol V2 books use REST polling every 10 seconds.

## Persisted states

- `matched`: one verified Over 0.5 Goals market and its YES asset ID only.
- `not_found`: no qualifying event/market found.
- `ambiguous`: more than one candidate; manual review required.
- `unmatched`: missing or ambiguous required market metadata.
- `error`: Gamma/CLOB request failed; retried after the discovery backoff.
- `not_selected`: fixture no longer exists in Aloha's selection queue.

## Later account integration

The read-only public market-data service is separate from the future account adapter. When the user authorizes account connection, a separate module can add authenticated balance, positions, orders and fills. No user account credentials are needed or stored for this milestone. Paper capital remains a separate simulation ledger and must not be presented as a real Polymarket balance.


## Explicit market-access restriction

Aloha-Bot is restricted to the Over 0.5 Goals YES outcome for each fixture already selected by AlohaScan. This is a backend connector restriction, not a frontend visibility rule. Only the qualifying market's YES asset ID is persisted and polled. No NO asset ID is retained, no other market order book is requested, and no other market price can be returned as a fallback. Order execution remains disabled.

# Official Polymarket SDK adapter

## Pin and runtime compatibility

Aloha-Bot CI currently runs Python 3.12. The official `polymarket-client`
package requires Python 3.11 or newer. The dependency is pinned exactly to
`0.24.0` so SDK behavior cannot change under an unreviewed minor release.

## Current implementation boundary

`backend/app/polymarket_sdk.py` wraps only the SDK's asynchronous public
methods: market lookup by ID/slug, event lookup, and CLOB order-book lookup.
It converts the typed SDK order-book model into the raw shape already consumed
by Aloha's existing `normalise_book()` function.

The adapter is deliberately not connected to `PolymarketService` yet. The
existing discovery/match-association rules, V1/V2 identifier selection,
Over 0.5 Goals YES restriction, fee handling, and strategy state remain
authoritative until parity tests prove a safe replacement.

## Security boundary

This module imports and constructs only `AsyncPublicClient`. It does not
instantiate `SecureClient`, derive CLOB credentials, read credential vault
entries, sign, submit, cancel, or transfer anything. No account secrets are
needed for these public-data tests.

## Known SDK caveats for the authenticated phase

- `SecureClient.create()` requires a private key and calls wallet-readiness
  logic that can deploy a default Deposit Wallet. It must not be used for
  read-only identity discovery or casually initialized in production.
- `authorize_session_key()` is an owner operation: it requires an owner
  Deposit Wallet client and a Builder/Relayer API key, signs a relayed wallet
  authorization, and waits for confirmation. It is not a harmless read call.
- SDK docs warn that minor releases in the 0.x series may contain breaking
  changes; keep the exact version pin and regression tests.
- Fill reconciliation must use `size_matched` or `list_account_trades()`;
  deprecated `associate_trades` may be empty even when fills exist.
- Deposit Wallet account-wide order views require
  `list_wallet_open_orders()`, not merely `list_open_orders()`.

No authenticated connector or order execution is enabled by this adapter.

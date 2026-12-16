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

## Compatibility and public-data parity

- Repository CI uses Python 3.12; SDK `0.24.0` requires Python 3.11+.
- The package is pinned exactly to `polymarket-client==0.24.0`.
- `scripts/polymarket_sdk_public_smoke.py` discovers an active V1 market through
  the SDK, fetches the same market and CLOB order book through the SDK and raw
  public endpoints, and compares market identity/question plus best bid/ask.
- The live public parity probe passed in GitHub Actions on 2026-12-16. It uses
  no account credentials and performs no mutations.

## Authenticated account adapter prepared (not activated)

`backend/app/polymarket_session_account.py` provides a guarded, read-only
Session Key account adapter. It is not imported by application startup and is
not wired into the dashboard. It requires an explicitly supplied Session Key
and verified Deposit Wallet address, then checks that the SDK reports the
expected signer, exact wallet, and `DEPOSIT_WALLET` type before returning.

It exposes only:
- collateral balance/allowance (raw base units);
- wallet-wide positions and activity;
- wallet-wide open orders across owner/session signers;
- wallet-wide trades, plus authenticated Session Key fills.

The balance denomination/decimals must still be verified from the actual
collateral asset before the UI labels it USDC or pUSD. Wallet-wide trade history
is needed so manually opened positions are not omitted; bot-managed activity
will be identified by correlating persisted bot order IDs.

## Secret minimization and owner authorization

The production vault allowlist is reduced to one secret:
`polymarket-session-key`. The SDK derives that Session Key's CLOB API
credentials at runtime; they are not separately persisted.

The owner's primary private key and the Relayer/Builder credential used for
Session Key authorization/revocation remain outside the production bot. The
owner authorization must be performed separately, with the CLOB venue scope
only. That scope is not market- or budget-specific: Aloha's Over 0.5 YES,
price, and budget restrictions must be enforced by its own order gate. A
Session Key cannot withdraw funds, but a compromised CLOB-scoped key could
still trade other CLOB markets unless the application gate is functioning.

No owner key, Relayer/Builder credential, Session Key, or CLOB credential has
been created or provisioned. No authenticated account call, real order,
cancellation, deposit, withdrawal, or transfer has been performed.

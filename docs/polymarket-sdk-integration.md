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

- `AsyncSecureClient.create()` requires a private key and calls wallet-readiness
  logic that can deploy a default Deposit Wallet. Production code must first
  perform the read-only relayer `/deployed?address=...&type=WALLET` check and
  continue only for an unambiguous `deployed: true` response.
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

`backend/app/polymarket_deposit_wallet.py` provides a guarded, read-only
Deposit Wallet adapter. It reads the owner private key only from the
`polymarket-owner-private-key` systemd credential and reuses the saved encrypted
CLOB credentials through the SDK `credentials` parameter. Before
`AsyncSecureClient.create()`, it verifies the exact wallet's relayer deployment
status and checks that the saved CLOB API key is active. False, malformed,
unknown or failed deployment checks stop before SDK initialization. After
creation it verifies the exact signer, wallet and `DEPOSIT_WALLET` type.
The protected `/api/v1/polymarket/account/sdk-identity` endpoint performs an
explicit read-only identity check and collateral balance read, then closes the
SDK client. It is not called automatically by the dashboard.

The legacy `polymarket_session_account.py` adapter now refuses Session Key
initialization; no Session Key, Builder Key or Relayer API key is used.

It exposes only:
- collateral balance/allowance (raw base units);
- wallet-wide positions and activity;
- wallet-wide open orders;
- wallet-wide trades and account fills.

The balance denomination/decimals must still be verified from the actual
collateral asset before the UI labels it USDC or pUSD. Wallet-wide trade history
is needed so manually opened positions are not omitted; bot-managed activity
will be identified by correlating persisted bot order IDs.

## Secret minimization and owner authorization

The production secret allowlist contains only `polymarket-owner-private-key`,
provided through an encrypted systemd credential. The saved CLOB `apiKey`,
`secret` and `passphrase` remain encrypted in `polymarket-auth.enc`; the SDK
receives them as `ApiKeyCreds` via `credentials=`. The SDK's `create()` validates
provided credentials and may otherwise derive credentials, so the adapter
first verifies the existing API key with a read-only `/auth/api-keys` request
and fails closed if it is not active.

No Session Key, Builder Key or Relayer API key is configured. MetaMask
authorization remains enabled until the SDK path has been verified on the
Stockholm server. The owner private key has not been added or provisioned by
this code change. No live SDK connection, order, cancellation, wallet
Deployment, deposit, withdrawal or transfer has been performed.

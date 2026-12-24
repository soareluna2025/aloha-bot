# Deprecated Polymarket Session Key account adapter

**Status: superseded on 16 December 2026.**

The former Session Key design is not the selected production architecture.
`backend/app/polymarket_session_account.py` is now a compatibility stub that
refuses to initialize the SDK with a Session Key.

The current implementation is
`backend/app/polymarket_deposit_wallet.py`. It uses the existing owner signer
and Deposit Wallet, reads the owner key only from the encrypted systemd
credential `polymarket-owner-private-key`, and reuses the saved encrypted CLOB
credentials through SDK `credentials=ApiKeyCreds(...)`.

Before `AsyncSecureClient.create()`, it requires a read-only relayer response
with the exact boolean `deployed: true` for the configured wallet and
`type=WALLET`. It also verifies the saved CLOB API key is active before
initialization. It then verifies the signer, wallet address, and
`DEPOSIT_WALLET` type reported by the SDK.

The adapter exposes read-only collateral balance/allowance, positions,
wallet-wide open orders, activity, and trades. It has no order placement,
cancellation, deposit, withdrawal, transfer, or wallet-administration methods.

The protected `GET /api/v1/polymarket/account/sdk-identity` endpoint is the
explicit server-side verification entry point. It is not automatically called.
No owner private key has been provisioned by this repository change, and no
live SDK connection has yet been confirmed on the Stockholm server.

MetaMask CLOB credential bootstrap remains in place until the SDK identity
check succeeds on the server. Do not remove it prematurely.

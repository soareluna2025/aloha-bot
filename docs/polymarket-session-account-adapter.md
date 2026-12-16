# Polymarket Session Key account adapter

This is a preparation layer only. It is not imported by the application lifespan,
does not start a network connection on startup, and has no order-placement,
order-cancellation, deposit, withdrawal, transfer, or wallet-administration
methods.

## Connection contract

`PolymarketSessionAccountSDK.connect()` accepts:
- the separate CLOB-scoped Session Key private key;
- the independently verified Deposit Wallet address.

It calls the official `AsyncSecureClient.create(private_key=..., wallet=...)`
with the explicit wallet address, then fails closed unless the SDK reports:
- signer address equal to the address derived from the supplied Session Key;
- wallet address equal to the configured Deposit Wallet;
- wallet type exactly `DEPOSIT_WALLET`.

A mismatch closes the client and raises an error. This factory must not be called
until the Deposit Wallet is verified and the Session Key authorization is
confirmed. It is not an identity-discovery tool.

## Read-only account operations

The adapter exposes only:
- collateral balance/allowance;
- wallet positions;
- Deposit-Wallet-wide open orders across owner and session signers;
- wallet activity;
- wallet-wide Data API trade history, including manual and bot activity;
- authenticated Session Key account fills for order-level reconciliation.

Balance and allowance are returned in base units. The asset denomination and
decimal conversion must be verified from the actual collateral contract before
displaying USDC or pUSD. No assumption is made from the generic COLLATERAL enum.

For the account dashboard, use wallet-wide positions, activity, and
`list_wallet_trades()` so manually opened positions are not omitted. Correlate
bot-managed activity against the bot's own persisted order IDs. Use
`size_matched` and/or `list_account_trades()` for authenticated signer fill
reconciliation. Do not infer that an order is unfilled from an empty deprecated
`associate_trades` field.

## Session Key permission boundary

The official SDK currently exposes the known session-key venue scopes
`CLOB` and `COMBOSRFQ`, plus `ALL`. The intended grant for Aloha-Bot is
`CLOB` only. This is a venue-level scope, not a market-level restriction:
it does not itself constrain the signer to Over 0.5 Goals YES, a price ceiling,
or a budget. Those strategy constraints must be enforced independently by
Aloha-Bot before every order. A compromised Session Key could otherwise trade
other CLOB markets, but Polymarket documents that a Session Key cannot withdraw
funds from the Deposit Wallet.

## Owner authorization remains external

The SDK owner authorization operation requires a Deposit Wallet owner signature
and a Relayer or Builder API credential. Neither the owner's primary private key
nor the Relayer/Builder credential is accepted by this production adapter or
stored in the production vault. Owner authorization and revocation must be
completed through a separately reviewed, user-controlled process.

No live account connection or real order execution is enabled by this module.

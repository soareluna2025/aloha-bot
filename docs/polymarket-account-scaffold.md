# Polymarket account integration scaffold

## Purpose

This milestone prepares a dedicated integration boundary for the existing Polymarket profile **Laganenze**. It is not an account migration in the sense of moving funds or creating a new wallet. The existing public market-data adapter remains separate.

The scaffold adds:
- a stable backend status contract and `GET /api/v1/polymarket/account/status`;
- the same status contract in `GET /api/v1/dashboard` for the live dashboard;
- a separate account panel in the frontend with its own CSS and state;
- explicit labels separating the local Aloha-Bot ledger from authenticated Polymarket account data;
- tests that assert the scaffold cannot report authentication, balances, positions, orders, or trading as active.

## Identity facts and important warning

The profile-associated address currently known is:

`0xe3de7d713fac453f61ff4cd6a82292d17ff33aca`

Polymarket labels this address for API use only and warns not to send funds to it. The UI therefore labels it as a profile/API address, never as a deposit address.

The **Signer Address is not yet identified**. It must be read from the authenticated wallet/SDK relationship during the later identity-verification step. The profile/API address must not be assumed to be the signer, owner, deposit address, or a substitute for any of them.

The wallet model is also deliberately `unverified` until it is confirmed technically. The account creation date suggests a newer wallet model, but that is not sufficient proof by itself.

## Current scaffold contract

The account payload contains:
- profile username and profile/API address;
- signer address and wallet-type verification state;
- connection and authentication state;
- separate CLOB, Relayer and Session Key status;
- balance with asset, total, available and allowance fields;
- positions, wallet-wide open orders and account activity collections;
- explicit read permissions and trading/transfer safety flags.

All account data fields are currently `not_synced`, all authentication fields are `not_configured`, and all read/trading permissions are false. No data is fabricated from the local PAPER ledger or public market quotes.

## Later integration pieces — keep these separate and plug them in one at a time

1. **Identity discovery:** establish the profile, owner/signer, proxy/deposit wallet relationship and wallet type using the official Polymarket SDK. Record the exact verified addresses and their roles.
2. **Owner authorization:** design the owner-approved authorization ceremony so the primary signer private key is not copied to or stored on the Aloha-Bot server.
3. **CLOB authentication:** derive/validate the official CLOB credentials through the supported SDK flow. Keep CLOB credentials distinct from Relayer/Builder credentials.
4. **Relayer capability:** add only if required by the verified wallet/session-key flow. Treat its credentials as a separate capability.
5. **Session Key:** create a dedicated bot key only after explicit user approval; select least-privilege scopes rather than the SDK's broad default; show expiry and revocation state.
6. **Balance and allowance:** read the actual collateral asset and denomination from the account/API. Do not assume USDC or pUSD in advance.
7. **Positions:** load the account's real positions and valuation independently of the local ledger.
8. **Orders:** load wallet-wide open orders, including orders submitted by delegated/session signers where supported; reconcile order IDs, fills and cancellations.
9. **Activity:** load account trades and deposit/withdrawal activity, with pagination and stable external IDs.
10. **Reconciliation:** make reconnect/restart recovery idempotent and compare remote account state with the local mirror before any future execution.
11. **Execution layer:** implement order creation, signing, posting, cancellation, fill tracking and failure handling as a separate later milestone. It remains disabled until separately authorized and validated.
12. **Notifications and operations:** add account sync/error/revocation alerts and operational audit records without exposing credentials.

## Security and separation invariants

- No owner private key, seed phrase, signature, Session Key, CLOB secret or Relayer secret is requested or stored by this scaffold.
- No wallet connection, signing, API credential derivation, Session Key creation/revocation, balance request, order placement/cancellation, transfer, claim or redemption is performed.
- Real order execution and fund transfers remain disabled.
- The existing public Polymarket market-data adapter is unchanged.
- PAPER and Synthetic PAPER balances/positions remain separate and must never be shown as the real Polymarket account.
- No database schema migration is required for this scaffold. Persisted account mirrors and audit tables should be introduced only with their corresponding authenticated data modules.
- The frontend has no active account-connect or trading buttons yet; future controls will be added only with the corresponding safe backend capability.

## Validation

The scaffold tests verify:
- profile identity defaults and environment overrides;
- signer and wallet type remain unverified until the SDK integration exists;
- balances, positions, open orders and activity remain unsynchronized;
- CLOB, Relayer and Session Key credentials remain unconfigured;
- account read permissions, order execution and fund transfers remain disabled.

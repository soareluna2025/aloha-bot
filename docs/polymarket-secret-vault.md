# Polymarket secret storage — current Deposit Wallet design

This document supersedes the earlier Session Key vault plan.

## Current secret boundary

- The owner signer private key is read only from the encrypted systemd credential
  `polymarket-owner-private-key`, through `CREDENTIALS_DIRECTORY`.
- There is no environment-variable, .env, repository, frontend, SQLite, or
  arbitrary-file fallback for the owner key.
- Existing CLOB `apiKey`, `secret`, and `passphrase` remain encrypted in
  `/var/lib/aloha-bot/polymarket-auth.enc` with AES-256-GCM. The encryption key
  is a separate systemd credential named `polymarket-auth-encryption-key`.
- The SDK receives saved CLOB credentials as `ApiKeyCreds` through its
  `credentials=` parameter. A read-only `GET /auth/api-keys` preflight checks
  the saved key is active before SDK initialization.
- Session Keys, Builder Keys, and Relayer API keys are not used by this design.

## SDK safety gate

Before `AsyncSecureClient.create()`, the adapter calls:

```text
GET https://relayer-v2.polymarket.com/deployed
    ?address=0xe3de7d713fac453f61ff4cd6a82292d17ff33aca
    &type=WALLET
```

Only a JSON object with the exact boolean `deployed: true` permits SDK
initialization. False, malformed, missing, or failed responses stop before
`create()`. After creation, the adapter verifies signer
`0xC9a322421D9107986A6Da226214D4e541ED9741C`, the configured Deposit Wallet,
and `wallet_type=DEPOSIT_WALLET`.

The protected `GET /api/v1/polymarket/account/sdk-identity` route performs an
explicit read-only identity check and collateral balance read, then closes the
SDK client. It is not called automatically by the dashboard.

## Provisioning boundary

The installer adds `LoadCredentialEncrypted=polymarket-owner-private-key:...`
only when the encrypted credential file already exists. This repository change
does not create that file or provision a key. The owner key has not been
provided to the application or configured on the Stockholm host by this work.

MetaMask authorization remains available for the existing CLOB credential
bootstrap until the SDK path is verified on the Stockholm server. Do not remove
that flow before the protected SDK identity check succeeds.

## Operational invariants

- Never commit plaintext secrets, encrypted blobs, host keys, or backups.
- Never put secret values in browser storage, API responses, logs, Telegram,
  GitHub, or SQLite.
- The API token is separately configured as `ALOHABOT_API_TOKEN`; an empty
  value fails closed.
- No order placement, cancellation, deployment, transfer, deposit, or
  withdrawal is exposed by the read-only adapter.
- The installer has not been run; no server or firewall state has been changed.

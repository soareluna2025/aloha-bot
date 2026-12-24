# Laganenze private Polymarket authentication

This integration adds read-only authenticated CLOB access to the existing Stockholm production application.

## Scope

- MetaMask signs a short-lived EIP-712 CLOB challenge in the browser.
- The private key used by MetaMask for this short-lived signature is never sent to Aloha-Bot. The separate owner signer credential for the SDK is handled independently and, when provisioned, is delivered only through encrypted systemd credentials.
- The server exchanges the signature for CLOB API credentials.
- API credentials are encrypted at rest with AES-256-GCM.
- The AES key is supplied to the service as a systemd encrypted credential.
- The private sync reads collateral balance, open orders, and trades only.
- It does not place orders, cancel orders, deploy wallets, transfer funds, or change PAPER behavior.

The account identity is the existing Laganenze Deposit Wallet and its owner signer EOA. The configured wallet type is DEPOSIT_WALLET with signature_type=3; the previous POLY_PROXY/signature_type=1 classification is obsolete.

## Server setup

1. Run \`scripts/setup-polymarket-auth-encryption-key.sh\` as root.
2. **Save the 64-character recovery key printed by the script in a password manager or secure offline backup.** It encrypts the stored Polymarket API credentials. Keep it available for recovery; do not paste it into ChatGPT, Telegram, GitHub, or a command transcript.
3. Run \`scripts/install-laganenze-private-auth-stockholm.sh\` as root.

The setup script does not restart the service. The installer backs up the current commit, systemd drop-in, and SQLite database before fast-forwarding.

## User authorization

Until the SDK identity check succeeds on the Stockholm server, keep the current MetaMask bootstrap available. Open the dashboard with MetaMask, select the configured signer EOA, choose **Conectează cu MetaMask**, and approve the EIP-712 signature. This obtains the saved CLOB credentials; it is an authentication attestation, not a transaction. The MetaMask flow must not be removed before the protected SDK identity check succeeds.

## Verification

- \`GET /api/v1/polymarket/account/status\` exposes combined public and private account state.
- Private sync status must report \`connected\`.
- The dashboard must show balance, available collateral, open orders, and trades.
- Real order execution remains disabled.


## Current transition boundary (16 December 2026)

- The API now requires server-side `ALOHABOT_API_TOKEN`; missing configuration fails closed.
- The SDK adapter uses `polymarket-owner-private-key` as a systemd credential and reuses the saved encrypted CLOB credentials via SDK `credentials=`.
- The adapter preflights the relayer `/deployed?address=...&type=WALLET` endpoint and refuses to call `AsyncSecureClient.create()` unless `deployed` is exactly true.
- The owner key has not been provisioned, the installer has not been run, and the live server SDK check remains pending. MetaMask bootstrap remains enabled.

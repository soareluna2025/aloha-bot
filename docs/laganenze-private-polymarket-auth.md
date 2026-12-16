# Laganenze private Polymarket authentication

This integration adds read-only authenticated CLOB access to the existing Stockholm production application.

## Scope

- MetaMask signs a short-lived EIP-712 CLOB challenge in the browser.
- The private key never leaves MetaMask and is never sent to Aloha-Bot.
- The server exchanges the signature for CLOB API credentials.
- API credentials are encrypted at rest with AES-256-GCM.
- The AES key is supplied to the service as a systemd encrypted credential.
- The private sync reads collateral balance, open orders, and trades only.
- It does not place orders, cancel orders, transfer funds, or change PAPER/Session Key behavior.

The account identity is the Laganenze profile proxy wallet and its configured signer EOA. The current integration uses CLOB signature type 1 (POLY_PROXY), which must match the account's Magic/email proxy-wallet arrangement.

## Server setup

1. Run \`scripts/setup-polymarket-auth-encryption-key.sh\` as root.
2. **Save the 64-character recovery key printed by the script in a password manager or secure offline backup.** It encrypts the stored Polymarket API credentials. Keep it available for recovery; do not paste it into ChatGPT, Telegram, GitHub, or a command transcript.
3. Run \`scripts/install-laganenze-private-auth-stockholm.sh\` as root.

The setup script does not restart the service. The installer backs up the current commit, systemd drop-in, and SQLite database before fast-forwarding.

## User authorization

Open the Aloha-Bot dashboard in a browser with MetaMask installed and select the configured signer EOA. In the Polymarket account card, choose **Conectează cu MetaMask** and approve the EIP-712 signature. This signature is an authentication attestation, not a transaction and does not transfer funds.

## Verification

- \`GET /api/v1/polymarket/account/status\` exposes combined public and private account state.
- Private sync status must report \`connected\`.
- The dashboard must show balance, available collateral, open orders, and trades.
- Real order execution remains disabled.

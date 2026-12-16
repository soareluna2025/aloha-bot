# Polymarket private account authorization

## Account model

- The MetaMask EOA is the L1 signer: `0xC9a322421D9107986A6Da226214D4e541ED9741C`.
- The Polymarket profile wallet is the funder/proxy wallet: `0xe3de7d713fac453f61ff4cd6a82292d17ff33aca`.
- The profile is a legacy Magic/email `POLY_PROXY` account; CLOB balance reads use signature type `1`.
- Never treat the profile proxy address as a deposit address.
- L1 MetaMask authorization derives CLOB API credentials. L2 HMAC credentials are used only for read-only balance, open-order and trade reads in this integration.

## Server encryption key provisioning

Before installing the updated `deploy/aloha-bot.service`, create the encrypted systemd credential on the target server:

```bash
bash scripts/setup-polymarket-auth-encryption-key.sh
```

Run it as root. It creates `/etc/credstore.encrypted/aloha-bot-polymarket-auth-key` and prints a one-time 64-character recovery key.

**Save that recovery key immediately** in a password manager and a secure offline backup. It encrypts the locally stored Polymarket CLOB API credentials. Do not send it to ChatGPT, Telegram, GitHub, or include it in logs. The key must remain available for recovery. If it is lost after CLOB credentials have been stored, those encrypted credentials cannot be decrypted; reauthorization with MetaMask is then required.

The script refuses to overwrite an existing credential and does not restart the service. Provision the key before installing/restarting the service unit, because systemd will fail to start the service if its declared encrypted credential is missing.

The service exposes the key only through systemd's `CREDENTIALS_DIRECTORY`. The application stores API credentials as AES-GCM ciphertext under `/var/lib/aloha-bot/polymarket-auth.enc` with restrictive file permissions. No plaintext API credential or wallet private key is written to the repository.

## Read-only scope

- Private CLOB reads: collateral balance/allowances, paginated open orders and paginated account trades.
- Available collateral is calculated as the CLOB balance less the unfilled remainder of BUY orders. If any BUY order is missing required price/size data, available collateral remains unknown rather than being guessed.
- Public Data API reads remain keyed by the profile proxy wallet: positions, activity, trades, PnL history, portfolio value and profile stats.
- Order placement, cancellation and fund transfers remain disabled.

## Validation sequence

1. Verify the UI assets and account status rendering.
2. Verify backend unit tests and SDK/public API smoke tests.
3. Provision the encrypted systemd credential on the target host.
4. Install the feature branch only after reviewing the deployment diff.
5. Restart only with explicit operator approval.
6. Authorize from MetaMask using the configured signer EOA.
7. Verify private CLOB balance, allowances, open orders and trades independently; compare public Data API wallet history against the profile proxy wallet.

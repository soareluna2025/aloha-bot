# Polymarket credentials: systemd Secret Vault foundation

## Scope

This module establishes the backend read boundary for the one long-lived secret the bot needs after owner authorization: its CLOB-scoped Session Key private key. It does not create, import, derive, or authorize any Polymarket key. It performs no network calls, signatures, wallet operations, transfers, or orders.

## Least-privilege storage model

The production bot should retain only:
- `polymarket-session-key`: the private key for a separate EOA Session Key, authorized by the Deposit Wallet owner for the CLOB venue only.

The SDK can derive the Session Key's CLOB API credentials at runtime. We therefore do not retain owner CLOB API credentials or the derived Session Key CLOB key/secret/passphrase as separate long-lived secrets.

The following must remain outside the production bot:
- Deposit Wallet owner's primary private key.
- Relayer API key or Builder API credentials used for owner authorization/revocation.
- Any seed phrase, recovery phrase, or wallet export.

The Relayer/Builder credential is needed for the owner-authorized session-key authorization/revocation operation, but is not needed for routine Session Key trading after authorization. The bot must not receive the owner's key or owner-only relayer credentials.

## Storage mechanics

Use systemd's encrypted credential store on the Stockholm host:
- Keep encrypted credential blobs outside the repository, under /etc/credstore.encrypted/.
- Protect encrypted blobs and the systemd host key using root-only filesystem permissions and the host backup policy.
- Deliver only `polymarket-session-key` to aloha-bot-api.service with LoadCredentialEncrypted=.
- systemd exposes decrypted runtime copies to the service through CREDENTIALS_DIRECTORY.
- The application reads only the allow-listed name in backend/app/polymarket_secret_store.py.
- The status API exposes presence booleans only, never values, paths, fingerprints, or partial secret strings.

## Operational invariants

- Never commit plaintext secrets, encrypted blobs, host keys, or credential backups to GitHub.
- Never put secret values in .env, browser storage, frontend assets, API responses, logs, Telegram messages, or SQLite.
- Do not use environment-variable fallbacks for Polymarket secrets.
- Do not expose a write endpoint to upload or replace credentials.
- No secret is created by this milestone. Missing credentials remain missing.
- CLOB API credentials derived from the Session Key remain in process memory unless a later reviewed design proves persistence is necessary.
- Owner private key and Relayer/Builder credentials are not provisioned on the production bot.
- The Session Key is scoped to CLOB only. No Combos scope, ALL scope, deposit, withdrawal, transfer, or owner-management capability is granted.
- A Session Key cannot withdraw funds from the Deposit Wallet.
- Root on the host can still access host-managed secrets; this prevents accidental application/frontend/repository exposure, not a malicious root administrator.

## Future owner authorization

Official SDK authorization requires the Deposit Wallet owner to sign the Session Key grant and a Relayer or Builder API credential to submit it. This owner operation must happen outside the production bot. The owner's primary private key must never be copied to Stockholm or pasted into chat/Termius. The separate Session Key address and CLOB-only scope must be reviewed before the owner signs.

## Future host provisioning

Only after review and merge, provision the Stockholm host in a separate approved operation:
1. Confirm systemd supports LoadCredentialEncrypted= and systemd-creds encrypt.
2. Confirm the recovery/backup plan for the systemd host key; the host disk is not encrypted, so this is not protection against full-disk theft or root compromise.
3. Create root-owned /etc/credstore.encrypted with mode 0700.
4. Encrypt only the Session Key private key from a protected interactive input path; never pass it as a shell argument or echo it.
5. Add one explicit LoadCredentialEncrypted= entry in a systemd drop-in for aloha-bot-api.service.
6. Validate the drop-in and credential directory before restarting the service.
7. Verify presence-only status; never print credential contents.

No server changes or service restart are part of this repository milestone.

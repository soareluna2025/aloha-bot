# Polymarket credentials: systemd Secret Vault foundation

## Scope

This module establishes the backend read boundary for secrets delivered by systemd credentials. It does not create, import, derive, or authorize any Polymarket key. It performs no network calls, signatures, wallet operations, transfers, or orders.

## Storage model

Use systemd's encrypted credential store on the Stockholm host:
- Keep encrypted credential blobs outside the repository, under /etc/credstore.encrypted/.
- Protect encrypted blobs and the systemd host key using root-only filesystem permissions and the host backup policy.
- Deliver credentials to aloha-bot-api.service with LoadCredentialEncrypted=.
- systemd exposes decrypted runtime copies to the service through CREDENTIALS_DIRECTORY.
- The application reads only the allow-listed names in backend/app/polymarket_secret_store.py.
- The status API exposes presence booleans only, never values, paths, fingerprints, or partial secret strings.

Allow-listed names:
- polymarket-relayer-api-key
- polymarket-clob-api-key
- polymarket-clob-api-secret
- polymarket-clob-api-passphrase
- polymarket-session-key

## Operational invariants

- Never commit plaintext secrets, encrypted blobs, host keys, or credential backups to GitHub.
- Never put secret values in .env, browser storage, frontend assets, API responses, logs, Telegram messages, or SQLite.
- Do not use environment-variable fallbacks for Polymarket secrets.
- Do not expose a write endpoint to upload or replace credentials.
- No secret is created by this milestone. Missing credentials remain missing.
- Relayer credentials are not CLOB credentials and do not by themselves authorize CLOB order placement.
- A Relayer key is not a withdrawal/deposit permission switch. Transfer and withdrawal operations remain absent from the bot capability layer.
- Root on the host can still access host-managed secrets; this prevents accidental application/frontend/repository exposure, not a malicious root administrator.

## Future host provisioning

Only after review and merge, provision the Stockholm host in a separate approved operation:
1. Confirm systemd supports LoadCredentialEncrypted= and systemd-creds encrypt.
2. Create root-owned /etc/credstore.encrypted with mode 0700.
3. Encrypt each secret from a protected interactive input path; never pass secret values as shell arguments or echo them.
4. Add explicit LoadCredentialEncrypted= entries in a systemd drop-in for aloha-bot-api.service.
5. Validate the drop-in and credential directory before restarting the service.
6. Verify presence-only status; never print credential contents.

No server changes or service restart are part of this repository milestone.

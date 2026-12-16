#!/usr/bin/env bash
set -euo pipefail

CREDENTIAL_NAME="polymarket-auth-encryption-key"
CREDENTIAL_DIR="/etc/credstore.encrypted"
CREDENTIAL_FILE="${CREDENTIAL_DIR}/aloha-bot-polymarket-auth-production-key"

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run this script as root." >&2
  exit 1
fi
if ! command -v systemd-creds >/dev/null 2>&1; then
  echo "systemd-creds is required; no plaintext fallback will be created." >&2
  exit 1
fi
if ! command -v openssl >/dev/null 2>&1; then
  echo "openssl is required." >&2
  exit 1
fi
if [[ -e "${CREDENTIAL_FILE}" ]]; then
  echo "Refusing to overwrite the existing encrypted credential: ${CREDENTIAL_FILE}" >&2
  exit 1
fi

install -d -o root -g root -m 0700 "${CREDENTIAL_DIR}"
umask 077
temporary_key="$(mktemp /run/aloha-bot-polymarket-auth-key.XXXXXX)"
cleanup() {
  if command -v shred >/dev/null 2>&1; then
    shred -u "${temporary_key}" 2>/dev/null || rm -f "${temporary_key}"
  else
    rm -f "${temporary_key}"
  fi
}
trap cleanup EXIT

openssl rand -hex 32 > "${temporary_key}"
chmod 0600 "${temporary_key}"
systemd-creds encrypt --name="${CREDENTIAL_NAME}" "${temporary_key}" "${CREDENTIAL_FILE}"
chown root:root "${CREDENTIAL_FILE}"
chmod 0600 "${CREDENTIAL_FILE}"

cat <<'NOTICE'
Encrypted systemd credential created.

IMPORTANT — SAVE THE RECOVERY KEY NOW
The 64-character key below encrypts the Polymarket CLOB API credentials stored by
Aloha-Bot. Save it in your password manager or another secure offline backup.
Do not paste it into ChatGPT, Telegram, GitHub, or a command transcript.
Keep it available for recovery. Losing it makes the locally stored encrypted
CLOB credentials unreadable; you would then need to authorize again with MetaMask.

RECOVERY KEY:
NOTICE
cat "${temporary_key}"
echo
echo
echo "Credential file: ${CREDENTIAL_FILE}"
echo "Credential name: ${CREDENTIAL_NAME}"
echo "No service restart was performed."

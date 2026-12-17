#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
if [[ "${EUID}" -ne 0 ]]; then echo "Rulează cu sudo/root." >&2; exit 1; fi
APP_USER="alohabot"
SERVICE="aloha-bot-api.service"
ENV_DIR="/etc/aloha-bot"
ENV_FILE="${ENV_DIR}/dashboard-auth.env"
DROPIN_DIR="/etc/systemd/system/${SERVICE}.d"
DROPIN="${DROPIN_DIR}/20-dashboard-auth.conf"
command -v python3 >/dev/null
command -v systemctl >/dev/null
install -d -o root -g root -m 0700 "${ENV_DIR}"
install -d -o root -g root -m 0755 "${DROPIN_DIR}"
read -r -s -p "Alege parola dashboard (minimum 14 caractere): " PASSWORD; echo
read -r -s -p "Confirmă parola: " CONFIRM; echo
if [[ "${PASSWORD}" != "${CONFIRM}" || ${#PASSWORD} -lt 14 ]]; then
  unset PASSWORD CONFIRM
  echo "Parolele nu coincid sau sunt prea scurte." >&2
  exit 1
fi
HASH="$(PASSWORD="${PASSWORD}" python3 - <<'PY'
import hashlib, os, secrets
password = os.environ["PASSWORD"].encode()
salt = secrets.token_bytes(16)
digest = hashlib.pbkdf2_hmac("sha256", password, salt, 600000)
print("pbkdf2_sha256$600000$%s$%s" % (salt.hex(), digest.hex()))
PY
)"
unset PASSWORD CONFIRM
TMP="$(mktemp "${ENV_DIR}/.dashboard-auth.XXXXXX")"
printf 'ALOHABOT_DASHBOARD_PASSWORD_HASH=%s\n' "${HASH}" > "${TMP}"
chown root:root "${TMP}"
chmod 0600 "${TMP}"
mv -f "${TMP}" "${ENV_FILE}"
cat > "${DROPIN}" <<EOF
[Service]
EnvironmentFile=${ENV_FILE}
EOF
chown root:root "${DROPIN}"
chmod 0644 "${DROPIN}"
systemctl daemon-reload
systemctl restart "${SERVICE}"
if ! systemctl is-active --quiet "${SERVICE}"; then
  echo "Serviciul nu a pornit. Verifică journalctl -u ${SERVICE}." >&2
  exit 1
fi
echo "Parola dashboard a fost configurată. Hash-ul este protejat în ${ENV_FILE}."
echo "Sesiunea persistă 30 de zile; LIVE nu a fost pornit sau modificat."

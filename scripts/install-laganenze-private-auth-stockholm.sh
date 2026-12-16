#!/usr/bin/env bash
set -Eeuo pipefail

APP_DIR="/home/alohabot/aloha-bot"
APP_USER="alohabot"
SOURCE_BRANCH="fix/stockholm-telegram-20261215"
INTEGRATION_BRANCH="fix/laganenze-private-auth-on-stockholm-20261216"
SERVICE="aloha-bot-api.service"
DB_FILE="/var/lib/aloha-bot/aloha-bot.sqlite3"
CREDENTIAL="/etc/credstore.encrypted/aloha-bot-polymarket-auth-production-key"
DROPIN_DIR="/etc/systemd/system/${SERVICE}.d"
DROPIN="${DROPIN_DIR}/20-polymarket-auth.conf"

if [[ "${EUID}" -ne 0 ]]; then
  echo "Rulează cu sudo/root: bash scripts/install-laganenze-private-auth-stockholm.sh" >&2
  exit 1
fi
[[ -d "${APP_DIR}/.git" ]] || { echo "Repository lipsă: ${APP_DIR}" >&2; exit 1; }
[[ -f "${CREDENTIAL}" ]] || {
  echo "Lipsește credentialul criptat. Rulează mai întâi scripts/setup-polymarket-auth-encryption-key.sh." >&2
  exit 1
}

run_git() { runuser -u "${APP_USER}" -- git -C "${APP_DIR}" "$@"; }
CURRENT_BRANCH="$(run_git branch --show-current)"
if [[ "${CURRENT_BRANCH}" != "${SOURCE_BRANCH}" ]]; then
  echo "Branch neașteptat: ${CURRENT_BRANCH}; instalarea cere ${SOURCE_BRANCH}." >&2
  exit 1
fi
if [[ -n "$(run_git status --porcelain)" ]]; then
  echo "Worktree-ul Aloha-Bot nu este curat; nu ating modificările existente." >&2
  exit 1
fi

OLD_SHA="$(run_git rev-parse HEAD)"
DEPLOY_STARTED=0
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_DIR="/var/backups/aloha-bot-polymarket-auth-${STAMP}"
install -d -o root -g root -m 0700 "${BACKUP_DIR}"
printf '%s\n' "${OLD_SHA}" > "${BACKUP_DIR}/previous-commit.txt"
if [[ -f "${DROPIN}" ]]; then
  cp -a "${DROPIN}" "${BACKUP_DIR}/previous-dropin.conf"
else
  touch "${BACKUP_DIR}/dropin-did-not-exist"
fi
if [[ -f "${DB_FILE}" ]]; then
  python3 - "${DB_FILE}" "${BACKUP_DIR}/aloha-bot.sqlite3" <<'PY'
import sqlite3, sys
src = sqlite3.connect("file:" + sys.argv[1] + "?mode=ro", uri=True)
dst = sqlite3.connect(sys.argv[2])
src.backup(dst)
dst.close()
src.close()
PY
  chmod 0600 "${BACKUP_DIR}/aloha-bot.sqlite3"
fi

rollback() {
  code=$?
  if [[ "${code}" -ne 0 && "${DEPLOY_STARTED}" -eq 1 ]]; then
    echo "Instalarea a eșuat; revin la commitul ${OLD_SHA}." >&2
    run_git reset --hard "${OLD_SHA}" || true
    if [[ -f "${BACKUP_DIR}/previous-dropin.conf" ]]; then
      install -D -o root -g root -m 0644 "${BACKUP_DIR}/previous-dropin.conf" "${DROPIN}"
    elif [[ -f "${BACKUP_DIR}/dropin-did-not-exist" ]]; then
      rm -f "${DROPIN}"
    fi
    systemctl daemon-reload || true
    systemctl restart "${SERVICE}" || true
    echo "Backup: ${BACKUP_DIR}" >&2
  fi
}
trap rollback EXIT

ensure_dashboard_port_private() {
  command -v ufw >/dev/null 2>&1 || {
    echo "UFW lipsește; nu pot garanta închiderea portului HTTP 8080 public." >&2
    return 1
  }
  ufw status | grep -q '^Status: active "refs/heads/${SOURCE_BRANCH}:refs/remotes/origin/${SOURCE_BRANCH}"
run_git fetch origin "refs/heads/${INTEGRATION_BRANCH}:refs/remotes/origin/${INTEGRATION_BRANCH}"
run_git merge-base --is-ancestor "origin/${INTEGRATION_BRANCH}" "origin/${SOURCE_BRANCH}" || {
  echo "Integrarea privată nu este încă inclusă în ramura de producție; oprire fără schimbări." >&2
  exit 1
}
run_git merge-base --is-ancestor "${OLD_SHA}" "origin/${SOURCE_BRANCH}" || {
  echo "Producția remote nu include commitul local curent; oprire fără schimbări." >&2
  exit 1
}
run_git merge --ff-only "origin/${SOURCE_BRANCH}"
DEPLOY_STARTED=1
ensure_dashboard_port_private

runuser -u "${APP_USER}" -- "${APP_DIR}/.venv/bin/pip" install -r "${APP_DIR}/backend/requirements.txt"

install -d -o root -g root -m 0755 "${DROPIN_DIR}"
cat > "${DROPIN}" <<'EOF'
[Service]
LoadCredentialEncrypted=polymarket-auth-encryption-key:/etc/credstore.encrypted/aloha-bot-polymarket-auth-production-key
EOF
chown root:root "${DROPIN}"
chmod 0644 "${DROPIN}"
systemctl daemon-reload
systemctl restart "${SERVICE}"

healthy=0
for attempt in $(seq 1 15); do
  account_status_code="$(curl -sS --max-time 5 -o /dev/null -w '%{http_code}' http://100.119.133.60:8081/api/v1/polymarket/account/status || true)"
  if curl -fsS --max-time 5 http://100.119.133.60:8081/health >/dev/null &&
     [[ "${account_status_code}" == "401" || "${account_status_code}" == "503" ]]; then
    healthy=1
    break
  fi
  sleep 2
done
[[ "${healthy}" -eq 1 ]] || { echo "Health/API check failed after restart." >&2; exit 1; }

trap - EXIT
echo "INSTALARE REUȘITĂ"
echo "Commit: $(run_git rev-parse --short HEAD)"
echo "Backup: ${BACKUP_DIR}"
echo "API: http://100.119.133.60:8081/api/v1/polymarket/account/status"
 || {
    echo "UFW nu este activ; instalarea se oprește fără a expune dashboard-ul." >&2
    return 1
  }
  ip link show tailscale0 >/dev/null 2>&1 || {
    echo "Interfața tailscale0 lipsește; nu pot păstra accesul privat pe 8080." >&2
    return 1
  }
  local rules
  rules="$(ufw status)"
  if ! grep -Fq '8080/tcp on tailscale0' <<<"${rules}"; then
    ufw insert 1 allow in on tailscale0 to any port 8080 proto tcp
  fi
  rules="$(ufw status)"
  if ! grep -Eq '^8080/tcp[[:space:]]+DENY IN' <<<"${rules}"; then
    ufw insert 2 deny 8080/tcp
  fi
  echo "Reguli firewall pentru 8080:"
  ufw status
}

run_git fetch origin "refs/heads/${SOURCE_BRANCH}:refs/remotes/origin/${SOURCE_BRANCH}"
run_git fetch origin "refs/heads/${INTEGRATION_BRANCH}:refs/remotes/origin/${INTEGRATION_BRANCH}"
run_git merge-base --is-ancestor "origin/${INTEGRATION_BRANCH}" "origin/${SOURCE_BRANCH}" || {
  echo "Integrarea privată nu este încă inclusă în ramura de producție; oprire fără schimbări." >&2
  exit 1
}
run_git merge-base --is-ancestor "${OLD_SHA}" "origin/${SOURCE_BRANCH}" || {
  echo "Producția remote nu include commitul local curent; oprire fără schimbări." >&2
  exit 1
}
run_git merge --ff-only "origin/${SOURCE_BRANCH}"
DEPLOY_STARTED=1

runuser -u "${APP_USER}" -- "${APP_DIR}/.venv/bin/pip" install -r "${APP_DIR}/backend/requirements.txt"

install -d -o root -g root -m 0755 "${DROPIN_DIR}"
cat > "${DROPIN}" <<'EOF'
[Service]
LoadCredentialEncrypted=polymarket-auth-encryption-key:/etc/credstore.encrypted/aloha-bot-polymarket-auth-production-key
EOF
chown root:root "${DROPIN}"
chmod 0644 "${DROPIN}"
systemctl daemon-reload
systemctl restart "${SERVICE}"

healthy=0
for attempt in $(seq 1 15); do
  if curl -fsS --max-time 5 http://100.119.133.60:8081/health >/dev/null &&
     curl -fsS --max-time 5 http://100.119.133.60:8081/api/v1/polymarket/account/status >/dev/null; then
    healthy=1
    break
  fi
  sleep 2
done
[[ "${healthy}" -eq 1 ]] || { echo "Health/API check failed after restart." >&2; exit 1; }

trap - EXIT
echo "INSTALARE REUȘITĂ"
echo "Commit: $(run_git rev-parse --short HEAD)"
echo "Backup: ${BACKUP_DIR}"
echo "API: http://100.119.133.60:8081/api/v1/polymarket/account/status"

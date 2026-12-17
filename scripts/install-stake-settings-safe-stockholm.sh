#!/usr/bin/env bash
set -Eeuo pipefail

APP_DIR="/home/alohabot/aloha-bot"
APP_USER="alohabot"
PRODUCTION_BRANCH="fix/stockholm-telegram-20261215"
TARGET_BRANCH="feat/real-trading-deposit-wallet"
MINIMUM_COMMIT="140a8b20c20934960c3ae4c3d61b4ad54e8fd345"
SERVICE="aloha-bot-api.service"
DB_FILE="/var/lib/aloha-bot/aloha-bot.sqlite3"
ENV_FILE="/etc/aloha-bot/aloha-bot.env"
UNIT_FILE="/etc/systemd/system/${SERVICE}"
DROPIN_DIR="/etc/systemd/system/${SERVICE}.d"
CREDENTIAL_DIR="/etc/credstore.encrypted"
HEALTH_BASE="http://100.119.133.60:8081"
EXPECTED_TARGET_SHA="${1:-}"

if [[ ! "${EXPECTED_TARGET_SHA}" =~ ^[0-9a-f]{40}$ ]]; then
  echo "Utilizare: bash scripts/install-stake-settings-safe-stockholm.sh <SHA-40-caractere-auditata>" >&2
  exit 1
fi

if [[ "${EUID}" -ne 0 ]]; then
  echo "Rulează cu sudo/root: bash scripts/install-stake-settings-safe-stockholm.sh" >&2
  exit 1
fi

for command in git runuser python3 systemctl curl sha256sum; do
  command -v "${command}" >/dev/null 2>&1 || {
    echo "Comandă necesară indisponibilă: ${command}" >&2
    exit 1
  }
done

[[ -d "${APP_DIR}/.git" ]] || { echo "Repository lipsă: ${APP_DIR}" >&2; exit 1; }
[[ -x "${APP_DIR}/.venv/bin/python" ]] || { echo "Mediul Python existent lipsește." >&2; exit 1; }
[[ -f "${DB_FILE}" ]] || { echo "Baza SQLite lipsește: ${DB_FILE}" >&2; exit 1; }
[[ -f "${ENV_FILE}" ]] || { echo "Fișierul de configurare existent lipsește: ${ENV_FILE}" >&2; exit 1; }
[[ -f "${UNIT_FILE}" ]] || { echo "Unitatea systemd existentă lipsește: ${UNIT_FILE}" >&2; exit 1; }
id "${APP_USER}" >/dev/null 2>&1 || { echo "Utilizatorul aplicației lipsește: ${APP_USER}" >&2; exit 1; }

run_git() {
  runuser -u "${APP_USER}" -- git -C "${APP_DIR}" "$@"
}

CURRENT_BRANCH="$(run_git branch --show-current)"
if [[ "${CURRENT_BRANCH}" != "${PRODUCTION_BRANCH}" ]]; then
  echo "Branch local neașteptat: ${CURRENT_BRANCH}; instalarea sigură cere ${PRODUCTION_BRANCH}." >&2
  exit 1
fi
if [[ -n "$(run_git status --porcelain)" ]]; then
  echo "Worktree-ul de producție nu este curat; nu ating modificările existente." >&2
  exit 1
fi

OLD_SHA="$(run_git rev-parse HEAD)"
DB_OWNER="$(stat -c '%u:%g' "${DB_FILE}")"
DB_MODE="$(stat -c '%a' "${DB_FILE}")"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_DIR="/var/backups/aloha-bot-safe-install-${STAMP}"
install -d -o root -g root -m 0700 "${BACKUP_DIR}"
printf '%s\n' "${OLD_SHA}" > "${BACKUP_DIR}/previous-commit.txt"
printf '%s\n' "${DB_OWNER}" > "${BACKUP_DIR}/database-owner.txt"
printf '%s\n' "${DB_MODE}" > "${BACKUP_DIR}/database-mode.txt"

preserve_manifest() {
  local output="$1"
  {
    for path in "${ENV_FILE}" "${UNIT_FILE}"; do
      if [[ -f "${path}" ]]; then sha256sum "${path}"; else printf 'MISSING %s\n' "${path}"; fi
    done
    if [[ -d "${DROPIN_DIR}" ]]; then
      find "${DROPIN_DIR}" -maxdepth 1 -type f -print0 | sort -z | xargs -0 -r sha256sum
    fi
    if [[ -d "${CREDENTIAL_DIR}" ]]; then
      find "${CREDENTIAL_DIR}" -maxdepth 1 -type f -name 'aloha-bot-*' -print0 | sort -z | xargs -0 -r sha256sum
    fi
  } > "${output}"
}

preserve_manifest "${BACKUP_DIR}/protected-files.before.sha256"

python3 - "${DB_FILE}" "${BACKUP_DIR}/aloha-bot.sqlite3" <<'PY'
import sqlite3, sys
source = sqlite3.connect("file:" + sys.argv[1] + "?mode=ro", uri=True)
target = sqlite3.connect(sys.argv[2])
try:
    source.backup(target)
finally:
    target.close()
    source.close()
check = sqlite3.connect("file:" + sys.argv[2] + "?mode=ro", uri=True)
try:
    result = check.execute("PRAGMA integrity_check").fetchone()[0]
    if result != "ok":
        raise SystemExit("SQLite backup integrity_check failed: " + str(result))
finally:
    check.close()
PY
chown root:root "${BACKUP_DIR}/aloha-bot.sqlite3"
chmod 0600 "${BACKUP_DIR}/aloha-bot.sqlite3"

DEPLOY_STARTED=0
rollback() {
  code=$?
  trap - EXIT
  if [[ "${code}" -ne 0 && "${DEPLOY_STARTED}" -eq 1 ]]; then
    echo "Instalarea a eșuat; restaurez codul anterior. Baza de date activă este păstrată pentru a nu pierde operațiuni noi." >&2
    systemctl stop "${SERVICE}" || true
    run_git reset --hard "${OLD_SHA}" || true
    systemctl start "${SERVICE}" || true
    echo "Codul a fost restaurat; baza de date a fost păstrată pentru a nu pierde operațiuni noi." >&2
    echo "Backup SQLite pentru restaurare manuală dacă este necesar: ${BACKUP_DIR}/aloha-bot.sqlite3" >&2
  fi
  exit "${code}"
}
trap rollback EXIT

run_git fetch --no-tags origin "refs/heads/${TARGET_BRANCH}:refs/remotes/origin/${TARGET_BRANCH}"
TARGET_SHA="$(run_git rev-parse "origin/${TARGET_BRANCH}")"
if [[ "${TARGET_SHA}" != "${EXPECTED_TARGET_SHA}" ]]; then
  echo "Commitul remote (${TARGET_SHA}) diferă de SHA-ul auditat/aprobat (${EXPECTED_TARGET_SHA}); oprire." >&2
  exit 1
fi
run_git merge-base --is-ancestor "${MINIMUM_COMMIT}" "${TARGET_SHA}" || {
  echo "Branch-ul țintă nu conține commitul verificat ${MINIMUM_COMMIT}; oprire." >&2
  exit 1
}
run_git merge-base --is-ancestor "${OLD_SHA}" "${TARGET_SHA}" || {
  echo "Istoricul producției nu este strămoș al versiunii țintă; este necesară reconciliere manuală." >&2
  exit 1
}

DEPLOY_STARTED=1
run_git merge --ff-only "${TARGET_SHA}"

runuser -u "${APP_USER}" -- "${APP_DIR}/.venv/bin/python" -m compileall -q "${APP_DIR}/backend"

systemctl restart "${SERVICE}"

healthy=0
for attempt in $(seq 1 15); do
  health_code="$(curl -sS --max-time 5 -o /dev/null -w '%{http_code}' "${HEALTH_BASE}/health" || true)"
  settings_code="$(curl -sS --max-time 5 -o /dev/null -w '%{http_code}' "${HEALTH_BASE}/api/v1/bot/settings" || true)"
  if systemctl is-active --quiet "${SERVICE}" && [[ "${health_code}" == "200" ]] && [[ "${settings_code}" == "401" ]]; then
    healthy=1
    break
  fi
  sleep 2
done
[[ "${healthy}" -eq 1 ]] || { echo "Verificarea serviciului/API a eșuat după restart." >&2; exit 1; }

preserve_manifest "${BACKUP_DIR}/protected-files.after.sha256"
if ! diff -u "${BACKUP_DIR}/protected-files.before.sha256" "${BACKUP_DIR}/protected-files.after.sha256"; then
  echo "Un fișier de configurare/credential protejat s-a modificat; rollback." >&2
  exit 1
fi

trap - EXIT
echo "INSTALARE REUȘITĂ"
echo "Commit instalat: $(run_git rev-parse HEAD)"
echo "Serviciu: ${SERVICE} activ"
echo "Health: HTTP ${health_code}"
echo "Endpoint settings protejat: HTTP ${settings_code} fără token"
echo "Configurație, drop-in-uri systemd și credentiale: nemodificate"
echo "Backup root-only: ${BACKUP_DIR}"
echo "Notă: START rămâne blocat până la implementarea și validarea motorului LIVE."

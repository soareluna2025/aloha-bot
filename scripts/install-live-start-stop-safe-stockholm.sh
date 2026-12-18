#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

APP_DIR="/home/alohabot/aloha-bot"
APP_USER="alohabot"
PRODUCTION_BRANCH="fix/stockholm-telegram-20261215"
TARGET_BRANCH="feat/live-start-stop-immediate-20261218"
MINIMUM_COMMIT="73c21da97b9f6f912374f8453ac332e0c1277cf9"
EXPECTED_DB_SCHEMA_VERSION="10"
SERVICE="aloha-bot-api.service"
DB_FILE="/var/lib/aloha-bot/aloha-bot.sqlite3"
ENV_FILE="/etc/aloha-bot/aloha-bot.env"
UNIT_FILE="/etc/systemd/system/${SERVICE}"
DROPIN_DIR="/etc/systemd/system/${SERVICE}.d"
CREDENTIAL_DIR="/etc/credstore.encrypted"
HEALTH_BASE="http://100.119.133.60:8081"
EXPECTED_TARGET_SHA="${1:-}"

if [[ ! "${EXPECTED_TARGET_SHA}" =~ ^[0-9a-f]{40}$ ]]; then
  echo "Utilizare: bash scripts/install-live-start-stop-safe-stockholm.sh <SHA-40-caractere-auditata>" >&2
  exit 1
fi

if [[ "${EUID}" -ne 0 ]]; then
  echo "Rulează cu sudo/root: bash scripts/install-live-start-stop-safe-stockholm.sh" >&2
  exit 1
fi

for command in git runuser python3 systemctl curl sha256sum stat diff find sort install chmod date seq cp; do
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
STAGED_FILES="$(run_git diff --cached --name-only)"
UNTRACKED_FILES="$(run_git ls-files --others --exclude-standard)"
MODIFIED_FILES="$(run_git diff --name-only)"
EXPECTED_MODIFIED_FILES="$(printf '%s\n' 'frontend/assets/js/app.js' 'frontend/index.html')"
if [[ -n "${STAGED_FILES}" || -n "${UNTRACKED_FILES}" || "${MODIFIED_FILES}" != "${EXPECTED_MODIFIED_FILES}" ]]; then
  echo "Modificări locale neașteptate. Sunt permise exclusiv app.js și index.html; nu ating alte fișiere." >&2
  printf 'Staged: %s\nUntracked: %s\nModified: %s\n' "${STAGED_FILES}" "${UNTRACKED_FILES}" "${MODIFIED_FILES}" >&2
  exit 1
fi

OLD_SHA="$(run_git rev-parse HEAD)"
DB_OWNER="$(stat -c '%u:%g' "${DB_FILE}")"
DB_MODE="$(stat -c '%a' "${DB_FILE}")"
APP_JS_MODE="$(stat -c '%a' "${APP_DIR}/frontend/assets/js/app.js")"
INDEX_MODE="$(stat -c '%a' "${APP_DIR}/frontend/index.html")"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_DIR="/var/backups/aloha-bot-safe-install-${STAMP}"
install -d -o root -g root -m 0700 "${BACKUP_DIR}"
chmod 0700 "${BACKUP_DIR}"
printf '%s\n' "${OLD_SHA}" > "${BACKUP_DIR}/previous-commit.txt"
printf '%s\n' "${DB_OWNER}" > "${BACKUP_DIR}/database-owner.txt"
printf '%s\n' "${DB_MODE}" > "${BACKUP_DIR}/database-mode.txt"
cp -a "${APP_DIR}/frontend/assets/js/app.js" "${BACKUP_DIR}/frontend-assets-js-app.js"
cp -a "${APP_DIR}/frontend/index.html" "${BACKUP_DIR}/frontend-index.html"
(cd "${APP_DIR}" && sha256sum frontend/assets/js/app.js frontend/index.html) > "${BACKUP_DIR}/local-frontend.before.sha256"
printf '%s\n' "${APP_JS_MODE}" > "${BACKUP_DIR}/app-js-mode.txt"
printf '%s\n' "${INDEX_MODE}" > "${BACKUP_DIR}/index-html-mode.txt"

preserve_manifest() {
  local output="$1"
  {
    for path in "${ENV_FILE}" "${UNIT_FILE}" "/etc/aloha-bot/dashboard-auth.env"; do
      if [[ -f "${path}" ]]; then
        sha256sum "${path}"
        stat -c 'MODE_OWNER %a %u:%g %n' "${path}"
      else
        printf 'MISSING %s\n' "${path}"
      fi
    done
    if [[ -d "${DROPIN_DIR}" ]]; then
      find "${DROPIN_DIR}" -maxdepth 1 -type f -print0 | sort -z | xargs -0 -r sha256sum
      find "${DROPIN_DIR}" -maxdepth 1 -type f -exec stat -c 'MODE_OWNER %a %u:%g %n' {} \; | sort
    fi
    if [[ -d "${CREDENTIAL_DIR}" ]]; then
      find "${CREDENTIAL_DIR}" -maxdepth 1 -type f -name 'aloha-bot-*' -print0 | sort -z | xargs -0 -r sha256sum
      find "${CREDENTIAL_DIR}" -maxdepth 1 -type f -name 'aloha-bot-*' -exec stat -c 'MODE_OWNER %a %u:%g %n' {} \; | sort
    fi
  } > "${output}"
}

preserve_manifest "${BACKUP_DIR}/protected-files.before.sha256"

LIVE_CONTROL_TABLE_BEFORE="$(python3 - "${DB_FILE}" <<'PY'
import sqlite3, sys
conn = sqlite3.connect("file:" + sys.argv[1] + "?mode=ro", uri=True)
try:
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='live_engine_control'"
    ).fetchone()
    if not exists:
        print("missing")
    else:
        row = conn.execute("SELECT state FROM live_engine_control WHERE id=1").fetchone()
        print(row[0] if row else "missing_row")
finally:
    conn.close()
PY
)"

python3 - "${DB_FILE}" "${BACKUP_DIR}/aloha-bot.sqlite3" "${BACKUP_DIR}/database-schema-version.txt" <<'PY'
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
    for pragma in ("integrity_check", "quick_check"):
        result = check.execute("PRAGMA " + pragma).fetchone()[0]
        if result != "ok":
            raise SystemExit("SQLite backup " + pragma + " failed: " + str(result))
    with open(sys.argv[3], "w", encoding="utf-8") as output:
        output.write(str(check.execute("PRAGMA user_version").fetchone()[0]) + "\n")
finally:
    check.close()
PY
chown root:root "${BACKUP_DIR}/aloha-bot.sqlite3" "${BACKUP_DIR}/database-schema-version.txt"
chmod 0600 "${BACKUP_DIR}/aloha-bot.sqlite3" "${BACKUP_DIR}/database-schema-version.txt"
BACKUP_SIZE="$(stat -c '%s' "${BACKUP_DIR}/aloha-bot.sqlite3")"
[[ "${BACKUP_SIZE}" -gt 0 ]] || { echo "Backup SQLite este gol." >&2; exit 1; }
sha256sum "${BACKUP_DIR}/aloha-bot.sqlite3" > "${BACKUP_DIR}/database-backup.sha256"
chmod 0600 "${BACKUP_DIR}/database-backup.sha256"
(cd "${BACKUP_DIR}" && sha256sum -c database-backup.sha256)
[[ "$(stat -c '%a' "${BACKUP_DIR}")" == "700" ]] || {
  echo "Directorul backup nu are permisiunea 0700." >&2; exit 1;
}
[[ "$(stat -c '%a' "${BACKUP_DIR}/aloha-bot.sqlite3")" == "600" ]] || {
  echo "Backup SQLite nu are permisiunea 0600." >&2; exit 1;
}

DEPLOY_STARTED=0
rollback() {
  code=$?
  trap - EXIT
  if [[ "${code}" -ne 0 && "${DEPLOY_STARTED}" -eq 1 ]]; then
    echo "Instalarea a eșuat; restaurez codul anterior. Baza de date activă este păstrată pentru a nu pierde operațiuni noi." >&2
    systemctl stop "${SERVICE}" || true
    run_git reset --hard "${OLD_SHA}" || true
    cp -a "${BACKUP_DIR}/frontend-assets-js-app.js" "${APP_DIR}/frontend/assets/js/app.js" || true
    cp -a "${BACKUP_DIR}/frontend-index.html" "${APP_DIR}/frontend/index.html" || true
    chmod "${APP_JS_MODE}" "${APP_DIR}/frontend/assets/js/app.js" || true
    chmod "${INDEX_MODE}" "${APP_DIR}/frontend/index.html" || true
    chmod 0644 "${APP_DIR}/frontend/assets/css/app.css" || true
    if [[ -f "${DB_FILE}" ]]; then
      chown "${DB_OWNER}" "${DB_FILE}" || true
      chmod "${DB_MODE}" "${DB_FILE}" || true
    fi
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
for path in frontend/assets/js/app.js frontend/index.html; do
  OLD_BLOB="$(run_git rev-parse "${OLD_SHA}:${path}")"
  TARGET_BLOB="$(run_git rev-parse "${TARGET_SHA}:${path}")"
  if [[ "${OLD_BLOB}" != "${TARGET_BLOB}" ]]; then
    echo "Versiunea țintă modifică fișierul local protejat ${path}; oprire." >&2
    exit 1
  fi
done

DEPLOY_STARTED=1
run_git merge --ff-only "${TARGET_SHA}"
chmod 0644 "${APP_DIR}/frontend/assets/css/app.css"
chmod "${APP_JS_MODE}" "${APP_DIR}/frontend/assets/js/app.js"
chmod "${INDEX_MODE}" "${APP_DIR}/frontend/index.html"
(cd "${APP_DIR}" && sha256sum -c "${BACKUP_DIR}/local-frontend.before.sha256")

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

DB_OWNER_AFTER="$(stat -c '%u:%g' "${DB_FILE}")"
DB_MODE_AFTER="$(stat -c '%a' "${DB_FILE}")"
[[ "${DB_OWNER_AFTER}" == "${DB_OWNER}" ]] || {
  echo "Proprietarul bazei SQLite s-a schimbat după instalare." >&2; exit 1;
}
[[ "${DB_MODE_AFTER}" == "${DB_MODE}" ]] || {
  echo "Permisiunile bazei SQLite s-au schimbat după instalare." >&2; exit 1;
}
read -r DB_SCHEMA_AFTER LIVE_CONTROL_STATE_AFTER < <(python3 - "${DB_FILE}" <<'PY'
import sqlite3, sys
conn = sqlite3.connect("file:" + sys.argv[1] + "?mode=ro", uri=True)
try:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='live_engine_control'"
    ).fetchone()
    if not exists:
        raise SystemExit("live_engine_control table is missing after migration")
    row = conn.execute("SELECT state FROM live_engine_control WHERE id=1").fetchone()
    if row is None:
        raise SystemExit("live_engine_control safety row is missing after migration")
    print(version, row[0])
finally:
    conn.close()
PY
)
[[ "${DB_SCHEMA_AFTER}" == "${EXPECTED_DB_SCHEMA_VERSION}" ]] || {
  echo "Versiune SQLite neașteptată: ${DB_SCHEMA_AFTER}; expected ${EXPECTED_DB_SCHEMA_VERSION}." >&2; exit 1;
}
case "${LIVE_CONTROL_STATE_AFTER}" in
  stopped|running|stopping|error) ;;
  *) echo "Stare LIVE invalidă după migrare: ${LIVE_CONTROL_STATE_AFTER}" >&2; exit 1 ;;
esac
if [[ "${LIVE_CONTROL_TABLE_BEFORE}" == "missing" && "${LIVE_CONTROL_STATE_AFTER}" != "stopped" ]]; then
  echo "Prima migrare LIVE nu a pornit în starea stopped; rollback." >&2; exit 1
fi
if [[ "${LIVE_CONTROL_TABLE_BEFORE}" != "missing" && "${LIVE_CONTROL_TABLE_BEFORE}" != "${LIVE_CONTROL_STATE_AFTER}" ]]; then
  echo "Starea LIVE persistentă s-a modificat neașteptat în timpul instalării; rollback." >&2; exit 1
fi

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
echo "Modificările locale frontend (app.js, index.html): păstrate integral"
echo "Backup root-only: ${BACKUP_DIR}"
echo "Backup SQLite: ${BACKUP_SIZE} bytes; SHA256 verificabil în database-backup.sha256"
echo "Schema SQLite: ${DB_SCHEMA_AFTER}; stare LIVE păstrată: ${LIVE_CONTROL_STATE_AFTER}"
echo "Instalatorul nu armează și nu modifică starea LIVE; o stare nouă este creată stopped."
frontend/assets/js/app.js\nfrontend/index.html'
if [[ -n "${STAGED_FILES}" || -n "${UNTRACKED_FILES}" || "${MODIFIED_FILES}" != "${EXPECTED_MODIFIED_FILES}" ]]; then
  echo "Modificări locale neașteptate. Sunt permise exclusiv app.js și index.html; nu ating alte fișiere." >&2
  printf 'Staged: %s\nUntracked: %s\nModified: %s\n' "${STAGED_FILES}" "${UNTRACKED_FILES}" "${MODIFIED_FILES}" >&2
  exit 1
fi

OLD_SHA="$(run_git rev-parse HEAD)"
DB_OWNER="$(stat -c '%u:%g' "${DB_FILE}")"
DB_MODE="$(stat -c '%a' "${DB_FILE}")"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_DIR="/var/backups/aloha-bot-safe-install-${STAMP}"
install -d -o root -g root -m 0700 "${BACKUP_DIR}"
chmod 0700 "${BACKUP_DIR}"
printf '%s\n' "${OLD_SHA}" > "${BACKUP_DIR}/previous-commit.txt"
printf '%s\n' "${DB_OWNER}" > "${BACKUP_DIR}/database-owner.txt"
printf '%s\n' "${DB_MODE}" > "${BACKUP_DIR}/database-mode.txt"

preserve_manifest() {
  local output="$1"
  {
    for path in "${ENV_FILE}" "${UNIT_FILE}" "/etc/aloha-bot/dashboard-auth.env"; do
      if [[ -f "${path}" ]]; then
        sha256sum "${path}"
        stat -c 'MODE_OWNER %a %u:%g %n' "${path}"
      else
        printf 'MISSING %s\n' "${path}"
      fi
    done
    if [[ -d "${DROPIN_DIR}" ]]; then
      find "${DROPIN_DIR}" -maxdepth 1 -type f -print0 | sort -z | xargs -0 -r sha256sum
      find "${DROPIN_DIR}" -maxdepth 1 -type f -exec stat -c 'MODE_OWNER %a %u:%g %n' {} \; | sort
    fi
    if [[ -d "${CREDENTIAL_DIR}" ]]; then
      find "${CREDENTIAL_DIR}" -maxdepth 1 -type f -name 'aloha-bot-*' -print0 | sort -z | xargs -0 -r sha256sum
      find "${CREDENTIAL_DIR}" -maxdepth 1 -type f -name 'aloha-bot-*' -exec stat -c 'MODE_OWNER %a %u:%g %n' {} \; | sort
    fi
  } > "${output}"
}

preserve_manifest "${BACKUP_DIR}/protected-files.before.sha256"

LIVE_CONTROL_TABLE_BEFORE="$(python3 - "${DB_FILE}" <<'PY'
import sqlite3, sys
conn = sqlite3.connect("file:" + sys.argv[1] + "?mode=ro", uri=True)
try:
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='live_engine_control'"
    ).fetchone()
    if not exists:
        print("missing")
    else:
        row = conn.execute("SELECT state FROM live_engine_control WHERE id=1").fetchone()
        print(row[0] if row else "missing_row")
finally:
    conn.close()
PY
)"

python3 - "${DB_FILE}" "${BACKUP_DIR}/aloha-bot.sqlite3" "${BACKUP_DIR}/database-schema-version.txt" <<'PY'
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
    for pragma in ("integrity_check", "quick_check"):
        result = check.execute("PRAGMA " + pragma).fetchone()[0]
        if result != "ok":
            raise SystemExit("SQLite backup " + pragma + " failed: " + str(result))
    with open(sys.argv[3], "w", encoding="utf-8") as output:
        output.write(str(check.execute("PRAGMA user_version").fetchone()[0]) + "\n")
finally:
    check.close()
PY
chown root:root "${BACKUP_DIR}/aloha-bot.sqlite3" "${BACKUP_DIR}/database-schema-version.txt"
chmod 0600 "${BACKUP_DIR}/aloha-bot.sqlite3" "${BACKUP_DIR}/database-schema-version.txt"
BACKUP_SIZE="$(stat -c '%s' "${BACKUP_DIR}/aloha-bot.sqlite3")"
[[ "${BACKUP_SIZE}" -gt 0 ]] || { echo "Backup SQLite este gol." >&2; exit 1; }
sha256sum "${BACKUP_DIR}/aloha-bot.sqlite3" > "${BACKUP_DIR}/database-backup.sha256"
chmod 0600 "${BACKUP_DIR}/database-backup.sha256"
(cd "${BACKUP_DIR}" && sha256sum -c database-backup.sha256)
[[ "$(stat -c '%a' "${BACKUP_DIR}")" == "700" ]] || {
  echo "Directorul backup nu are permisiunea 0700." >&2; exit 1;
}
[[ "$(stat -c '%a' "${BACKUP_DIR}/aloha-bot.sqlite3")" == "600" ]] || {
  echo "Backup SQLite nu are permisiunea 0600." >&2; exit 1;
}

DEPLOY_STARTED=0
rollback() {
  code=$?
  trap - EXIT
  if [[ "${code}" -ne 0 && "${DEPLOY_STARTED}" -eq 1 ]]; then
    echo "Instalarea a eșuat; restaurez codul anterior. Baza de date activă este păstrată pentru a nu pierde operațiuni noi." >&2
    systemctl stop "${SERVICE}" || true
    run_git reset --hard "${OLD_SHA}" || true
    chmod 0644 "${APP_DIR}/frontend/index.html" "${APP_DIR}/frontend/assets/css/app.css" "${APP_DIR}/frontend/assets/js/app.js" || true
    if [[ -f "${DB_FILE}" ]]; then
      chown "${DB_OWNER}" "${DB_FILE}" || true
      chmod "${DB_MODE}" "${DB_FILE}" || true
    fi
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
chmod 0644 "${APP_DIR}/frontend/index.html" "${APP_DIR}/frontend/assets/css/app.css" "${APP_DIR}/frontend/assets/js/app.js"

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

DB_OWNER_AFTER="$(stat -c '%u:%g' "${DB_FILE}")"
DB_MODE_AFTER="$(stat -c '%a' "${DB_FILE}")"
[[ "${DB_OWNER_AFTER}" == "${DB_OWNER}" ]] || {
  echo "Proprietarul bazei SQLite s-a schimbat după instalare." >&2; exit 1;
}
[[ "${DB_MODE_AFTER}" == "${DB_MODE}" ]] || {
  echo "Permisiunile bazei SQLite s-au schimbat după instalare." >&2; exit 1;
}
read -r DB_SCHEMA_AFTER LIVE_CONTROL_STATE_AFTER < <(python3 - "${DB_FILE}" <<'PY'
import sqlite3, sys
conn = sqlite3.connect("file:" + sys.argv[1] + "?mode=ro", uri=True)
try:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='live_engine_control'"
    ).fetchone()
    if not exists:
        raise SystemExit("live_engine_control table is missing after migration")
    row = conn.execute("SELECT state FROM live_engine_control WHERE id=1").fetchone()
    if row is None:
        raise SystemExit("live_engine_control safety row is missing after migration")
    print(version, row[0])
finally:
    conn.close()
PY
)
[[ "${DB_SCHEMA_AFTER}" == "${EXPECTED_DB_SCHEMA_VERSION}" ]] || {
  echo "Versiune SQLite neașteptată: ${DB_SCHEMA_AFTER}; expected ${EXPECTED_DB_SCHEMA_VERSION}." >&2; exit 1;
}
case "${LIVE_CONTROL_STATE_AFTER}" in
  stopped|running|stopping|error) ;;
  *) echo "Stare LIVE invalidă după migrare: ${LIVE_CONTROL_STATE_AFTER}" >&2; exit 1 ;;
esac
if [[ "${LIVE_CONTROL_TABLE_BEFORE}" == "missing" && "${LIVE_CONTROL_STATE_AFTER}" != "stopped" ]]; then
  echo "Prima migrare LIVE nu a pornit în starea stopped; rollback." >&2; exit 1
fi
if [[ "${LIVE_CONTROL_TABLE_BEFORE}" != "missing" && "${LIVE_CONTROL_TABLE_BEFORE}" != "${LIVE_CONTROL_STATE_AFTER}" ]]; then
  echo "Starea LIVE persistentă s-a modificat neașteptat în timpul instalării; rollback." >&2; exit 1
fi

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
echo "Backup SQLite: ${BACKUP_SIZE} bytes; SHA256 verificabil în database-backup.sha256"
echo "Schema SQLite: ${DB_SCHEMA_AFTER}; stare LIVE păstrată: ${LIVE_CONTROL_STATE_AFTER}"
echo "Instalatorul nu armează și nu modifică starea LIVE; o stare nouă este creată stopped."

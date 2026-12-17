#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

APP_DIR="/home/alohabot/aloha-bot"
APP_USER="alohabot"
PRODUCTION_BRANCH="fix/stockholm-telegram-20261215"
TARGET_BRANCH="feat/real-trading-deposit-wallet"
MINIMUM_COMMIT="140a8b20c20934960c3ae4c3d61b4ad54e8fd345"
EXPECTED_DB_SCHEMA_VERSION="11"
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

for command in git runuser python3 systemctl curl sha256sum stat diff find sort install chmod date seq; do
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
STAKE_SETTINGS_BEFORE="$(python3 - "${DB_FILE}" <<'PY'
import sqlite3, sys
conn = sqlite3.connect("file:" + sys.argv[1] + "?mode=ro", uri=True)
try:
    columns = {row[1] for row in conn.execute("PRAGMA table_info(bot_settings)")}
    required = {"max_buy_price_cents", "stake_mode", "stake_amount_usdc"}
    if not required.issubset(columns):
        raise SystemExit("Saved stake settings are missing; refusing deployment.")
    row = conn.execute(
        "SELECT max_buy_price_cents,stake_mode,stake_amount_usdc FROM bot_settings WHERE id=1"
    ).fetchone()
    if row is None:
        raise SystemExit("Saved bot_settings row is missing; refusing deployment.")
    price, mode, amount = int(row[0]), str(row[1]), int(row[2])
    buy_x100 = int(conn.execute("SELECT max_buy_price_cents_x100 FROM bot_settings WHERE id=1").fetchone()[0]) if "max_buy_price_cents_x100" in columns else price * 100
    sell_x100 = int(conn.execute("SELECT min_sell_price_cents_x100 FROM bot_settings WHERE id=1").fetchone()[0]) if "min_sell_price_cents_x100" in columns else 9900
    if not 60 <= price <= 95 or not 6000 <= buy_x100 <= 9500 or not 8000 <= sell_x100 <= 9999 or mode not in {"fixed", "unlimited"} or not 1 <= amount <= 5000:
        raise SystemExit("Saved price/stake settings are invalid; refusing deployment.")
    print(f"{price}|{mode}|{amount}|{buy_x100}|{sell_x100}")
finally:
    conn.close()
PY
)"
[[ "${STAKE_SETTINGS_BEFORE}" =~ ^[0-9]+\|(fixed|unlimited)\|[0-9]+\|[0-9]+\|[0-9]+$ ]] || {
  echo "Nu pot confirma setările de preț/miză salvate; instalarea este oprită." >&2; exit 1;
}
IFS='|' read -r SAVED_MAX_BUY_PRICE SAVED_STAKE_MODE SAVED_STAKE_AMOUNT SAVED_MAX_BUY_X100 SAVED_MIN_SELL_X100 <<< "${STAKE_SETTINGS_BEFORE}"
if [[ "${SAVED_STAKE_MODE}" != "fixed" || "${SAVED_STAKE_AMOUNT}" != "1" ]]; then
  echo "Setarea obligatorie este fixed / 1 USDC per eveniment; valoarea curentă este ${SAVED_STAKE_MODE} / ${SAVED_STAKE_AMOUNT}. Instalarea este oprită." >&2
  exit 1
fi
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_DIR="/var/backups/aloha-bot-safe-install-${STAMP}"
install -d -o root -g root -m 0700 "${BACKUP_DIR}"
chmod 0700 "${BACKUP_DIR}"
printf '%s\n' "${OLD_SHA}" > "${BACKUP_DIR}/previous-commit.txt"
printf '%s\n' "${DB_OWNER}" > "${BACKUP_DIR}/database-owner.txt"
printf '%s\n' "${DB_MODE}" > "${BACKUP_DIR}/database-mode.txt"
printf '%s\n' "${STAKE_SETTINGS_BEFORE}" > "${BACKUP_DIR}/stake-settings.before.txt"
chmod 0600 "${BACKUP_DIR}/stake-settings.before.txt"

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
if [[ "${LIVE_CONTROL_TABLE_BEFORE}" != "missing" && "${LIVE_CONTROL_TABLE_BEFORE}" != "stopped" ]]; then
  echo "LIVE trebuie să fie stopped înainte de instalare; starea curentă este ${LIVE_CONTROL_TABLE_BEFORE}. Instalarea este oprită." >&2
  exit 1
fi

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
      if [[ -f "${BACKUP_DIR}/stake-settings.before.txt" ]]; then
        IFS='|' read -r old_price old_mode old_amount old_buy_x100 old_sell_x100 < "${BACKUP_DIR}/stake-settings.before.txt"
        python3 - "${DB_FILE}" "${old_price}" "${old_mode}" "${old_amount}" "${old_buy_x100}" "${old_sell_x100}" <<'PY' || true
import sqlite3, sys
conn = sqlite3.connect(sys.argv[1], timeout=10)
try:
    columns = {row[1] for row in conn.execute("PRAGMA table_info(bot_settings)")}
    if {"max_buy_price_cents", "stake_mode", "stake_amount_usdc"}.issubset(columns):
        conn.execute(
            "UPDATE bot_settings SET max_buy_price_cents=?,stake_mode=?,stake_amount_usdc=? WHERE id=1",
            (int(sys.argv[2]), sys.argv[3], int(sys.argv[4])),
        )
        if "max_buy_price_cents_x100" in columns:
            conn.execute("UPDATE bot_settings SET max_buy_price_cents_x100=? WHERE id=1", (int(sys.argv[5]),))
        if "min_sell_price_cents_x100" in columns:
            conn.execute("UPDATE bot_settings SET min_sell_price_cents_x100=? WHERE id=1", (int(sys.argv[6]),))
        conn.commit()
finally:
    conn.close()
PY
      fi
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
systemctl stop "${SERVICE}"
LIVE_STATE_BEFORE_MERGE="$(python3 - "${DB_FILE}" <<'PY'
import sqlite3, sys
conn = sqlite3.connect("file:" + sys.argv[1] + "?mode=ro", uri=True)
try:
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='live_engine_control'"
    ).fetchone()
    if not exists:
        print("stopped")
    else:
        row = conn.execute("SELECT state FROM live_engine_control WHERE id=1").fetchone()
        print(row[0] if row else "missing_row")
finally:
    conn.close()
PY
)"
if [[ "${LIVE_STATE_BEFORE_MERGE}" != "stopped" ]]; then
  echo "LIVE s-a schimbat înainte de înlocuirea fișierelor: ${LIVE_STATE_BEFORE_MERGE}; rollback." >&2
  exit 1
fi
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
STAKE_SETTINGS_AFTER="$(python3 - "${DB_FILE}" <<'PY'
import sqlite3, sys
conn = sqlite3.connect("file:" + sys.argv[1] + "?mode=ro", uri=True)
try:
    row = conn.execute(
        "SELECT max_buy_price_cents,stake_mode,stake_amount_usdc,max_buy_price_cents_x100,min_sell_price_cents_x100 FROM bot_settings WHERE id=1"
    ).fetchone()
    if row is None:
        raise SystemExit("Saved bot_settings row is missing after migration.")
    print(f"{int(row[0])}|{str(row[1])}|{int(row[2])}|{int(row[3])}|{int(row[4])}")
finally:
    conn.close()
PY
)"
[[ "${STAKE_SETTINGS_AFTER}" == "${STAKE_SETTINGS_BEFORE}" ]] || {
  echo "Setările de miză/preț s-au modificat neașteptat: înainte=${STAKE_SETTINGS_BEFORE}, după=${STAKE_SETTINGS_AFTER}; rollback." >&2; exit 1;
}
printf '%s\n' "${STAKE_SETTINGS_AFTER}" > "${BACKUP_DIR}/stake-settings.after.txt"
chmod 0600 "${BACKUP_DIR}/stake-settings.after.txt"
case "${LIVE_CONTROL_STATE_AFTER}" in
  stopped) ;;
  *) echo "LIVE nu a rămas stopped după migrare: ${LIVE_CONTROL_STATE_AFTER}; rollback." >&2; exit 1 ;;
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

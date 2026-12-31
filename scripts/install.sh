#!/usr/bin/env bash
# Aloha-Bot production installer: one repeatable path for every release.
#
# Usage (as root, on the server):
#   scripts/install.sh <branch>            install origin/<branch> (fast-forward only)
#   scripts/install.sh <branch> --check    run every check, change nothing
#
# What it does, in order:
#   1. refuses to run if the working tree has local changes to tracked files
#   2. fetches <branch> and requires a pure fast-forward of the current commit
#   3. runs the full unit suite on the NEW code in a temporary copy (production untouched)
#   4. backs up the SQLite database with the online backup API + integrity_check
#   For the version with several bots (its tables are not in the database yet) it also refuses to
#   continue while the bot runs or while a bet, an order or a withdrawal is open.
#   5. fast-forwards production, restarts the service, waits for /health
#   6. if the health check fails: resets the code to the previous commit and restarts
#
# The database is never restored automatically; the backup path is printed instead.
# Nothing here enables trading: execution flags live in code, not in this script.

set -euo pipefail

APP_DIR="${APP_DIR:-/home/alohabot/aloha-bot}"
APP_USER="${APP_USER:-alohabot}"
SERVICE="${SERVICE:-aloha-bot-api}"
DB_PATH="${DB_PATH:-/var/lib/aloha-bot/aloha-bot.sqlite3}"
BACKUP_DIR="${BACKUP_DIR:-/var/lib/aloha-bot/backups}"
HEALTH_URL="${HEALTH_URL:-http://100.119.133.60:8081/health}"
HEALTH_WAIT_SECONDS="${HEALTH_WAIT_SECONDS:-40}"
PYTHON="${PYTHON:-$APP_DIR/.venv/bin/python}"

BRANCH="${1:-}"
MODE="${2:-}"

say() { printf '[install] %s\n' "$*"; }
die() { printf '[install] EROARE: %s\n' "$*" >&2; exit 1; }
as_app() { runuser -u "$APP_USER" -- "$@"; }
git_app() { as_app git -C "$APP_DIR" --no-pager "$@"; }

first_start_is_clean() {
  "$PYTHON" - "$DB_PATH" <<'PY' || die "prima instalare cu mai multi boti se face doar cu botul pe STOP si fara nimic deschis."
import sqlite3, sys
conn = sqlite3.connect("file:" + sys.argv[1] + "?mode=ro", uri=True, timeout=10)
tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
if "bots" in tables:
    raise SystemExit(0)
found = ["botul nu este pe STOP"] if conn.execute(
    "SELECT 1 FROM live_engine_control WHERE state<>'stopped'").fetchone() else []
found += ["pozitie deschisa: " + str(row[0]) for row in conn.execute(
    "SELECT match_name FROM positions WHERE status IN ('pending_entry','open','partially_filled','closing')")]
found += [f"ordin deschis: {row[0]} {row[1]}" for row in conn.execute(
    """SELECT o.side,o.status FROM orders o JOIN live_order_metadata m ON m.order_id=o.id
       WHERE m.reconcile_status IN ('pending','reconciliation_required')
          OR o.status IN ('pending_submit','submitting','submitted','submission_unknown','partially_filled')""")]
if "withdrawal_transfers" in tables and conn.execute(
        "SELECT 1 FROM withdrawal_transfers WHERE status IN ('sending','unknown')").fetchone():
    found.append("retragere neterminata")
for line in found:
    print("[install] " + line)
raise SystemExit(1 if found else 0)
PY
}

[ "$(id -u)" -eq 0 ] || die "ruleaza ca root (backup in folder root + systemctl)."
[ -n "$BRANCH" ] || die "lipseste branch-ul. Exemplu: scripts/install.sh production"
case "$MODE" in ""|--check) ;; *) die "al doilea argument poate fi doar --check." ;; esac
[ -d "$APP_DIR/.git" ] || die "$APP_DIR nu este un repo git."
[ -x "$PYTHON" ] || die "nu gasesc $PYTHON."
systemctl cat "$SERVICE" >/dev/null 2>&1 || die "serviciul $SERVICE nu exista."

# 1. clean tree
if [ -n "$(git_app status --porcelain --untracked-files=no)" ]; then
  git_app status --short --untracked-files=no
  die "exista modificari locale la fisiere urmarite; opresc."
fi
PREV="$(git_app rev-parse HEAD)"
say "versiunea curenta: $(git_app log -1 --format='%h %s' "$PREV")"

# 2. fetch + fast-forward check
git_app fetch origin "$BRANCH"
NEW="$(git_app rev-parse FETCH_HEAD)"
if [ "$NEW" = "$PREV" ]; then
  say "producția este deja la $(git_app rev-parse --short "$NEW"); nimic de instalat."
  exit 0
fi
git_app merge-base --is-ancestor "$PREV" "$NEW" \
  || die "origin/$BRANCH nu este descendent direct al versiunii curente; nu fac merge."
say "noua versiune: $(git_app log -1 --format='%h %s' "$NEW")"
git_app diff --stat "$PREV" "$NEW" | tail -n 25

[ -f "$DB_PATH" ] || die "nu gasesc baza $DB_PATH."
first_start_is_clean

# 3. tests on a temporary export of the new code (production untouched)
TMP="$(mktemp -d /tmp/aloha-install.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT
git_app archive "$NEW" | tar -x -C "$TMP"
say "rulez testele pe codul nou"
( cd "$TMP" && PYTHONPATH="$TMP" "$PYTHON" -m unittest discover -s backend/tests -p 'test_*.py' ) \
  || die "testele au picat; nu am schimbat nimic."
say "teste OK"

if [ "$MODE" = "--check" ]; then
  say "--check: toate verificarile au trecut; nu am instalat nimic."
  exit 0
fi

# 4. database backup (online backup API, consistent while the service runs)
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP="$BACKUP_DIR/aloha-bot-$STAMP.sqlite3"
install -d -m 0750 "$BACKUP_DIR"
"$PYTHON" - "$DB_PATH" "$BACKUP" <<'PY'
import sqlite3, sys
src = sqlite3.connect("file:" + sys.argv[1] + "?mode=ro", uri=True)
dst = sqlite3.connect(sys.argv[2])
src.backup(dst)
result = dst.execute("PRAGMA integrity_check").fetchone()[0]
src.close(); dst.close()
if result != "ok":
    raise SystemExit("integrity_check: " + str(result))
PY
say "backup baza: $BACKUP"

# 5. install
rollback() {
  say "ROLLBACK la $(git_app rev-parse --short "$PREV")"
  git_app reset --hard "$PREV"
  systemctl restart "$SERVICE" || true
  say "codul a fost readus; baza NU a fost restaurata (backup: $BACKUP)."
}

first_start_is_clean   # the tests took a minute: look again right before the change
git_app merge --ff-only "$NEW" || die "merge --ff-only a esuat; codul nu a fost schimbat."
systemctl restart "$SERVICE" || { rollback; die "restart esuat."; }

say "astept $HEALTH_URL (max ${HEALTH_WAIT_SECONDS}s)"
OK=0
for _ in $(seq 1 "$HEALTH_WAIT_SECONDS"); do
  if "$PYTHON" - "$HEALTH_URL" <<'PY' 2>/dev/null
import sys, urllib.request
raise SystemExit(0 if urllib.request.urlopen(sys.argv[1], timeout=3).status == 200 else 1)
PY
  then OK=1; break; fi
  sleep 1
done

if [ "$OK" -ne 1 ]; then
  rollback
  die "health check esuat dupa instalare; am revenit la versiunea anterioara."
fi

say "OK: instalat $(git_app log -1 --format='%h %s' "$NEW")"
say "versiunea anterioara pentru rollback manual: $PREV"
say "backup baza: $BACKUP"

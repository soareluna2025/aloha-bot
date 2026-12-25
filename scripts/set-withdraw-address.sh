#!/usr/bin/env bash
# Sets where withdrawals go: USDC on Polygon. Addresses live only on the server, never in the
# browser or in git.
#   sudo bash scripts/set-withdraw-address.sh MetaMask=0x... Phantom=0x...
set -Eeuo pipefail
umask 077
SERVICE="${SERVICE:-aloha-bot-api}"
APP_DIR="${APP_DIR:-/home/alohabot/aloha-bot}"
PYTHON="${PYTHON:-$APP_DIR/.venv/bin/python}"
DB_PATH="${DB_PATH:-/var/lib/aloha-bot/aloha-bot.sqlite3}"
ENV_DIR="${ENV_DIR:-/etc/aloha-bot}"
DROPIN_DIR="${DROPIN_DIR:-/etc/systemd/system/${SERVICE}.service.d}"
HEALTH_URL="${HEALTH_URL:-http://100.119.133.60:8081/health}"
ENV_FILE="$ENV_DIR/withdraw-addresses.env"
DROPIN="$DROPIN_DIR/60-withdraw-addresses.conf"
die() { echo "EROARE: $* Nu am schimbat nimic." >&2; exit 1; }
[ "$(id -u)" -eq 0 ] || die "Rulează cu sudo."
[ "$#" -gt 0 ] || die "Exemplu: sudo bash scripts/set-withdraw-address.sh MetaMask=0x..."
[ -x "$PYTHON" ] || die "Nu găsesc $PYTHON."

install -d -m 0700 "$ENV_DIR"
install -d -m 0755 "$DROPIN_DIR"
TMP="$(mktemp "$ENV_DIR/.withdraw.XXXXXX")"
trap 'rm -f "$TMP"' EXIT
cd "$APP_DIR"
"$PYTHON" - "$ENV_FILE" "$TMP" "$DB_PATH" "$@" <<'PY' || die "Adresele nu au fost acceptate."
import sqlite3, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, ".")
from backend.app.polymarket_bridge import NATIVE_USDC_TOKEN, PUSD_TOKEN, is_address
from backend.app.withdrawal import WALLETS
from eth_utils import is_checksum_address, to_checksum_address


def stop(text):
    raise SystemExit("- " + text)


current, target, database, *pairs = sys.argv[1:]
names = {name.lower(): name for name in WALLETS}
values = {}
if Path(current).is_file():
    values = dict(line.split("=", 1) for line in Path(current).read_text().splitlines() if "=" in line)
for pair in pairs:
    name, _, address = pair.partition("=")
    name, address = names.get(name.strip().lower()), address.strip()
    if name is None:
        stop(f"{pair.partition('=')[0]}: portofel necunoscut. Se poate: {', '.join(WALLETS)}.")
    if not is_address(address):
        stop(f"{name}: adresa trebuie să înceapă cu 0x și să aibă 42 de caractere (acum are {len(address)}).")
    if address.lower() in (NATIVE_USDC_TOKEN.lower(), PUSD_TOKEN.lower()):
        stop(f"{name}: aceasta este adresa monedei, nu a portofelului.")
    mixed = address[2:] not in (address[2:].lower(), address[2:].upper())
    if mixed and not is_checksum_address(address):
        stop(f"{name}: adresa are o greșeală de copiere (literă schimbată). Copiaz-o din nou.")
    values["ALOHABOT_WITHDRAW_ADDRESS_" + name.upper()] = to_checksum_address(address)
    print(f"{name}: {to_checksum_address(address)}" + ("" if mixed else "  (fără control de copiere: compară fiecare caracter)"))

conn = sqlite3.connect("file:" + database + "?mode=ro", uri=True)
tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
if "withdrawal_transfers" in tables and conn.execute(
        "SELECT 1 FROM withdrawal_transfers WHERE status IN ('sending','sent','unknown') LIMIT 1").fetchone():
    stop("o retragere este în curs. Așteaptă mesajul „Banii au ajuns”.")
if "withdrawal_settings" in tables:
    row = conn.execute("SELECT enabled, next_run_at_utc FROM withdrawal_settings WHERE id=1").fetchone()
    if row and row[0] and row[1]:
        due = datetime.fromisoformat(row[1].replace("Z", "+00:00"))
        if due - datetime.now(timezone.utc) < timedelta(minutes=3):
            stop("retragerea automată pornește în mai puțin de 3 minute. Încearcă după ce se termină.")
Path(target).write_text("".join(f"{key}={value}\n" for key, value in sorted(values.items())))
PY

OLD=""
if [ -f "$ENV_FILE" ]; then OLD="$(cat "$ENV_FILE")"; fi
chmod 0600 "$TMP"
mv -f "$TMP" "$ENV_FILE"
printf '[Service]\nEnvironmentFile=-%s\n' "$ENV_FILE" > "$DROPIN"
chmod 0644 "$DROPIN"
systemctl daemon-reload
systemctl restart "$SERVICE" || true
for _ in $(seq 1 40); do
  if "$PYTHON" -c "import sys,urllib.request;sys.exit(urllib.request.urlopen(sys.argv[1],timeout=3).status!=200)" "$HEALTH_URL" 2>/dev/null; then
    echo "OK: adresele sunt salvate și botul a repornit."
    echo "Compară fiecare adresă de mai sus cu cea din portofel, la Primește USDC pe Polygon."
    exit 0
  fi
  sleep 1
done
if [ -n "$OLD" ]; then printf '%s\n' "$OLD" > "$ENV_FILE"; else rm -f "$ENV_FILE"; fi
systemctl restart "$SERVICE" || true
echo "EROARE: botul nu a răspuns. Am pus la loc adresele de dinainte." >&2
exit 1

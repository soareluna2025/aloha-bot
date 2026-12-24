#!/usr/bin/env bash
# Installs the separate watchdog (systemd timer, one check per minute). Run as root, once;
# run it again only if the Telegram token or chat changes. It does not restart or change the bot.
#   scripts/setup-watchdog.sh            install and start
#   scripts/setup-watchdog.sh --remove   stop and uninstall
set -euo pipefail
umask 077

APP_DIR="${APP_DIR:-/home/alohabot/aloha-bot}"
APP_USER="${APP_USER:-alohabot}"
SERVICE="${SERVICE:-aloha-bot-api}"
DATA_DIR="${DATA_DIR:-/var/lib/aloha-bot}"
ENV_FILE=/etc/aloha-bot/watchdog.env
UNIT=/etc/systemd/system/aloha-bot-watchdog

die() { printf '[watchdog] EROARE: %s\n' "$*" >&2; exit 1; }
[ "$(id -u)" -eq 0 ] || die "rulează ca root."

if [ "${1:-}" = "--remove" ]; then
  systemctl disable --now aloha-bot-watchdog.timer 2>/dev/null || true
  rm -f "$UNIT.timer" "$UNIT.service" "$ENV_FILE" "$DATA_DIR/watchdog.json"
  systemctl daemon-reload
  echo "[watchdog] dezinstalat."; exit 0
fi

[ -f "$APP_DIR/backend/app/watchdog.py" ] || die "codul nou nu este instalat; rulează întâi scripts/install.sh."
PID="$(systemctl show -p MainPID --value "$SERVICE")"
[ "${PID:-0}" -gt 0 ] || die "serviciul $SERVICE nu rulează."

# The bot's own Telegram settings, taken from its running process. The values are never printed.
[ -d /etc/aloha-bot ] || install -d -m 0750 /etc/aloha-bot
tr '\0' '\n' < "/proc/$PID/environ" | grep -E '^(TELEGRAM_BOT_TOKEN|TELEGRAM_CHAT_ID|ALOHABOT_DB_PATH)=.' > "$ENV_FILE.new" || true
[ "$(grep -c '^TELEGRAM_' "$ENV_FILE.new")" -eq 2 ] || { rm -f "$ENV_FILE.new"; die "nu găsesc setările Telegram ale botului."; }
chmod 600 "$ENV_FILE.new"
mv "$ENV_FILE.new" "$ENV_FILE"

cat > "$UNIT.service" <<UNITEOF
[Unit]
Description=Aloha-Bot watchdog (one check)
After=network-online.target

[Service]
Type=oneshot
User=$APP_USER
Group=$APP_USER
WorkingDirectory=$APP_DIR
EnvironmentFile=$ENV_FILE
ExecStart=$APP_DIR/.venv/bin/python -m backend.app.watchdog
TimeoutStartSec=150
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ReadWritePaths=$DATA_DIR
UNITEOF
cat > "$UNIT.timer" <<'UNITEOF'
[Unit]
Description=Aloha-Bot watchdog, every minute

[Timer]
OnBootSec=60
OnUnitActiveSec=60
AccuracySec=5

[Install]
WantedBy=timers.target
UNITEOF
chmod 644 "$UNIT.service" "$UNIT.timer"
systemctl daemon-reload

run() { ( set -a; . "$ENV_FILE"; set +a; cd "$APP_DIR"
  runuser -u "$APP_USER" -- "$APP_DIR/.venv/bin/python" -m backend.app.watchdog "$@" ); }
echo "[watchdog] ce vede acum:"
run --check
run --hello || die "mesajul de probă nu a ajuns pe Telegram; supraveghetorul NU a fost pornit."
systemctl enable --now aloha-bot-watchdog.timer
systemctl start aloha-bot-watchdog.service
systemctl is-active --quiet aloha-bot-watchdog.timer || die "timerul nu a pornit."
echo "[watchdog] OK: activ, verifică la fiecare minut. Pe Telegram trebuie să ai mesajul de probă."

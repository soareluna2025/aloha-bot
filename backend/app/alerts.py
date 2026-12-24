"""Read-only server commands that the alerts carry."""
from __future__ import annotations

APP_DIR = "/home/alohabot/aloha-bot"
BOT_COMMANDS = (
    f"sudo -u alohabot {APP_DIR}/.venv/bin/python {APP_DIR}/scripts/diagnose.py",
    'sudo journalctl -u aloha-bot-api --since "30 min ago" --no-pager | grep -iE "error|warning|live|reconcil" | tail -n 60',
    "sudo systemctl status aloha-bot-api --no-pager",
)
WATCHDOG_COMMANDS = ("sudo systemctl status aloha-bot-watchdog.timer aloha-bot-watchdog.service --no-pager",)
NGINX_COMMANDS = ("sudo systemctl status nginx --no-pager", "sudo nginx -t",
                  'sudo journalctl -u nginx --since "30 min ago" --no-pager | tail -n 40')
SSL_COMMANDS = ("sudo certbot certificates",
                'sudo journalctl -u certbot -u snap.certbot.renew --since "3 days ago" --no-pager | tail -n 40')
SERVER_COMMANDS = ("df -h /", "free -m", 'sudo journalctl -p err --since "1 hour ago" --no-pager | tail -n 40')

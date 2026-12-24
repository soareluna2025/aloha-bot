"""Telegram alert texts that carry the server commands needed to investigate."""
from __future__ import annotations

APP_DIR = "/home/alohabot/aloha-bot"
COMMANDS = (
    f"sudo -u alohabot {APP_DIR}/.venv/bin/python {APP_DIR}/scripts/diagnose.py",
    'sudo journalctl -u aloha-bot-api --since "30 min ago" --no-pager | grep -iE "error|warning|live|reconcil" | tail -n 60',
    "sudo systemctl status aloha-bot-api --no-pager",
)


def with_runbook(headline: str) -> str:
    """The headline followed by numbered one-line Termius commands (all read-only)."""
    steps = "\n\n".join(f"Comanda {index}:\n{command}" for index, command in enumerate(COMMANDS, 1))
    return (f"ALOHA-BOT — {headline}\n\nRulează în Termius (doar citesc) și trimite rezultatul:\n\n{steps}")

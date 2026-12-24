"""Telegram notification catalogue: the 21 dashboard options and what belongs to each.

Standard library only, because the separate watchdog process imports it too.

Every message has an event ID. ``option_for`` says which dashboard switch governs it:
an option key, ``None`` for a message without its own switch (only the general switch applies),
or ``UNKNOWN`` for an event that must never be sent.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from . import telegram_texts

MASTER = "master"
UNKNOWN = "unknown"
TEST_PREFIX = "notify-test:v1:"
NOTIFY_PREFIX = "notify:v1:"

# key: (category, label, needs a confirmation before it is switched off, sample text)
OPTIONS: dict[str, tuple[str, str, bool, str]] = {
    "ssl_expiring": ("infrastructure", "Certificatul SSL se apropie de expirare", False,
                     "certificatul SSL expiră în 14 zile."),
    "ssl_renewal_failed": ("infrastructure", "Reînnoirea SSL a eșuat", False,
                           "reînnoirea certificatului SSL a eșuat."),
    "ssl_expired": ("infrastructure", "Certificatul SSL a expirat", False,
                    "certificatul SSL a expirat."),
    "nginx_down": ("infrastructure", "Nginx s-a oprit", False,
                   "Nginx s-a oprit. Dashboardul nu se poate deschide."),
    "https_restored": ("infrastructure", "Conexiunea HTTPS a fost restabilită", False,
                       "conexiunea la dashboard a fost restabilită."),
    "websocket": ("infrastructure", "WebSocket deconectat / restabilit", False,
                  "fluxul de prețuri WebSocket este deconectat."),
    "backend_api": ("infrastructure", "Backend API indisponibil / restabilit", True,
                    "serviciul botului nu răspunde."),
    "aloha_scan": ("infrastructure", "Aloha Scan indisponibil / restabilit", False,
                   "Aloha Scan nu mai trimite date."),
    "polymarket_api": ("infrastructure", "Polymarket API indisponibil / restabilit", False,
                       "conexiunea cu Polymarket nu funcționează."),
    "telegram_api": ("infrastructure", "Telegram API indisponibil / restabilit", False,
                     "Telegram a fost restabilit."),
    "server_critical": ("infrastructure", "Problemă critică SQLite / server", True,
                        "problemă critică pe server."),
    "buy_filled": ("actions", "BUY executat", False,
                   "BUY executat."),
    "sell_filled": ("actions", "SELL executat", False,
                    "SELL executat."),
    "order_failed": ("actions", "BUY / SELL eșuat", False,
                     "ordinul LIVE BUY a fost respins."),
    "live_control": ("actions", "LIVE START / STOP confirmat", False,
                     "botul LIVE a pornit sau s-a oprit."),
    "withdrawal": ("actions", "Retragere inițiată / confirmată / eșuată", False,
                   "RETRAGERE trimisă."),
    "insufficient_funds": ("safety", "Fonduri insuficiente", False,
                           "fonduri insuficiente: sold 3.20 USDC, STAKE 5 USDC."),
    "position_blocked": ("safety", "Poziție blocată / nereconciliată", True,
                         "poziția Echipa A - Echipa B este blocată și trebuie verificată."),
    "order_uncertain": ("safety", "Ordin cu status incert", True,
                        "ordin de vânzare incert. Verifică ordinul în Polymarket."),
    "balance_mismatch": ("safety", "Diferențe de sold / capital", False,
                         "soldul s-a schimbat cu -4 USDC fără un ordin al botului."),
    "safety_block": ("safety", "Automatizare blocată de o condiție de siguranță", False,
                     "automatizarea este blocată de o condiție de siguranță."),
}
KEYS = tuple(OPTIONS)

_FIXED = (
    ("live-buy:v1:", "buy_filled"),
    ("live-sell:v1:", "sell_filled"),
    ("live-redeem:v1:", "sell_filled"),
    ("live-stop:v1:", "live_control"),
    ("live-sync:v1:outside-sale:", "sell_filled"),
    ("live-sync:v1:resolved:", "order_uncertain"),
    ("live-sync:v1:", "position_blocked"),
    ("withdraw:v1:", "withdrawal"),
    ("withdraw-sim:v1:", "withdrawal"),
    ("live-error:v1:alias:", None),
    ("live-error:v1:nomatch:", None),
    ("live-error:v1:uncertain:", "order_uncertain"),
    ("live-error:v1:execution-gate:", "safety_block"),
    ("live-error:v1:wallet:", "safety_block"),
    ("live-error:v1:worker:", "safety_block"),
    ("live-error:v1:sync:", "position_blocked"),
    ("live-error:v1:stop-cancel:", "order_failed"),
    ("live-queue-low:v1:", None),
    ("paper-buy:v2:", None),
    ("paper-sell:v2:", None),
    ("synthetic-paper-buy:", None),
    ("synthetic-paper-sell:", None),
    (TEST_PREFIX, None),
)


def option_for(event_id: str) -> str | None:
    """The switch that governs an event (see the module docstring)."""
    event = str(event_id or "")
    if event.startswith(NOTIFY_PREFIX):
        key = event[len(NOTIFY_PREFIX):].split(":", 1)[0]
        return key if key in OPTIONS else UNKNOWN
    for prefix, key in _FIXED:
        if event.startswith(prefix):
            return key
    if event.startswith("live-error:v1:"):
        # The rest are "<order or position id>:<reason>", with an hour stamp in between or after.
        if event.endswith(":submission_unknown"):
            return "order_uncertain"
        if event.endswith(":rejected") or ":cancel_" in event:
            return "order_failed"
        if ":entry_plan_" in event:
            return "safety_block"
        return "position_blocked"
    return UNKNOWN


def is_test(event_id: str) -> bool:
    return str(event_id or "").startswith(TEST_PREFIX)


def allowed(event_id: str, settings: dict[str, bool]) -> bool:
    """Whether the saved switches let this event out. A missing setting counts as ON."""
    if is_test(event_id):
        return True  # asked for by hand a moment ago
    option = option_for(event_id)
    if option == UNKNOWN or not settings.get(MASTER, True):
        return False
    return option is None or settings.get(option, True)


def notify_id(option: str, detail: str) -> str:
    if option not in OPTIONS:
        raise ValueError("unknown notification option: " + option)
    return f"{NOTIFY_PREFIX}{option}:{detail}"


def sample_message(option: str) -> str:
    now = datetime.now(timezone.utc).isoformat()
    if option == "buy_filled":
        return "TEST\n" + telegram_texts.sample_buy(now)
    if option == "sell_filled":
        return "TEST\n" + telegram_texts.sample_sell(now)
    if option == "live_control":
        return "TEST\n" + telegram_texts.sample_control()
    if option == "withdrawal":
        return "TEST\n" + telegram_texts.sample_withdrawal()
    return "TEST · ALOHA-BOT — " + OPTIONS[option][3]


def validate(payload: Any) -> dict[str, bool]:
    """Checked switch changes from the dashboard. Raises ValueError with a readable message."""
    changes = payload.get("settings") if isinstance(payload, dict) else None
    if not isinstance(changes, dict) or not changes:
        raise ValueError("Nu există nicio setare de salvat.")
    for key, value in changes.items():
        if key != MASTER and key not in OPTIONS:
            raise ValueError("Opțiune necunoscută: " + re.sub(r"[^a-zA-Z0-9_]", "", str(key))[:40])
        if type(value) is not bool:
            raise ValueError("O setare poate fi doar pornită sau oprită.")
    return dict(changes)

"""Separate watchdog: tells Telegram when the bot itself cannot.

Runs once a minute from a systemd timer, in its own process, with the standard library only.
It reads: the bot's /health, systemd unit states, the dashboard port, the served TLS certificate,
free disk and memory. It writes one state file and sends Telegram messages. It never restarts,
stops or changes anything.

CLI: python -m backend.app.watchdog           one pass
     python -m backend.app.watchdog --check   print the readings, send and store nothing
     python -m backend.app.watchdog --hello   one pass, plus a message that the watchdog works
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import sqlite3
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

from . import incidents
from .alerts import with_runbook
from .notifications import MASTER

SERVICE = os.getenv("WATCHDOG_SERVICE", "aloha-bot-api")
HEALTH_URL = os.getenv("WATCHDOG_HEALTH_URL", "http://100.119.133.60:8081/health")
DB_PATH = Path(os.getenv("ALOHABOT_DB_PATH", "/var/lib/aloha-bot/aloha-bot.sqlite3"))
STATE_PATH = Path(os.getenv("WATCHDOG_STATE_PATH", str(DB_PATH.parent / "watchdog.json")))
HOSTS = [item.strip() for item in os.getenv("WATCHDOG_HOSTS", "127.0.0.1,100.119.133.60").split(",") if item.strip()]
DASHBOARD_PORT = int(os.getenv("WATCHDOG_DASHBOARD_PORT", "8080"))
RENEWAL_UNITS = ("certbot.service", "snap.certbot.renew.service")
SSL_WARNING_DAYS = (14, 7, 3, 1)
# Certificates for an IP address live about 6 days and are renewed at half-life (about 3 days left).
SHORT_CERTIFICATE_DAYS, SHORT_WARNING_DAYS = 10, (2, 1)
MIN_FREE_DISK = 1024 ** 3
MIN_MEMORY_SHARE = 0.05
RESTARTS_LIMIT, RESTARTS_WINDOW = 3, 600
OUTBOX_LIMIT = 50

NGINX_COMMANDS = ("sudo systemctl status nginx --no-pager", "sudo nginx -t",
                  'sudo journalctl -u nginx --since "30 min ago" --no-pager | tail -n 40')
SSL_COMMANDS = ("sudo certbot certificates", 'sudo journalctl -u certbot -u snap.certbot.renew --since "3 days ago" --no-pager | tail -n 40')
SERVER_COMMANDS = ("df -h /", "free -m", "sudo journalctl -p err --since \"1 hour ago\" --no-pager | tail -n 40")


def with_commands(headline: str, commands: tuple[str, ...]) -> str:
    steps = "\n\n".join(f"Comanda {index}:\n{command}" for index, command in enumerate(commands, 1))
    return f"ALOHA-BOT — {headline}\n\nRulează în Termius (doar citesc) și trimite rezultatul:\n\n{steps}"


# ---- readings -------------------------------------------------------------------------------

def read_health() -> tuple[bool, str]:
    """(answers, database state). HTTP 503 means that the service runs but its database does not."""
    try:
        with urllib.request.urlopen(HEALTH_URL, timeout=15) as response:
            return response.status == 200, "ok"
    except urllib.error.HTTPError as exc:
        return True, "error" if exc.code == 503 else "ok"
    except (OSError, ValueError):
        return False, "unknown"


def unit(name: str) -> dict[str, str]:
    try:
        output = subprocess.run(
            ["systemctl", "show", name, "-p", "LoadState,ActiveState,Result,NRestarts"],
            capture_output=True, text=True, timeout=10, check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    return dict(line.split("=", 1) for line in output.splitlines() if "=" in line)


def port_open(port: int) -> bool:
    for host in HOSTS:
        try:
            with socket.create_connection((host, port), timeout=4):
                return True
        except OSError:
            continue
    return False


def read_certificate(now: float) -> tuple[float | None, float | None]:
    """(days left, total days) of the certificate served on port 443; (None, None) without HTTPS."""
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE  # an expired certificate must still be readable
    for host in HOSTS:
        try:
            with socket.create_connection((host, 443), timeout=4) as raw:
                with context.wrap_socket(raw, server_hostname=os.getenv("WATCHDOG_TLS_NAME") or None) as tls:
                    der = tls.getpeercert(binary_form=True)
            result = subprocess.run(
                ["openssl", "x509", "-noout", "-dates"], input=ssl.DER_cert_to_PEM_cert(der),
                capture_output=True, text=True, timeout=10, check=True,
            ).stdout
            dates = dict(line.split("=", 1) for line in result.splitlines() if "=" in line)
            start, end = (ssl.cert_time_to_seconds(dates[key]) for key in ("notBefore", "notAfter"))
            return (end - now) / 86400, (end - start) / 86400
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            continue
    return None, None


def memory_share() -> float | None:
    try:
        values = {line.split(":")[0]: int(line.split()[1]) for line in
                  Path("/proc/meminfo").read_text(encoding="utf-8").splitlines()}
        return values["MemAvailable"] / values["MemTotal"]
    except (OSError, ValueError, KeyError, IndexError, ZeroDivisionError):
        return None


def boot_id() -> str | None:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="utf-8").strip()
    except OSError:
        return None


def collect(now: float) -> dict[str, Any]:
    answers, database = read_health()
    service, nginx = unit(SERVICE), unit("nginx")
    renewals = [unit(name) for name in RENEWAL_UNITS]
    try:
        free = shutil.disk_usage(DB_PATH.parent).free
    except OSError:
        free = None
    restarts = service.get("NRestarts", "")
    days_left, lifetime = read_certificate(now)
    return {
        "backend": answers, "database": database,
        "restarts": int(restarts) if restarts.isdigit() else None,
        "nginx": nginx.get("ActiveState") == "active" if nginx.get("LoadState") == "loaded" else None,
        "dashboard_port": port_open(DASHBOARD_PORT),
        "ssl_days": days_left, "ssl_lifetime": lifetime,
        "renewal_failed": any(item.get("LoadState") == "loaded" and item.get("Result", "success") != "success"
                              for item in renewals),
        "free_disk": free, "memory_share": memory_share(), "boot_id": boot_id(),
    }


# ---- decisions ------------------------------------------------------------------------------

def evaluate(state: dict[str, Any], seen: dict[str, Any], now: float) -> list[tuple[str, str]]:
    """Update the stored state from one set of readings; return (option, message) pairs to send."""
    out: list[tuple[str, str]] = []
    open_incidents = state.setdefault("incidents", {})

    def watch(key: str, healthy: bool | None, option: str, down: str, up: str, *,
              up_option: str | None = None) -> None:
        event = incidents.observe(open_incidents, key, healthy, now)
        if event is None:
            return
        lasted = incidents.duration(event[1])
        if event[0] == "down":
            out.append((option, down.replace("{lasted}", lasted)))
        else:
            out.append((up_option or option, f"ALOHA-BOT — {up} (întrerupere de {lasted})."))

    watch("backend", seen["backend"], "backend_api",
          with_runbook("serviciul botului nu răspunde de {lasted}. Pozițiile și ordinele nu sunt urmărite."),
          "serviciul botului răspunde din nou")
    _check_restarts(state, seen["restarts"], now, out)
    database = {"ok": True, "error": False}.get(seen["database"])
    watch("database", database, "server_critical",
          with_runbook("baza de date a botului nu răspunde de {lasted}."), "baza de date funcționează din nou")

    # The port counts only once it was seen open, so an unusual setup cannot raise a false alarm.
    state["port_seen"] = bool(state.get("port_seen") or seen["dashboard_port"])
    dashboard = None
    if seen["nginx"] is not None or state["port_seen"]:
        dashboard = seen["nginx"] is not False and (seen["dashboard_port"] or not state["port_seen"])
    watch("nginx", dashboard, "nginx_down",
          with_commands("Nginx s-a oprit de {lasted}. Dashboardul nu se poate deschide.", NGINX_COMMANDS),
          "conexiunea la dashboard a fost restabilită", up_option="https_restored")

    _check_certificate(state, seen["ssl_days"], seen["ssl_lifetime"], out)
    if seen["renewal_failed"] and not state.get("renewal_failed"):
        out.append(("ssl_renewal_failed", with_commands("reînnoirea certificatului SSL a eșuat.", SSL_COMMANDS)))
    state["renewal_failed"] = seen["renewal_failed"]

    free = seen["free_disk"]
    watch("disk", None if free is None else free >= MIN_FREE_DISK, "server_critical",
          with_commands(f"spațiu pe disc aproape epuizat: {(free or 0) / 1024 ** 3:.1f} GB liberi.", SERVER_COMMANDS),
          "spațiul pe disc a revenit la normal")
    memory = seen["memory_share"]
    watch("memory", None if memory is None else memory >= MIN_MEMORY_SHARE, "server_critical",
          with_commands(f"memorie aproape epuizată: {(memory or 0) * 100:.0f}% liberă.", SERVER_COMMANDS),
          "memoria a revenit la normal")

    if seen["boot_id"]:
        if state.get("boot_id") not in (None, seen["boot_id"]):
            out.append(("server_critical", "ALOHA-BOT — serverul a fost repornit. Verifică în dashboard starea botului."))
        state["boot_id"] = seen["boot_id"]
    return out


def _check_restarts(state: dict[str, Any], count: int | None, now: float, out: list[tuple[str, str]]) -> None:
    """A service that crashes and comes back every few seconds still answers now and then."""
    if count is None:
        return
    log = [item for item in state.get("restarts", []) if now - item[0] <= RESTARTS_WINDOW and item[1] <= count]
    log.append([now, count])
    state["restarts"] = log
    if count - log[0][1] >= RESTARTS_LIMIT:
        if not state.get("crash_loop"):
            out.append(("backend_api", with_runbook("serviciul botului cade și repornește în mod repetat.")))
        state["crash_loop"] = True
    elif count == log[0][1]:
        state["crash_loop"] = False


def _check_certificate(state: dict[str, Any], days: float | None, lifetime: float | None,
                       out: list[tuple[str, str]]) -> None:
    if days is None:
        return  # no HTTPS on this server, or it is down (the dashboard check covers that)
    steps = SHORT_WARNING_DAYS if lifetime is not None and lifetime <= SHORT_CERTIFICATE_DAYS else SSL_WARNING_DAYS
    step = 0 if days <= 0 else min((item for item in steps if days <= item), default=None)
    previous = state.get("ssl_step")
    state["ssl_step"] = step
    if step is None or (previous is not None and previous <= step):
        return
    if step == 0:
        out.append(("ssl_expired", with_commands("certificatul SSL a expirat.", SSL_COMMANDS)))
    else:
        out.append(("ssl_expiring", with_commands(f"certificatul SSL expiră în {max(1, round(days))} zile.", SSL_COMMANDS)))


# ---- storage and delivery -------------------------------------------------------------------

def load_state() -> dict[str, Any]:
    try:
        state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(state: dict[str, Any]) -> None:
    temporary = STATE_PATH.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, separators=(",", ":")), encoding="utf-8")
    temporary.replace(STATE_PATH)


def read_switches(state: dict[str, Any]) -> dict[str, bool]:
    """Dashboard switches; the last known ones when the database cannot be read."""
    try:
        conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=5)
        try:
            state["switches"] = {key: bool(value) for key, value in
                                 conn.execute("SELECT option_key,enabled FROM notification_settings")}
        finally:
            conn.close()
    except sqlite3.Error:
        pass
    return state.get("switches") or {}


def send(text: str) -> bool:
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN", "").strip(), os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        print("Telegram nu este configurat pentru supraveghetor.", file=sys.stderr)
        return False
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=json.dumps({"chat_id": chat, "text": text[:4000], "disable_web_page_preview": True}).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return json.load(response).get("ok") is True
    except (OSError, ValueError) as exc:
        # Never print the exception itself: it can carry the address, which holds the token.
        print("Telegram: trimitere nereușită (" + type(exc).__name__ + ").", file=sys.stderr)
        return False


def deliver(state: dict[str, Any], messages: list[tuple[str, str]], now: float) -> None:
    """Queue the allowed messages and send the queue; what fails is retried next minute."""
    switches = read_switches(state)
    queue = state.setdefault("outbox", [])
    queue.extend([option, text, now] for option, text in messages)
    waiting = []
    for option, text, created in queue[-OUTBOX_LIMIT:]:
        if not switches.get(MASTER, True) or not switches.get(option, True):
            continue
        late = now - created
        body = text if late < 120 else text + f"\n\n(Mesaj întârziat cu {incidents.duration(late)}.)"
        if waiting or not send(body):
            waiting.append([option, text, created])
    state["outbox"] = waiting


def ssl_note(days: float | None) -> str:
    return "none" if days is None else f"{round(days)}"


def main(arguments: list[str]) -> int:
    now = time.time()
    seen = collect(now)
    if arguments == ["--check"]:
        print(json.dumps({**seen, "boot_id": bool(seen["boot_id"])}, indent=2))
        return 0
    if arguments not in ([], ["--hello"]):
        print(__doc__)
        return 2
    state = load_state()
    messages = evaluate(state, seen, now)
    state.update(checked_at=now, ssl=ssl_note(seen["ssl_days"]),
                 checked_text=datetime.fromtimestamp(now).isoformat(timespec="seconds"))
    # Stored before sending as well: a slow Telegram must not make the watchdog look stopped.
    save_state(state)
    deliver(state, messages, now)
    save_state(state)
    if arguments == ["--hello"]:
        return 0 if send("ALOHA-BOT — supraveghetorul serverului este activ. Verifică la fiecare minut.") else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

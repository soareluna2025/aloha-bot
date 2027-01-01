#!/usr/bin/env python3
"""Full read-only check of the production server. Changes nothing, prints no secrets.

Run as root, without installing anything:
  git show origin/claude/server-check:scripts/server_check.py | .venv/bin/python -
"""
import collections
import json
import os
import re
import sqlite3
import subprocess
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal

APP = os.getenv("CHECK_APP", "/home/alohabot/aloha-bot")
DB = os.getenv("CHECK_DB", "/var/lib/aloha-bot/aloha-bot.sqlite3")
API = os.getenv("CHECK_API", "http://100.119.133.60:8081")
SERVICE = "aloha-bot-api"
COUNTS = collections.Counter()
D = Decimal


def _program(bot) -> str:
    """Its hours and the won bets after which it stops, when this version of the database has them."""
    if "stop_wins" not in bot.keys():
        return ""
    hours = [f"{bot[key] // 60:02d}:{bot[key] % 60:02d}" for key in ("from_minute", "to_minute") if bot[key] is not None]
    parts = [" – ".join(hours)] if hours else []
    parts += [f"stop la {bot['stop_wins']} câștigate"] if bot["stop_wins"] else []
    return ", program: " + (", ".join(parts) or "non-stop") + (f", oprit: {bot['stopped_why']}" if bot["stopped_why"] else "")


def show(level, name, detail=""):
    COUNTS[level] += 1
    print(f"{ {'ok': '✅', 'warn': '⚠️ ', 'bad': '❌', 'info': '·  '}[level]} {name}" + (f": {detail}" if detail else ""))


def judge(condition, name, detail="", level="bad"):
    show("ok" if condition else level, name, detail)


def run(*args, timeout=30):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def fetch(url, method="GET"):
    start = time.time()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method=method), timeout=10) as response:
            return response.status, time.time() - start
    except urllib.error.HTTPError as exc:
        return exc.code, time.time() - start
    except OSError as exc:
        return type(exc).__name__, time.time() - start


def age(value):
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return (datetime.now(timezone.utc) - moment).total_seconds()
    except (TypeError, ValueError):
        return None


def section(title):
    print(f"\n== {title} ==")


def server():
    section("SERVER ȘI SERVICII")
    git = ("git", "-c", f"safe.directory={APP}", "-C", APP)
    show("info", "versiune", run(*git, "log", "-1", "--format=%h %s"))
    judge(not run(*git, "status", "--porcelain", "--untracked-files=no"), "cod nemodificat pe server")
    for unit in (SERVICE, "nginx", "aloha-bot-watchdog.timer"):
        data = dict(line.split("=", 1) for line in run(
            "systemctl", "show", unit, "-p", "ActiveState,UnitFileState,NRestarts,ActiveEnterTimestamp").splitlines() if "=" in line)
        judge(data.get("ActiveState") == "active", unit,
              f"{data.get('ActiveState')}, din {data.get('ActiveEnterTimestamp')}, reporniri {data.get('NRestarts', '0')}")
        judge(data.get("UnitFileState") in {"enabled", "enabled-runtime"}, f"{unit} pornește singur după reboot",
              data.get("UnitFileState", ""))
    judge(run("timedatectl", "show", "-p", "NTPSynchronized", "--value") == "yes", "ceasul serverului sincronizat")
    disk = os.statvfs(os.path.dirname(DB))
    judge(disk.f_bavail * disk.f_frsize > 5 * 1024 ** 3, "disc liber", f"{disk.f_bavail * disk.f_frsize / 1024 ** 3:.1f} GB", "warn")
    try:
        memory = {line.split(":")[0]: int(line.split()[1]) for line in open("/proc/meminfo")}
        judge(memory["MemAvailable"] / memory["MemTotal"] > 0.15, "memorie liberă",
              f"{memory['MemAvailable'] // 1024} din {memory['MemTotal'] // 1024} MB", "warn")
    except (OSError, KeyError):
        pass
    show("info", "încărcare procesor", " ".join(f"{item:.2f}" for item in os.getloadavg()) + f" la {os.cpu_count()} nuclee")


def network():
    section("REȚEA ȘI EXPUNERE")
    for name, url in (("API-ul botului", API + "/health"), ("Polymarket CLOB", "https://clob.polymarket.com/time"),
                      ("Telegram", "https://api.telegram.org")):
        status, seconds = fetch(url)
        judge(status in {200, 302}, name, f"{status}, {seconds * 1000:.0f} ms")
    for path in ("/api/v1/dashboard", "/api/v1/bot/settings", "/api/v1/polymarket/account/status"):
        judge(fetch(API + path)[0] == 401, f"{path} cere autentificare")
    print("Porturi deschise:")
    for line in run("ss", "-H", "-ltn").splitlines():
        address = line.split()[3]
        if not address.startswith(("127.", "[::1]")):
            print("   ", address)
    print("Firewall:", " / ".join(run("ufw", "status").splitlines()[:12]) or "ufw absent")
    nginx = run("nginx", "-T")
    judge("limit_req" in nginx, "Nginx limitează încercările repetate", level="warn")
    for match in sorted(set(re.findall(r"^\s*listen\s+[^;]+;", nginx, re.M))):
        print("   ", match.strip())


def database():
    section("BAZA DE DATE")
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, timeout=15)
    conn.row_factory = sqlite3.Row
    rows = lambda query, *args: conn.execute(query, args).fetchall()
    one = lambda query, *args: conn.execute(query, args).fetchone()[0]
    judge(one("PRAGMA quick_check") == "ok", "integritate")
    size = os.path.getsize(DB) / 1024 ** 2
    judge(size < 500, "mărime", f"{size:.1f} MB", "warn")
    for table in ("match_feed_snapshots", "audit_log", "telegram_outbox", "orders", "positions", "selected_matches"):
        show("info", f"rânduri {table}", str(one(f"SELECT COUNT(*) FROM {table}")))
    span = conn.execute("SELECT MIN(received_at_utc),COUNT(*) FROM match_feed_snapshots").fetchone()
    if span[0]:
        show("info", "istoric meciuri", f"{span[1] / max(age(span[0]) / 86400, 0.05):.0f} rânduri pe zi")

    section("BANI ȘI POZIȚII")
    problems = 0
    for item in rows("""SELECT p.id,p.match_name,p.status,p.filled_shares,m.redeem_status FROM positions p
                        JOIN live_position_metadata m ON m.position_id=p.id"""):
        fills = {"BUY": D(0), "SELL": D(0)}
        for fill in rows("SELECT f.side,f.shares FROM order_fills f JOIN orders o ON o.id=f.order_id WHERE o.position_id=?", item["id"]):
            fills[fill["side"]] += D(fill["shares"])
        left = fills["BUY"] - fills["SELL"]
        if fills["SELL"] > fills["BUY"] + D("0.01"):
            problems += 1
            show("bad", item["match_name"], f"vândut {fills['SELL']} din {fills['BUY']} cumpărate")
        if item["status"] == "closed" and left > D("0.01") and item["redeem_status"] == "not_started":
            show("warn", item["match_name"], f"închisă cu {left} shares fără vânzare sau încasare înregistrată")
        if item["status"] != "closed":
            show("info", "poziție deschisă", f"{item['match_name']}, {item['filled_shares']} shares, încasare {item['redeem_status']}")
        if item["redeem_status"] in {"reconciliation_required", "submitting"}:
            problems += 1
            show("bad", item["match_name"], "încasare blocată")
    judge(not problems, "pozițiile se potrivesc cu tranzacțiile")
    duplicates = one("SELECT COUNT(*) FROM (SELECT exchange_order_id FROM orders WHERE exchange_order_id IS NOT NULL GROUP BY 1 HAVING COUNT(*)>1)")
    judge(duplicates == 0, "niciun ordin dublu")
    pending = rows("""SELECT o.side,o.status,m.reconcile_status,o.created_at_utc FROM orders o JOIN live_order_metadata m ON m.order_id=o.id
                      WHERE m.reconcile_status IN ('pending','reconciliation_required')""")
    judge(not [item for item in pending if item["reconcile_status"] == "reconciliation_required"], "niciun ordin incert")
    for item in pending:
        show("info", "ordin în lucru", f"{item['side']} {item['status']}, de {age(item['created_at_utc']) / 60:.0f} min")
    print("Ordine după rezultat:", ", ".join(f"{item[0]} {item[1]}: {item[2]}" for item in rows(
        "SELECT side,status,COUNT(*) FROM orders GROUP BY 1,2 ORDER BY 1,2")) or "niciunul")
    if one("SELECT COUNT(*) FROM sqlite_master WHERE name='withdrawal_transfers'"):
        stuck = rows("SELECT id,status FROM withdrawal_transfers WHERE status IN ('sending','unknown')")
        judge(not stuck, "nicio retragere blocată", str([tuple(item) for item in stuck]) if stuck else "")

    section("MOTOR ȘI DATE LIVE")
    state = conn.execute("SELECT state,message,updated_at_utc FROM live_engine_control").fetchone()
    show("info", "stare bot", f"{state['state']} de {age(state['updated_at_utc']) / 60:.0f} min")
    settings = conn.execute("SELECT * FROM bot_settings WHERE id=1").fetchone()
    show("info", "setări", f"BUY după λ {', '.join(f'{price / 100:g}' for price in json.loads(settings['buy_steps_x100']))}¢, SELL {settings['min_sell_price_cents_x100'] / 100:g}¢, "
         f"minutele {settings['min_minute']}-{settings['exclude_minute']}")
    if one("SELECT COUNT(*) FROM sqlite_master WHERE name='bot_ledger'"):
        for item in rows("SELECT * FROM bots ORDER BY place"):
            free = sum((D(str(line[0])) for line in rows("SELECT amount FROM bot_ledger WHERE bot_id=?", item["id"])), D(0))
            show("ok" if free >= D("-0.05") else "bad", item["name"], f"{'pornit' if item['enabled'] else 'oprit'}, "
                 f"liberi {free:.2f} $, miza " + (f"{item['stake_amount_usdc']} $" if item["stake_mode"] == "fixed" else "tot soldul lui")
                 + _program(item))
    for item in rows("SELECT service,status,checked_at_utc FROM service_checks WHERE service<>'telegram_updates'"):
        judge(item["status"] == "connected", "legătura " + item["service"], f"{item['status']}, acum {age(item['checked_at_utc']) or 0:.0f} s")
    by_state = {item[0]: item[1] for item in rows("SELECT state,COUNT(*) FROM match_eligibility GROUP BY 1")}
    show("info", "meciuri", str(by_state))
    monitor = conn.execute("SELECT state_json FROM monitor_state WHERE name='health_monitor'").fetchone()
    show("info", "întreruperi în curs", str(list((json.loads(monitor[0]).get("incidents") or {}).keys()) if monitor else []))

    section("TELEGRAM")
    show("info", "mesaje", str({item[0]: item[1] for item in rows("SELECT status,COUNT(*) FROM telegram_outbox GROUP BY 1")}))
    waits = sorted(age(item[0]) - age(item[1]) for item in rows(
        "SELECT created_at_utc,sent_at_utc FROM telegram_outbox WHERE sent_at_utc IS NOT NULL ORDER BY id DESC LIMIT 30"))
    if waits:
        show("info", "timp până la trimitere, ultimele 30", f"mediu {waits[len(waits) // 2]:.1f} s, maxim {waits[-1]:.1f} s")
    for item in rows("""SELECT last_error,COUNT(*) FROM telegram_outbox WHERE status='failed'
                        AND created_at_utc>datetime('now','-1 day') GROUP BY 1"""):
        show("info", "oprite în ultima zi", f"{item[1]} × {str(item[0])[:90]}")
    off = [item[0] for item in rows("SELECT option_key FROM notification_settings WHERE enabled=0")]
    judge(not off, "toate notificările pornite", ", ".join(off), "warn")
    try:
        watchdog = json.load(open(os.path.join(os.path.dirname(DB), "watchdog.json")))
        judge(time.time() - watchdog["checked_at"] < 180, "supraveghetor", f"ultima verificare acum {time.time() - watchdog['checked_at']:.0f} s, SSL {watchdog.get('ssl')} zile")
        judge(not watchdog.get("incidents"), "supraveghetorul nu vede probleme", str(list(watchdog.get("incidents") or {})))
    except (OSError, ValueError, KeyError):
        show("bad", "supraveghetor", "fără date")
    conn.close()


def journal():
    section("ERORI ÎN JURNAL (ultimele 24 h)")
    counter = collections.Counter()
    for line in run("journalctl", "-u", SERVICE, "--since", "24 hours ago", "--no-pager", "-o", "cat", timeout=90).splitlines():
        if re.search(r"error|exception|failed|warning|timeout|locked", line, re.I) and '" 200' not in line and not line.startswith(" "):
            text = re.sub(r"0x[0-9a-fA-F]+|[0-9a-f]{8}-[0-9a-f-]{27}|bot\d+:\S+|\d+", "#", line)
            counter[text[:150]] += 1
    judge(not any("locked" in item for item in counter), "baza de date nu s-a blocat")
    for text, count in counter.most_common(15):
        print(f"   {count:5d} × {text}")
    if not counter:
        print("   (nimic)")


for step in (server, network, database, journal):
    try:
        step()
    except Exception as exc:
        show("bad", f"verificarea {step.__name__} s-a oprit", f"{type(exc).__name__}: {exc}")
print(f"\nREZULTAT: {COUNTS['ok']} OK, {COUNTS['warn']} atenționări, {COUNTS['bad']} probleme")

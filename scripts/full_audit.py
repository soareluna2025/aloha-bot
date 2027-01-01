#!/usr/bin/env python3
"""Full Aloha-Bot repository and optional production audit.

Read-only with respect to the application database and running services.
Writes only its own report files under audit-output (or --output-dir).
"""
from __future__ import annotations

import argparse
import asyncio
import ast
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

ROOT = Path(os.getenv("ALOHABOT_AUDIT_ROOT", str(Path(__file__).resolve().parents[1]))).resolve()
REQUIRED = [
    ".env.example", "backend/app/main.py", "backend/app/aloha.py",
    "backend/app/db.py", "backend/app/telegram.py",
    "frontend/index.html",
    "frontend/assets/js/app.js", "frontend/assets/css/app.css",
    "deploy/aloha-bot.service",
]
FINDINGS: list[dict[str, Any]] = []
CHECKS: list[dict[str, Any]] = []


def add_check(name: str, status: str, detail: str) -> None:
    CHECKS.append({"name": name, "status": status, "detail": detail})


def finding(severity: str, area: str, title: str, detail: str, fix: str, evidence: str = "") -> None:
    FINDINGS.append({
        "severity": severity, "area": area, "title": title,
        "detail": detail, "recommended_fix": fix, "evidence": evidence,
    })


def read(rel: str) -> str:
    path = ROOT / rel
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def run_command(name: str, args: list[str], timeout: int = 180) -> None:
    if not shutil.which(args[0]):
        add_check(name, "NOT_RUN", f"Comandă indisponibilă: {args[0]}")
        return
    try:
        proc = subprocess.run(args, cwd=ROOT, text=True, capture_output=True, timeout=timeout)
        output = (proc.stdout + "\n" + proc.stderr).strip()
        add_check(name, "PASS" if proc.returncode == 0 else "FAIL",
                  f"exit={proc.returncode}; " + output[-5000:])
        if proc.returncode:
            finding("HIGH", "tests", name + " a eșuat", output[-3000:],
                    "Corectează erorile indicate și rulează din nou auditul.")
    except subprocess.TimeoutExpired:
        add_check(name, "FAIL", f"Timeout după {timeout}s")
        finding("HIGH", "tests", name + " a depășit timpul",
                f"Comanda nu s-a terminat în {timeout}s.",
                "Identifică testul/blocajul și corectează-l.")


class MarkupInspector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: list[str] = []
        self.refs: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        data = dict(attrs)
        if data.get("id"):
            self.ids.append(str(data["id"]))
        for key in ("src", "href"):
            value = data.get(key)
            if value and str(value).startswith("/assets/"):
                self.refs.append((key, str(value).split("?", 1)[0]))


def static_audit() -> None:
    missing = [p for p in REQUIRED if not (ROOT / p).is_file()]
    add_check("Fișiere esențiale", "PASS" if not missing else "FAIL",
              "Toate prezente." if not missing else "Lipsesc: " + ", ".join(missing))
    if missing:
        finding("CRITICAL", "repository", "Fișiere esențiale lipsă",
                ", ".join(missing), "Restabilește fișierele lipsă înainte de orice deploy.")

    main = read("backend/app/main.py")
    live_worker = read("backend/app/live_worker.py")
    db = read("backend/app/db.py")
    telegram = read("backend/app/telegram.py")
    live_trading = read("backend/app/live_trading.py")
    frontend_js = read("frontend/assets/js/app.js")
    frontend_html = read("frontend/index.html")
    frontend_css = read("frontend/assets/css/app.css")
    service = read("deploy/aloha-bot.service")
    readme = read("README.md")
    api_doc = read("docs/dashboard-api.md")

    required_routes = [
        "/health", "/api/v1/dashboard", "/api/v1/integration/aloha/matches",
        "/api/v1/telegram/status",
        "/api/v1/bot/start", "/api/v1/bot/stop", "/ws/dashboard",
    ]
    absent = [route for route in required_routes if route not in main]
    add_check("Rute API", "PASS" if not absent else "FAIL",
              "Rutele cerute sunt declarate." if not absent else "Lipsesc: " + ", ".join(absent))
    if absent:
        finding("HIGH", "API", "Rute API lipsă", ", ".join(absent),
                "Implementează rutele sau actualizează contractul dacă au fost retrase.")

    public_paths = (
        "backend/app/polymarket.py",
        "backend/app/polymarket_discovery.py",
        "backend/app/polymarket_public_account.py",
        "backend/app/polymarket_sdk.py",
    )
    remaining_public = [path for path in public_paths if (ROOT / path).exists()]
    public_runtime_refs = any(token in main + live_worker + frontend_js
                              for token in ("PolymarketService", "PolymarketPublicSDK",
                                            "PolymarketPublicAccountSync", "get_match_state",
                                            "fetch_fee_info", "fetch_resolution"))
    public_removed = not remaining_public and not public_runtime_refs
    add_check("Polymarket public market stack removed", "PASS" if public_removed else "FAIL",
              f"remaining_files={remaining_public}; runtime_references={public_runtime_refs}")
    if not public_removed:
        finding("CRITICAL", "Polymarket public", "Au rămas componente sau legături publice",
                f"files={remaining_public}; runtime_references={public_runtime_refs}",
                "Elimină toate componentele publice și păstrează exclusiv integrarea privată Deposit Wallet.")

    # Connectivity checks for the remaining external integrations.
    writes_aloha = bool(re.search(r"service_checks[\s\S]{0,180}aloha_api|aloha_api[\s\S]{0,100}service_checks", main + db))
    writes_telegram = bool(re.search(r"service_checks[\s\S]{0,180}telegram|telegram[\s\S]{0,100}service_checks", main + db + telegram))
    add_check("Aloha API connectivity writer", "PASS" if writes_aloha else "FAIL",
              "Writer găsit." if writes_aloha else "Nu există actualizare de stare pentru aloha_api.")
    if not writes_aloha:
        finding("HIGH", "monitorizare", "Conectivitatea Aloha API rămâne permanent unknown",
                "Dashboard citește service_checks. Codul inspectat nu scrie status pentru aloha_api, nici la ingestie reușită.",
                "Înregistrează connected la ingestie reușită și degraded/disconnected pe baza unui heartbeat cu prag de expirare.")
    add_check("Telegram connectivity writer", "PASS" if writes_telegram else "NOT_IMPLEMENTED",
              "Writer găsit." if writes_telegram else "Telegram nu are integrare implementată; starea rămâne unknown.")
    if not writes_telegram:
        finding("INFO", "Telegram", "Integrarea Telegram nu este implementată",
                "Nu există writer de conectivitate Telegram în backend; documentația declară explicit că livrarea Telegram nu este implementată.",
                "Este o funcționalitate restantă, nu o eroare a funcționalității actuale. Implementarea trebuie planificată separat.")

    # Deployment template should not expose an admin dashboard on every interface.
    wildcard = bool(re.search(r"--host\s+(?:0\.0\.0\.0|\*)", service))
    add_check("Bind systemd", "FAIL" if wildcard else "PASS",
              "Service-ul ascultă pe toate interfețele." if wildcard else "Nu a fost găsit bind wildcard.")
    if wildcard:
        finding("HIGH", "securitate/deploy",
                "Template-ul systemd ar expune serviciul pe 0.0.0.0 dacă este instalat",
                "Fișierul deploy/aloha-bot.service pornește Uvicorn cu --host 0.0.0.0. Acest template nu dovedește bind-ul producției; dacă este instalat, endpoint-urile dashboard și rutele administrative devin accesibile pe toate interfețele.",
                "Leagă Uvicorn exclusiv de IP-ul Tailscale sau de localhost în spatele unui proxy privat; verifică firewall-ul și autentificarea rutelor administrative.",
                "deploy/aloha-bot.service: ExecStart")

    if "feat/backend-sqlite-foundation" in readme or "backend foundation is implemented" in readme:
        finding("MEDIUM", "documentație", "README este rămas în urmă față de aplicația curentă",
                "README descrie milestone-ul inițial și branch-ul feat/backend-sqlite-foundation, nu implementarea curentă cu integrare privată Deposit Wallet.",
                "Actualizează README cu branch-ul, funcțiile implementate, limitele reale și pașii curenți de pornire.")
    if "does not imply that these endpoints or integrations are already implemented" in api_doc:
        finding("MEDIUM", "documentație", "Contractul Dashboard API conține avertisment depășit",
                "Documentul spune că rutele descrise nu implică implementarea lor, deși main.py implementează deja mai multe dintre ele.",
                "Marchează fiecare rută implemented / partial / planned și sincronizează contractul cu codul.")

    html = read("frontend/index.html")
    inspector = MarkupInspector()
    try:
        inspector.feed(html)
        duplicates = sorted({x for x in inspector.ids if inspector.ids.count(x) > 1})
        missing_assets = [url for _, url in inspector.refs if not (ROOT / "frontend" / "assets" / url.removeprefix("/assets/")).is_file()]
        # The owner's own logo of the old interface: it may exist only on the server and is not a broken page.
        absent = [url for url in missing_assets if url == "/assets/images/connectivity/aloha-api.png"]
        missing_assets = [url for url in missing_assets if url not in absent]
        if absent:
            add_check("Poze doar pe server", "INFO", ", ".join(absent))
        add_check("Frontend HTML IDs/assets", "PASS" if not duplicates and not missing_assets else "FAIL",
                  f"ID-uri duplicate={duplicates}; assets lipsă={missing_assets}")
        if duplicates or missing_assets:
            finding("HIGH", "frontend", "Structură HTML invalidă",
                    f"ID-uri duplicate={duplicates}; assets lipsă={missing_assets}",
                    "Corectează ID-urile și referințele către resurse.")
    except Exception as exc:
        finding("HIGH", "frontend", "HTML parser error", str(exc), "Corectează index.html.")

    stop_method = next((n for n in ast.walk(ast.parse(main)) if isinstance(n, ast.AsyncFunctionDef) and n.name == "stop_bot"), None)
    db_can_stop = '"can_stop": bot["state"] in ("running", "stopping")' in db
    if stop_method and db_can_stop:
        finding("MEDIUM", "dashboard/START-STOP",
                "Dashboard-ul poate activa STOP, dar endpoint-ul STOP răspunde întotdeauna 409",
                "DB.dashboard() setează can_stop=true pentru state running/stopping, în timp ce stop_bot() respinge orice cerere cu HTTP 409. În starea normală stopped butonul rămâne dezactivat; este o contradicție latentă dacă starea devine running.",
                "Păstrează can_stop=false cât timp nu există worker de execuție sau implementează tranziția STOP înainte de a permite butonul.")

    js = ROOT / "frontend/assets/js/app.js"
    if js.is_file() and shutil.which("node"):
        run_command("JavaScript syntax", ["node", "--check", str(js)])
    else:
        add_check("JavaScript syntax", "NOT_RUN", "Node.js sau fișierul frontend lipsește.")

    # Secret scan reports locations only, never matched secret contents.
    secret_patterns = [
        re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._-]{24,}"),
        re.compile(r"\bsk-[A-Za-z0-9]{24,}"),
        re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    ]
    secret_hits = []
    for folder in ("backend", "frontend", "deploy", ".github"):
        for path in (ROOT / folder).rglob("*"):
            if not path.is_file() or path.suffix.lower() not in {".py", ".js", ".html", ".yml", ".yaml", ".service", ".json"}:
                continue
            try:
                for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                    if any(pattern.search(line) for pattern in secret_patterns):
                        secret_hits.append(f"{path.relative_to(ROOT)}:{number}")
            except (UnicodeDecodeError, OSError):
                continue
    add_check("Hardcoded secret scan", "FAIL" if secret_hits else "PASS",
              "Locații: " + ", ".join(secret_hits) if secret_hits else "Nu au fost detectate secrete după tiparele incluse.")
    if secret_hits:
        finding("CRITICAL", "securitate", "Posibile secrete hardcodate",
                ", ".join(secret_hits), "Revocă/rotește secretele afectate și mută-le în environment secrets.")

    installer_path = ROOT / "scripts" / "install-stake-settings-safe-stockholm.sh"
    installer = installer_path.read_text(encoding="utf-8") if installer_path.is_file() else ""
    retired_installer = read("scripts/install-laganenze-private-auth-stockholm.sh")
    syntax = subprocess.run(
        ["bash", "-n", str(installer_path)],
        capture_output=True, text=True,
    ) if installer_path.is_file() and shutil.which("bash") else None
    merge_at = installer.find("run_git merge --ff-only")
    deploy_flag_at = installer.find("DEPLOY_STARTED=1")
    exact_pin = (chr(36) + "{TARGET_SHA}") in installer and (chr(36) + "{EXPECTED_TARGET_SHA}") in installer
    rollback_before_merge = deploy_flag_at >= 0 and merge_at >= 0 and deploy_flag_at < merge_at
    deploy_section = installer[deploy_flag_at:merge_at] if rollback_before_merge else ""
    service_stopped_before_merge = 'systemctl stop "${SERVICE}"' in deploy_section
    installer_safe = bool(
        syntax is not None and syntax.returncode == 0
        and (chr(36) + "{TARGET_SHA}" + '" != "' + chr(36) + "{EXPECTED_TARGET_SHA}") in installer
        and merge_at >= 0 and deploy_flag_at >= 0 and deploy_flag_at < merge_at
        and service_stopped_before_merge
        and '"integrity_check"' in installer
        and '"quick_check"' in installer
        and "sha256sum -c database-backup.sha256" in installer
        and 'chmod 0600 "${BACKUP_DIR}/aloha-bot.sqlite3"' in installer
        and "LIVE_CONTROL_STATE_AFTER" in installer
        and "LIVE trebuie să fie stopped înainte de instalare" in installer
        and "LIVE_STATE_BEFORE_MERGE" in installer
        and "LIVE s-a schimbat înainte de înlocuirea fișierelor" in installer
        and 'stopped) ;;' in installer
        and "EXPECTED_DB_SCHEMA_VERSION=\"11\"" in installer
        and "max_buy_price_cents_x100" in installer
        and "min_sell_price_cents_x100" in installer
        and "SAVED_MAX_BUY_X100" in installer
        and "SAVED_MIN_SELL_X100" in installer
        and "old_buy_x100" in installer and "old_sell_x100" in installer
        and "STAKE_SETTINGS_BEFORE" in installer
        and "STAKE_SETTINGS_AFTER" in installer
        and '"${STAKE_SETTINGS_AFTER}" == "${STAKE_SETTINGS_BEFORE}"' in installer
        and "stake-settings.before.txt" in installer
        and "stake-settings.after.txt" in installer
        and 'SAVED_STAKE_MODE}" != "fixed"' in installer
        and 'SAVED_STAKE_AMOUNT}" != "1"' in installer
        and "UPDATE bot_settings SET max_buy_price_cents=?,stake_mode=?,stake_amount_usdc=?" in installer
        and "systemctl daemon-reload" not in installer
        and "ufw " not in installer.lower()
        and "setup_trading_approvals" not in installer
        and "/api/v1/bot/start" not in installer
        and "DEZACTIVAT" in retired_installer and "exit 1" in retired_installer
        and "ufw " not in retired_installer.lower()
        and "systemctl restart" not in retired_installer
    )
    backup_checks = (
        "integrity_check" in installer and "quick_check" in installer
        and "sha256sum -c database-backup.sha256" in installer
    )
    no_system_mutation = "ufw " not in installer.lower() and "systemctl daemon-reload" not in installer
    add_check(
        "Safe installer syntax, rollback and backup gates",
        "PASS" if installer_safe else "FAIL",
        f"bash -n={syntax.returncode if syntax else 'not-run'}; exact SHA pin={exact_pin}; rollback armed before merge={rollback_before_merge}; service stopped before file replacement={service_stopped_before_merge}; SQLite integrity/quick/hash checks={backup_checks}; stake settings snapshot+post-migration equality={'STAKE_SETTINGS_BEFORE' in installer and 'STAKE_SETTINGS_AFTER' in installer and 'stake-settings.before.txt' in installer and 'stake-settings.after.txt' in installer}; no firewall/systemd mutation={no_system_mutation}",
    )
    if not installer_safe:
        finding(
            "HIGH", "deployment/installer", "Instalatorul sigur nu trece verificările statice",
            f"bash -n output={syntax.stderr if syntax else 'bash or installer missing'}",
            "Corectează sintaxa, pin-ul exact, backup-ul și rollback-ul înainte de orice instalare.",
        )


def database_audit(db_path: Path) -> None:
    if not db_path.is_file():
        add_check("SQLite production integrity", "NOT_RUN", f"Baza de date nu există la {db_path}.")
        return
    try:
        uri = "file:" + str(db_path.resolve()) + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=5)
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        fk = conn.execute("PRAGMA foreign_key_check").fetchall()
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        expected = {"bot_state", "capital_state", "positions", "orders", "order_fills",
                    "capital_ledger", "operations", "service_checks", "selected_matches",
                    "match_feed_snapshots", "audit_log"}
        missing = sorted(expected - tables)
        add_check("SQLite integrity", "PASS" if integrity == "ok" and not fk and not missing else "FAIL",
                  f"integrity={integrity}; foreign_key_errors={len(fk)}; schema_version={version}; missing_tables={missing}")
        if integrity != "ok" or fk or missing:
            finding("CRITICAL", "database", "SQLite integrity/schema problem",
                    f"integrity={integrity}; FK errors={len(fk)}; missing tables={missing}",
                    "Oprește orice modificare de date, fă backup și repară schema/integritatea controlat.")
        if "service_checks" in tables:
            states = {r[0]: r[1] for r in conn.execute("SELECT service,status FROM service_checks")}
            for name in ("aloha_api", "telegram", "sqlite"):
                add_check("Service state " + name, "INFO", str(states.get(name, "unknown")))
    except Exception as exc:
        add_check("SQLite production integrity", "FAIL", f"{type(exc).__name__}: {exc}")
        finding("CRITICAL", "database", "Auditul SQLite nu a putut citi baza de date",
                str(exc), "Verifică permisiunile și starea bazei; nu modifica fișierul în timpul auditului.")


def systemd_audit() -> None:
    if not shutil.which("systemctl"):
        add_check("systemd service", "NOT_RUN", "systemctl indisponibil.")
        return
    try:
        active = subprocess.run(["systemctl", "is-active", "aloha-bot-api.service"],
                                text=True, capture_output=True, timeout=8)
        details = subprocess.run(["systemctl", "show", "aloha-bot-api.service",
                                  "--property=ExecStart", "--property=ActiveState", "--property=SubState"],
                                 text=True, capture_output=True, timeout=8)
        output = (details.stdout or "").strip()
        add_check("systemd service", "PASS" if active.returncode == 0 and active.stdout.strip() == "active" else "FAIL",
                  f"active={active.stdout.strip()}; {output}")
        if active.returncode != 0 or active.stdout.strip() != "active":
            finding("CRITICAL", "producție/systemd", "Serviciul Aloha-Bot nu este active",
                    output or active.stderr, "Verifică systemctl status și journalctl pentru cauza opririi.")
        if "--host 0.0.0.0" in output or "--host *" in output:
            finding("CRITICAL", "securitate/producție",
                    "Serviciul live ascultă pe toate interfețele",
                    output, "Leagă API-ul la interfața privată Tailscale sau localhost și verifică firewall-ul.")
    except Exception as exc:
        add_check("systemd service", "FAIL", f"{type(exc).__name__}: {exc}")
        finding("HIGH", "producție/systemd", "Nu s-a putut inspecta unitatea systemd",
                str(exc), "Rulează auditul cu permisiuni de citire systemd.")

def live_audit(base_url: str) -> None:
    import httpx
    import websockets

    base = base_url.rstrip("/")
    payloads: dict[str, Any] = {}
    for route in ("/health", "/api/v1/dashboard"):
        try:
            response = httpx.get(base + route, timeout=8.0, follow_redirects=False)
            add_check("HTTP " + route, "PASS" if response.status_code == 200 else "FAIL",
                      f"HTTP {response.status_code}; {response.text[:400]}")
            if response.status_code != 200:
                finding("HIGH", "producție/API", f"Endpoint {route} nu răspunde cu HTTP 200",
                        f"HTTP {response.status_code}", "Verifică serviciul, bind-ul, proxy-ul și logurile.")
            else:
                payloads[route] = response.json()
        except Exception as exc:
            add_check("HTTP " + route, "FAIL", f"{type(exc).__name__}: {exc}")
            finding("CRITICAL", "producție/API", f"Endpoint {route} inaccesibil",
                    str(exc), "Verifică serviciul și adresa API din rețeaua privată.")

    health = payloads.get("/health", {})
    health_ok = health.get("status") == "ok" and (health.get("database") or {}).get("status") == "connected"
    add_check("Live health payload", "PASS" if health_ok else "FAIL", json.dumps(health, ensure_ascii=False)[:500])
    if not health_ok:
        finding("CRITICAL", "producție/health", "Health endpoint nu confirmă baza de date conectată",
                json.dumps(health, ensure_ascii=False), "Verifică SQLite și starea aplicației.")

    dashboard = payloads.get("/api/v1/dashboard", {})
    expected = {"bot", "capital", "active_position", "next_match", "selected_matches", "operations", "connectivity"}
    missing = sorted(expected - set(dashboard))
    add_check("Live dashboard schema", "PASS" if not missing else "FAIL", f"Missing keys: {missing}")
    if missing:
        finding("HIGH", "producție/dashboard", "Snapshot-ul dashboard nu respectă contractul",
                f"Lipsesc câmpurile: {missing}", "Corectează DB.dashboard() și contractul API.")

    ws_url = ("wss://" if base.startswith("https://") else "ws://") + base.split("://", 1)[1] + "/ws/dashboard"
    async def probe_ws() -> str:
        async with websockets.connect(ws_url, open_timeout=8, close_timeout=2, max_size=2**20) as ws:
            message = await asyncio.wait_for(ws.recv(), timeout=8)
            data = json.loads(message)
            if data.get("type") != "dashboard" or not isinstance(data.get("data"), dict):
                raise ValueError("WebSocket did not send a dashboard snapshot.")
            return "initial dashboard snapshot received"
    try:
        detail = asyncio.run(probe_ws())
        add_check("Live dashboard WebSocket", "PASS", detail)
    except Exception as exc:
        add_check("Live dashboard WebSocket", "FAIL", f"{type(exc).__name__}: {exc}")
        finding("HIGH", "producție/WebSocket", "WebSocket dashboard nu livrează snapshot",
                str(exc), "Verifică ruta WS, proxy-ul și bucla de broadcast.");


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit complet Aloha-Bot (read-only).")
    parser.add_argument("--live", action="store_true", help="Testează API-ul live.")
    parser.add_argument("--base-url", default=os.getenv("ALOHABOT_AUDIT_BASE_URL", ""))
    parser.add_argument("--db-path", default=os.getenv("ALOHABOT_DB_PATH", "/var/lib/aloha-bot/aloha-bot.sqlite3"))
    parser.add_argument("--ci", action="store_true", help="Rulează compile, unit tests și verificările locale.")
    parser.add_argument("--output-dir", default=str(ROOT / "audit-output"))
    args = parser.parse_args()

    static_audit()
    if args.ci:
        run_command("Python compileall", [sys.executable, "-m", "compileall", "-q", "backend"])
        run_command("Backend unit tests", [sys.executable, "-m", "unittest", "discover", "-s", "backend/tests", "-v"])
    if args.live:
        systemd_audit()
        database_audit(Path(args.db_path))
        if args.base_url:
            live_audit(args.base_url)
        else:
            add_check("Live HTTP", "NOT_RUN", "Lipsește --base-url sau ALOHABOT_AUDIT_BASE_URL.")

    counts = {level: sum(1 for item in FINDINGS if item["severity"] == level)
              for level in ("CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO")}
    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "repository": str(ROOT),
        "mode": {"ci": args.ci, "live": args.live},
        "summary": {"checks": len(CHECKS), "findings": len(FINDINGS), "severity": counts},
        "checks": CHECKS,
        "findings": FINDINGS,
        "limitations": [
            "Un script nu poate demonstra absența tuturor bugurilor.",
            "Testele automate nu înlocuiesc testarea contului privat Deposit Wallet, a traseului de ingestie din sursa externă, a interfeței Safari/iPhone și a Telegram. AlohaScan rămâne exclusiv sursă externă; repository-ul și infrastructura sa nu sunt modificate.",
            "Nu se execută ordine și nu se modifică datele aplicației.",
        ],
    }
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "audit_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["# Aloha-Bot — raport audit", "", f"Generat UTC: {report['generated_at_utc']}", "",
             f"Verificări: {len(CHECKS)} | Probleme: {len(FINDINGS)}", "",
             "## Rezumat pe severitate"]
    lines += [f"- {key}: {value}" for key, value in counts.items()]
    lines += ["", "## Verificări"]
    lines += [f"- [{x['status']}] **{x['name']}** — {x['detail']}" for x in CHECKS]
    lines += ["", "## Probleme și corecții"]
    for item in FINDINGS:
        lines += ["", f"### [{item['severity']}] {item['area']} — {item['title']}",
                  item["detail"], "", "**Corecție:** " + item["recommended_fix"]]
        if item.get("evidence"):
            lines += ["", "**Dovadă:** " + item["evidence"]]
    lines += ["", "## Limite", *[f"- {x}" for x in report["limitations"]], ""]
    (out / "audit_report.md").write_text("\n".join(lines), encoding="utf-8")

    print("ALOHA-BOT FULL AUDIT")
    print(f"Checks: {len(CHECKS)} | Findings: {len(FINDINGS)}")
    print(" | ".join(f"{key}: {value}" for key, value in counts.items()))
    for item in FINDINGS:
        print(f"[{item['severity']}] {item['area']}: {item['title']}")
        print(f"  FIX: {item['recommended_fix']}")
    print(f"Reports: {out / 'audit_report.md'} ; {out / 'audit_report.json'}")
    return 1 if counts["CRITICAL"] or counts["HIGH"] else 0


if __name__ == "__main__":
    raise SystemExit(main())

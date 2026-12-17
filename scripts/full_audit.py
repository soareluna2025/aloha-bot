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
    "backend/app/db.py", "backend/app/polymarket.py", "backend/app/telegram.py",
    "backend/app/polymarket_discovery.py", "frontend/index.html",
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
    poly = read("backend/app/polymarket.py")
    discovery = read("backend/app/polymarket_discovery.py")
    db = read("backend/app/db.py")
    telegram = read("backend/app/telegram.py")
    service = read("deploy/aloha-bot.service")
    readme = read("README.md")
    api_doc = read("docs/dashboard-api.md")

    required_routes = [
        "/health", "/api/v1/dashboard", "/api/v1/integration/aloha/matches",
        "/api/v1/polymarket/status", "/api/v1/telegram/status", "/api/v1/polymarket/matches/{source_match_id}",
        "/api/v1/bot/start", "/api/v1/bot/stop", "/ws/dashboard",
    ]
    absent = [route for route in required_routes if route not in main]
    add_check("Rute API", "PASS" if not absent else "FAIL",
              "Rutele cerute sunt declarate." if not absent else "Lipsesc: " + ", ".join(absent))
    if absent:
        finding("HIGH", "API", "Rute API lipsă", ", ".join(absent),
                "Implementează rutele sau actualizează contractul dacă au fost retrase.")

    scope_ok = "ALLOWED_MARKET_SCOPE = \"over_0_5_goals_yes\"" in poly
    market_data_read_only = '"order_execution_enabled": False' in main
    add_check("Restricție piață și market-data read-only",
              "PASS" if scope_ok and market_data_read_only else "FAIL",
              f"Over 0.5 YES only={scope_ok}; market-data service read-only={market_data_read_only}")
    if not scope_ok or not market_data_read_only:
        finding("CRITICAL", "siguranță", "Restricția Over 0.5 YES / market-data read-only nu este confirmată",
                f"scope={scope_ok}; market_data_read_only={market_data_read_only}",
                "Păstrează numai piața Over 0.5 Goals YES și serviciul de market-data fără execuție.")

    live_worker_ok = (
        "class LiveTradingEngine" in live_worker
        and "async def run(" in live_worker
        and "async def preflight(" in live_worker
        and "LIVE_ENGINE = LiveTradingEngine" in main
        and "await LIVE_ENGINE.preflight()" in main
        and "engine_available=True" in main
    )
    add_check("LIVE worker și START cu preflight read-only",
              "PASS" if live_worker_ok else "FAIL",
              f"Worker integrat și preflight obligatoriu={live_worker_ok}")
    if not live_worker_ok:
        finding("HIGH", "LIVE execution", "Motorul LIVE nu este integrat complet",
                "Lipsește worker-ul sau ruta START nu îl protejează prin preflight read-only.",
                "Integrează worker-ul persistent și verificările read-only înainte de START.")

    live_arming_isolated = (
        "CREATE TABLE IF NOT EXISTS live_engine_control" in db
        and "DEFAULT 'stopped'" in db
        and "SELECT state FROM live_engine_control" in live_worker
        and "UPDATE live_engine_control SET state='running'" in main
        and "SELECT state FROM live_engine_control" in db
        and "FROM bot_state" not in live_worker
        and "UPDATE bot_state" not in live_worker
    )
    add_check("LIVE arming separat de starea legacy", 
              "PASS" if live_arming_isolated else "FAIL",
              f"Implicit stopped și fără dependență de bot_state legacy={live_arming_isolated}")
    if not live_arming_isolated:
        finding("CRITICAL", "LIVE safety", "LIVE poate fi armat de o stare legacy",
                "Starea PAPER/legacy nu este izolată de controlul persistent LIVE.",
                "Folosește un control LIVE separat, cu starea inițială stopped, armat doar de START explicit.")

    try:
        tree = ast.parse(poly)
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "PolymarketService")
        methods = {n.name: n for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        resync = methods.get("_resync_assets")
        resync_calls = [n for n in ast.walk(resync) if isinstance(n, ast.Call)
                        and isinstance(n.func, ast.Name) and n.func.id == "sync"] if resync else []
        add_check("WebSocket reconnect resync", "PASS" if resync_calls else "FAIL",
                  f"Apeluri către rutina internă sync(): {len(resync_calls)}")
        if not resync_calls:
            finding("CRITICAL", "Polymarket/WebSocket",
                    "Resincronizarea cărții după reconectarea WebSocket nu rulează",
                    "_resync_assets() definește funcția internă sync(), dar nu o apelează. După deconectare, _invalidate_quotes() invalidează cotațiile; reconnect-ul nu reîncarcă order book-ul.",
                    "Execută sync pentru fiecare asset_id (de ex. asyncio.gather cu semaphore), persistă cartea și confirmă cotația înainte de a o marca validă.",
                    "backend/app/polymarket.py:537-566")

        refresh = methods.get("refresh_match")
        refresh_text = ast.get_source_segment(poly, refresh) if refresh else ""

        sanitizer = methods.get("get_match_state")
        sanitizer_text = ast.get_source_segment(poly, sanitizer) if sanitizer else ""
        if sanitizer and "over_05_yes_best_ask_cents_exact" not in sanitizer_text:
            finding("CRITICAL", "Polymarket/API",
                    "Sanitizarea API nu elimină prețul exact din stările neconforme",
                    "get_match_state() elimină prețul rotunjit și cartea pentru status diferit de matched, dar nu elimină over_05_yes_best_ask_cents_exact. La meciuri finished/not_found sau market_access_blocked poate rămâne expusă o cotație veche.",
                    "Elimină toate câmpurile de cotație (book, best_ask rounded/exact, quote_valid, quote_connection și confirm timestamp) pentru orice stare diferită de matched; adaugă teste pentru finished, not_found și market_access_blocked.",
                    "backend/app/polymarket.py:410-435")

        if re.search(r"else\s*:\s*self\._set_connectivity\(\"connected\"", refresh_text):
            finding("MEDIUM", "monitorizare",
                    "Polymarket poate apărea connected fără o verificare de rețea în ciclul curent",
                    "Ramura else din refresh_match() marchează serviciul connected fără o cerere de rețea reușită în ciclul curent.",
                    "Actualizează connected numai după un răspuns de rețea reușit; păstrează timestamp-ul ultimei confirmări.")

        single_load_gate = re.search(
            r"if\s+state\.get\(\"status\"\)\s*==\s*\"matched\"\s+and\s+not\s+state\.get\(\"initial_book_loaded\"\)",
            refresh_text,
        )
        if refresh and single_load_gate:
            finding("CRITICAL", "Polymarket/REST",
                    "Nu există actualizare REST periodică a order book-ului pentru piețele deja încărcate",
                    "refresh_match() descarcă order book numai când initial_book_loaded este fals.",
                    "Citește CLOB la fiecare 10 secunde pentru piețele matched și invalidează cotația la eroare.",
                    "backend/app/polymarket.py:refresh_match")
        else:
            add_check("REST quote refresh", "PASS",
                      "refresh_match() nu condiționează citirea CLOB de initial_book_loaded; polling-ul se execută la fiecare ciclu.")

        sync_retry = len(re.findall(r"DISCOVERY_RETRY_SECONDS", poly + discovery))
        if sync_retry <= 1:
            finding("HIGH", "Polymarket/discovery",
                    "Intervalul de retry pentru descoperire nu este aplicat",
                    "DISCOVERY_RETRY_SECONDS este declarat, dar nu este folosit în logica de refresh. Pentru fixture-urile not_found/error, ciclul de 10 secunde poate repeta cererile de descoperire și interogările evenimentului secundar.",
                    "Persistă last_discovery_at_utc și nu repeta discovery înainte de 60 secunde; separă retry-ul discovery de polling-ul order book.",
                    "backend/app/polymarket.py:22,327-375; run():437-488")
        else:
            add_check("Discovery retry", "PASS", "Constanta de retry este folosită în cod.")

    except SyntaxError as exc:
        finding("CRITICAL", "cod", "AST parse error", str(exc), "Corectează sintaxa Python.")

    # Connectivity checks: only Polymarket currently writes its own status.
    writes_aloha = bool(re.search(r"service_checks[\s\S]{0,180}aloha_api|aloha_api[\s\S]{0,100}service_checks", main + poly + db))
    writes_telegram = bool(re.search(r"service_checks[\s\S]{0,180}telegram|telegram[\s\S]{0,100}service_checks", main + poly + db + telegram))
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

    if re.search(r"DISCOVERY_RETRY_SECONDS\s*=", poly) and poly.count("DISCOVERY_RETRY_SECONDS") == 1:
        add_check("Discovery retry constant", "FAIL", "Constanta este declarată, dar nefolosită.")

    # Deployment template should not expose an admin dashboard on every interface.
    wildcard = bool(re.search(r"--host\s+(?:0\.0\.0\.0|\*)", service))
    add_check("Bind systemd", "FAIL" if wildcard else "PASS",
              "Service-ul ascultă pe toate interfețele." if wildcard else "Nu a fost găsit bind wildcard.")
    if wildcard:
        finding("HIGH", "securitate/deploy",
                "Template-ul systemd ar expune serviciul pe 0.0.0.0 dacă este instalat",
                "Fișierul deploy/aloha-bot.service pornește Uvicorn cu --host 0.0.0.0. Acest template nu dovedește bind-ul producției; dacă este instalat, endpoint-urile dashboard, Polymarket status și refresh devin accesibile pe toate interfețele.",
                "Leagă Uvicorn exclusiv de IP-ul Tailscale sau de localhost în spatele unui proxy privat; verifică firewall-ul și autentificarea rutelor administrative.",
                "deploy/aloha-bot.service: ExecStart")

    if "feat/backend-sqlite-foundation" in readme or "backend foundation is implemented" in readme:
        finding("MEDIUM", "documentație", "README este rămas în urmă față de aplicația curentă",
                "README descrie milestone-ul inițial și branch-ul feat/backend-sqlite-foundation, nu implementarea curentă cu discovery și cotații Polymarket.",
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
        add_check("Frontend HTML IDs/assets", "PASS" if not duplicates and not missing_assets else "FAIL",
                  f"ID-uri duplicate={duplicates}; assets lipsă={missing_assets}")
        if duplicates or missing_assets:
            finding("HIGH", "frontend", "Structură HTML invalidă",
                    f"ID-uri duplicate={duplicates}; assets lipsă={missing_assets}",
                    "Corectează ID-urile și referințele către resurse.")
    except Exception as exc:
        finding("HIGH", "frontend", "HTML parser error", str(exc), "Corectează index.html.")

    if 'marketState.quote_valid !== false' in read("frontend/assets/js/app.js"):
        finding("HIGH", "frontend/Polymarket",
                "Frontend-ul acceptă o cotație fără confirmare explicită",
                "Condiția quote_valid !== false permite afișarea prețului și când quote_valid lipsește. Pentru o cotație executabilă trebuie cerut quote_valid === true.",
                "Schimbă condiția în quote_valid === true și afișează — pentru stări vechi sau neconfirmate.")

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
    installer_safe = bool(
        syntax is not None and syntax.returncode == 0
        and (chr(36) + "{TARGET_SHA}" + '" != "' + chr(36) + "{EXPECTED_TARGET_SHA}") in installer
        and merge_at >= 0 and deploy_flag_at >= 0 and deploy_flag_at < merge_at
        and '"integrity_check"' in installer
        and '"quick_check"' in installer
        and "sha256sum -c database-backup.sha256" in installer
        and 'chmod 0600 "${BACKUP_DIR}/aloha-bot.sqlite3"' in installer
        and "LIVE_CONTROL_STATE_AFTER" in installer
        and "EXPECTED_DB_SCHEMA_VERSION" in installer
        and "systemctl daemon-reload" not in installer
        and "ufw " not in installer.lower()
        and "setup_trading_approvals" not in installer
        and "/api/v1/bot/start" not in installer
        and "DEZACTIVAT" in retired_installer and "exit 1" in retired_installer
        and "ufw " not in retired_installer.lower()
        and "systemctl restart" not in retired_installer
    )
    rollback_before_merge = deploy_flag_at >= 0 and merge_at >= 0 and deploy_flag_at < merge_at
    backup_checks = (
        "integrity_check" in installer and "quick_check" in installer
        and "sha256sum -c database-backup.sha256" in installer
    )
    no_system_mutation = "ufw " not in installer.lower() and "systemctl daemon-reload" not in installer
    add_check(
        "Safe installer syntax, rollback and backup gates",
        "PASS" if installer_safe else "FAIL",
        f"bash -n={syntax.returncode if syntax else 'not-run'}; exact SHA pin={exact_pin}; rollback armed before merge={rollback_before_merge}; SQLite integrity/quick/hash checks={backup_checks}; no firewall/systemd mutation={no_system_mutation}",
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
                    "match_feed_snapshots", "audit_log", "polymarket_market_state"}
        missing = sorted(expected - tables)
        add_check("SQLite integrity", "PASS" if integrity == "ok" and not fk and not missing else "FAIL",
                  f"integrity={integrity}; foreign_key_errors={len(fk)}; schema_version={version}; missing_tables={missing}")
        if integrity != "ok" or fk or missing:
            finding("CRITICAL", "database", "SQLite integrity/schema problem",
                    f"integrity={integrity}; FK errors={len(fk)}; missing tables={missing}",
                    "Oprește orice modificare de date, fă backup și repară schema/integritatea controlat.")
        if "service_checks" in tables:
            states = {r[0]: r[1] for r in conn.execute("SELECT service,status FROM service_checks")}
            for name in ("polymarket", "aloha_api", "telegram", "sqlite"):
                add_check("Service state " + name, "INFO", str(states.get(name, "unknown")))
        if "polymarket_market_state" in tables:
            rows = conn.execute("SELECT source_match_id,state_json FROM polymarket_market_state").fetchall()
            bad_scope, forbidden, stale_invalid = [], [], []
            for source_id, raw in rows:
                try:
                    state = json.loads(raw)
                except Exception:
                    bad_scope.append(str(source_id))
                    continue
                if state.get("status") == "matched" and state.get("market_scope") != "over_0_5_goals_yes":
                    bad_scope.append(str(source_id))
                if any(k in state for k in ("no_asset_id", "no_token_id", "outcomes", "metadata")):
                    forbidden.append(str(source_id))
                if state.get("quote_valid") is False and (state.get("over_05_yes_best_ask_cents") is not None or state.get("book")):
                    stale_invalid.append(str(source_id))
            add_check("Polymarket stored-state safety", "PASS" if not (bad_scope or forbidden or stale_invalid) else "FAIL",
                      f"tracked={len(rows)}; invalid_scope={len(bad_scope)}; forbidden_fields={len(forbidden)}; invalid_quote_payload={len(stale_invalid)}")
            if bad_scope or forbidden or stale_invalid:
                finding("CRITICAL", "database/Polymarket", "Date Polymarket neconforme în SQLite",
                        f"scope={bad_scope}; forbidden={forbidden}; invalid_quote={stale_invalid}",
                        "Blochează expunerea cotațiilor neconforme și curăță datele după backup.")
        conn.close()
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
    for route in ("/health", "/api/v1/dashboard", "/api/v1/polymarket/status"):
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

    poly = payloads.get("/api/v1/polymarket/status", {})
    safety_ok = poly.get("mode") == "read_only" and poly.get("order_execution_enabled") is False
    bad_records = []
    forbidden = {"no_asset_id", "no_token_id", "outcomes", "metadata"}
    for item in poly.get("markets", []) if isinstance(poly.get("markets"), list) else []:
        if not isinstance(item, dict):
            bad_records.append("invalid_record")
            continue
        if item.get("status") == "matched" and item.get("market_scope") != "over_0_5_goals_yes":
            bad_records.append(str(item.get("source_match_id", "unknown")) + ":scope")
        if forbidden.intersection(item):
            bad_records.append(str(item.get("source_match_id", "unknown")) + ":forbidden_fields")
        if item.get("status") != "matched" and any(
            key in item for key in ("yes_asset_id", "book", "over_05_yes_best_ask_cents",
                                    "over_05_yes_best_ask_cents_exact")
        ):
            bad_records.append(str(item.get("source_match_id", "unknown")) + ":stale_quote")
    add_check("Live Polymarket scope", "PASS" if safety_ok and not bad_records else "FAIL",
              f"read_only={poly.get('mode')}; execution_disabled={poly.get('order_execution_enabled')}; invalid_records={bad_records}")
    if not safety_ok or bad_records:
        finding("CRITICAL", "producție/Polymarket", "Starea live Polymarket încalcă restricția de acces",
                f"safe_mode={safety_ok}; invalid_records={bad_records}",
                "Oprește expunerea cotațiilor neconforme și repară filtrarea/sanitizarea înainte de orice utilizare.")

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
            "Testele automate nu înlocuiesc testarea Polymarket live, a traseului de ingestie din sursa externă, a interfeței Safari/iPhone și a Telegram. AlohaScan rămâne exclusiv sursă externă; repository-ul și infrastructura sa nu sunt modificate.",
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
 + '{TARGET_SHA}" != "' + '
        and merge_at >= 0 and deploy_flag_at >= 0 and deploy_flag_at < merge_at
        and '"integrity_check"' in installer
        and '"quick_check"' in installer
        and "sha256sum -c database-backup.sha256" in installer
        and 'chmod 0600 "${BACKUP_DIR}/aloha-bot.sqlite3"' in installer
        and "LIVE_CONTROL_STATE_AFTER" in installer
        and "EXPECTED_DB_SCHEMA_VERSION" in installer
        and "systemctl daemon-reload" not in installer
        and "ufw " not in installer.lower()
        and "setup_trading_approvals" not in installer
        and "/api/v1/bot/start" not in installer
    )
    exact_pin = ("$" + "{TARGET_SHA}") in installer and ("$" + "{EXPECTED_TARGET_SHA}") in installer
    rollback_before_merge = deploy_flag_at >= 0 and merge_at >= 0 and deploy_flag_at < merge_at
    backup_checks = (
        "integrity_check" in installer and "quick_check" in installer
        and "sha256sum -c database-backup.sha256" in installer
    )
    no_system_mutation = "ufw " not in installer.lower() and "systemctl daemon-reload" not in installer
    add_check(
        "Safe installer syntax, rollback and backup gates",
        "PASS" if installer_safe else "FAIL",
        f"bash -n={syntax.returncode if syntax else 'not-run'}; exact SHA pin={exact_pin}; rollback armed before merge={rollback_before_merge}; SQLite integrity/quick/hash checks={backup_checks}; no firewall/systemd mutation={no_system_mutation}",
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
                    "match_feed_snapshots", "audit_log", "polymarket_market_state"}
        missing = sorted(expected - tables)
        add_check("SQLite integrity", "PASS" if integrity == "ok" and not fk and not missing else "FAIL",
                  f"integrity={integrity}; foreign_key_errors={len(fk)}; schema_version={version}; missing_tables={missing}")
        if integrity != "ok" or fk or missing:
            finding("CRITICAL", "database", "SQLite integrity/schema problem",
                    f"integrity={integrity}; FK errors={len(fk)}; missing tables={missing}",
                    "Oprește orice modificare de date, fă backup și repară schema/integritatea controlat.")
        if "service_checks" in tables:
            states = {r[0]: r[1] for r in conn.execute("SELECT service,status FROM service_checks")}
            for name in ("polymarket", "aloha_api", "telegram", "sqlite"):
                add_check("Service state " + name, "INFO", str(states.get(name, "unknown")))
        if "polymarket_market_state" in tables:
            rows = conn.execute("SELECT source_match_id,state_json FROM polymarket_market_state").fetchall()
            bad_scope, forbidden, stale_invalid = [], [], []
            for source_id, raw in rows:
                try:
                    state = json.loads(raw)
                except Exception:
                    bad_scope.append(str(source_id))
                    continue
                if state.get("status") == "matched" and state.get("market_scope") != "over_0_5_goals_yes":
                    bad_scope.append(str(source_id))
                if any(k in state for k in ("no_asset_id", "no_token_id", "outcomes", "metadata")):
                    forbidden.append(str(source_id))
                if state.get("quote_valid") is False and (state.get("over_05_yes_best_ask_cents") is not None or state.get("book")):
                    stale_invalid.append(str(source_id))
            add_check("Polymarket stored-state safety", "PASS" if not (bad_scope or forbidden or stale_invalid) else "FAIL",
                      f"tracked={len(rows)}; invalid_scope={len(bad_scope)}; forbidden_fields={len(forbidden)}; invalid_quote_payload={len(stale_invalid)}")
            if bad_scope or forbidden or stale_invalid:
                finding("CRITICAL", "database/Polymarket", "Date Polymarket neconforme în SQLite",
                        f"scope={bad_scope}; forbidden={forbidden}; invalid_quote={stale_invalid}",
                        "Blochează expunerea cotațiilor neconforme și curăță datele după backup.")
        conn.close()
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
    for route in ("/health", "/api/v1/dashboard", "/api/v1/polymarket/status"):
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

    poly = payloads.get("/api/v1/polymarket/status", {})
    safety_ok = poly.get("mode") == "read_only" and poly.get("order_execution_enabled") is False
    bad_records = []
    forbidden = {"no_asset_id", "no_token_id", "outcomes", "metadata"}
    for item in poly.get("markets", []) if isinstance(poly.get("markets"), list) else []:
        if not isinstance(item, dict):
            bad_records.append("invalid_record")
            continue
        if item.get("status") == "matched" and item.get("market_scope") != "over_0_5_goals_yes":
            bad_records.append(str(item.get("source_match_id", "unknown")) + ":scope")
        if forbidden.intersection(item):
            bad_records.append(str(item.get("source_match_id", "unknown")) + ":forbidden_fields")
        if item.get("status") != "matched" and any(
            key in item for key in ("yes_asset_id", "book", "over_05_yes_best_ask_cents",
                                    "over_05_yes_best_ask_cents_exact")
        ):
            bad_records.append(str(item.get("source_match_id", "unknown")) + ":stale_quote")
    add_check("Live Polymarket scope", "PASS" if safety_ok and not bad_records else "FAIL",
              f"read_only={poly.get('mode')}; execution_disabled={poly.get('order_execution_enabled')}; invalid_records={bad_records}")
    if not safety_ok or bad_records:
        finding("CRITICAL", "producție/Polymarket", "Starea live Polymarket încalcă restricția de acces",
                f"safe_mode={safety_ok}; invalid_records={bad_records}",
                "Oprește expunerea cotațiilor neconforme și repară filtrarea/sanitizarea înainte de orice utilizare.")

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
            "Testele automate nu înlocuiesc testarea Polymarket live, a traseului de ingestie din sursa externă, a interfeței Safari/iPhone și a Telegram. AlohaScan rămâne exclusiv sursă externă; repository-ul și infrastructura sa nu sunt modificate.",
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
 + '{EXPECTED_TARGET_SHA') in installer
        and merge_at >= 0 and deploy_flag_at >= 0 and deploy_flag_at < merge_at
        and '"integrity_check"' in installer
        and '"quick_check"' in installer
        and "sha256sum -c database-backup.sha256" in installer
        and 'chmod 0600 "${BACKUP_DIR}/aloha-bot.sqlite3"' in installer
        and "LIVE_CONTROL_STATE_AFTER" in installer
        and "EXPECTED_DB_SCHEMA_VERSION" in installer
        and "systemctl daemon-reload" not in installer
        and "ufw " not in installer.lower()
        and "setup_trading_approvals" not in installer
        and "/api/v1/bot/start" not in installer
    )
    exact_pin = ("$" + "{TARGET_SHA}") in installer and ("$" + "{EXPECTED_TARGET_SHA}") in installer
    rollback_before_merge = deploy_flag_at >= 0 and merge_at >= 0 and deploy_flag_at < merge_at
    backup_checks = (
        "integrity_check" in installer and "quick_check" in installer
        and "sha256sum -c database-backup.sha256" in installer
    )
    no_system_mutation = "ufw " not in installer.lower() and "systemctl daemon-reload" not in installer
    add_check(
        "Safe installer syntax, rollback and backup gates",
        "PASS" if installer_safe else "FAIL",
        f"bash -n={syntax.returncode if syntax else 'not-run'}; exact SHA pin={exact_pin}; rollback armed before merge={rollback_before_merge}; SQLite integrity/quick/hash checks={backup_checks}; no firewall/systemd mutation={no_system_mutation}",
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
                    "match_feed_snapshots", "audit_log", "polymarket_market_state"}
        missing = sorted(expected - tables)
        add_check("SQLite integrity", "PASS" if integrity == "ok" and not fk and not missing else "FAIL",
                  f"integrity={integrity}; foreign_key_errors={len(fk)}; schema_version={version}; missing_tables={missing}")
        if integrity != "ok" or fk or missing:
            finding("CRITICAL", "database", "SQLite integrity/schema problem",
                    f"integrity={integrity}; FK errors={len(fk)}; missing tables={missing}",
                    "Oprește orice modificare de date, fă backup și repară schema/integritatea controlat.")
        if "service_checks" in tables:
            states = {r[0]: r[1] for r in conn.execute("SELECT service,status FROM service_checks")}
            for name in ("polymarket", "aloha_api", "telegram", "sqlite"):
                add_check("Service state " + name, "INFO", str(states.get(name, "unknown")))
        if "polymarket_market_state" in tables:
            rows = conn.execute("SELECT source_match_id,state_json FROM polymarket_market_state").fetchall()
            bad_scope, forbidden, stale_invalid = [], [], []
            for source_id, raw in rows:
                try:
                    state = json.loads(raw)
                except Exception:
                    bad_scope.append(str(source_id))
                    continue
                if state.get("status") == "matched" and state.get("market_scope") != "over_0_5_goals_yes":
                    bad_scope.append(str(source_id))
                if any(k in state for k in ("no_asset_id", "no_token_id", "outcomes", "metadata")):
                    forbidden.append(str(source_id))
                if state.get("quote_valid") is False and (state.get("over_05_yes_best_ask_cents") is not None or state.get("book")):
                    stale_invalid.append(str(source_id))
            add_check("Polymarket stored-state safety", "PASS" if not (bad_scope or forbidden or stale_invalid) else "FAIL",
                      f"tracked={len(rows)}; invalid_scope={len(bad_scope)}; forbidden_fields={len(forbidden)}; invalid_quote_payload={len(stale_invalid)}")
            if bad_scope or forbidden or stale_invalid:
                finding("CRITICAL", "database/Polymarket", "Date Polymarket neconforme în SQLite",
                        f"scope={bad_scope}; forbidden={forbidden}; invalid_quote={stale_invalid}",
                        "Blochează expunerea cotațiilor neconforme și curăță datele după backup.")
        conn.close()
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
    for route in ("/health", "/api/v1/dashboard", "/api/v1/polymarket/status"):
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

    poly = payloads.get("/api/v1/polymarket/status", {})
    safety_ok = poly.get("mode") == "read_only" and poly.get("order_execution_enabled") is False
    bad_records = []
    forbidden = {"no_asset_id", "no_token_id", "outcomes", "metadata"}
    for item in poly.get("markets", []) if isinstance(poly.get("markets"), list) else []:
        if not isinstance(item, dict):
            bad_records.append("invalid_record")
            continue
        if item.get("status") == "matched" and item.get("market_scope") != "over_0_5_goals_yes":
            bad_records.append(str(item.get("source_match_id", "unknown")) + ":scope")
        if forbidden.intersection(item):
            bad_records.append(str(item.get("source_match_id", "unknown")) + ":forbidden_fields")
        if item.get("status") != "matched" and any(
            key in item for key in ("yes_asset_id", "book", "over_05_yes_best_ask_cents",
                                    "over_05_yes_best_ask_cents_exact")
        ):
            bad_records.append(str(item.get("source_match_id", "unknown")) + ":stale_quote")
    add_check("Live Polymarket scope", "PASS" if safety_ok and not bad_records else "FAIL",
              f"read_only={poly.get('mode')}; execution_disabled={poly.get('order_execution_enabled')}; invalid_records={bad_records}")
    if not safety_ok or bad_records:
        finding("CRITICAL", "producție/Polymarket", "Starea live Polymarket încalcă restricția de acces",
                f"safe_mode={safety_ok}; invalid_records={bad_records}",
                "Oprește expunerea cotațiilor neconforme și repară filtrarea/sanitizarea înainte de orice utilizare.")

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
            "Testele automate nu înlocuiesc testarea Polymarket live, a traseului de ingestie din sursa externă, a interfeței Safari/iPhone și a Telegram. AlohaScan rămâne exclusiv sursă externă; repository-ul și infrastructura sa nu sunt modificate.",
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

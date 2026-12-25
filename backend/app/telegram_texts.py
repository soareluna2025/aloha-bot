"""Telegram message texts agreed with the owner. Standard library only.

Telegram HTML: every value that comes from outside goes through ``html.escape``.
"""
from __future__ import annotations

import html
import os
import re
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

START_TITLE, STOP_TITLE = "🟢 <b>BOT PORNIT</b>", "🛑 <b>BOT OPRIT</b>"
_LIVE = {"live", "half_time", "interrupted"}
# Filled in just before sending; carries the least the wallet must hold for the reading to be believed.
BALANCE_TOKEN = re.compile(r"\n\[\[BALANCE:([0-9.]+)\]\]")


def number(value: Decimal, places: int = 2) -> str:
    """7.390000 -> 7,39 (rounded, Romanian decimal comma)."""
    return f"{value:.{places}f}".replace(".", ",")


def money(value: Decimal, *, sign: bool = False) -> str:
    rounded = value.quantize(Decimal("0.01"))
    mark = "−" if rounded < 0 else "+" if sign else ""
    return f"{mark}{number(abs(rounded))} $"


def cents(price: Decimal) -> str:
    text = f"{price * 100:.2f}".rstrip("0").rstrip(".")
    return text.replace(".", ",") + "¢"


def clock(value: Any) -> str:
    """Hour and minute in the owner's time zone (Sweden unless configured otherwise)."""
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    try:
        zone: Any = ZoneInfo(os.getenv("ALOHABOT_TELEGRAM_TIMEZONE", "Europe/Stockholm"))
    except (ZoneInfoNotFoundError, ValueError):
        zone = timezone.utc
    return parsed.astimezone(zone).strftime("%H:%M")


def match_title(name: str) -> str:
    return html.escape(re.sub(r"\s+(?:vs\.?|-)\s+", " – ", str(name or "Meci"), count=1))


def match_moment(match: dict[str, Any] | None) -> str | None:
    """"Minut 23' · scor 0–0", from the latest AlohaScan data; None when it is not known."""
    if not isinstance(match, dict) or str(match.get("status")) not in _LIVE:
        return None
    parts = []
    if match.get("status") == "half_time":
        parts.append("Pauză")
    elif isinstance(match.get("minute"), int):
        parts.append(f"Minut {match['minute']}'")
    score = match.get("score") if isinstance(match.get("score"), dict) else {}
    if isinstance(score.get("home"), int) and isinstance(score.get("away"), int):
        parts.append(f"scor {score['home']}–{score['away']}")
    return " · ".join(parts) or None


def _lines(*items: str | None) -> str:
    return "\n".join(item for item in items if item)


def buy_message(*, name: str, invested: Decimal, price: Decimal, shares: Decimal, at_utc: str,
                match: dict[str, Any] | None = None, follow_up: bool = False) -> str:
    return _lines(
        "🟢 <b>CUMPĂRARE · BUY</b>",
        f"<b>{match_title(name)}</b>",
        "Completare · totalul poziției:" if follow_up else None,
        f"Investit: <b>{money(invested)}</b>",
        f"Preț: {cents(price)} · {number(shares)} shares",
        match_moment(match),
        f"Ora {clock(at_utc)}",
    )


def sell_message(*, name: str, received: Decimal, price: Decimal, shares: Decimal, at_utc: str,
                 cost: Decimal | None, entry_price: Decimal | None, remaining: Decimal,
                 outside: bool = False, follow_up: bool = False, expected_balance: Decimal | None = None) -> str:
    profit = None
    if cost is not None and cost > 0:
        result = received - cost
        share = (result / cost * 100).quantize(Decimal("0.1"))
        percent = ("−" if share < 0 else "+") + number(abs(share), 1).removesuffix(",0")
        profit = f"Profit: <b>{money(result, sign=True)} ({percent}%)</b>"
    return _lines(
        "🔴 <b>VÂNZARE · SELL</b>",
        f"<b>{match_title(name)}</b>",
        "Vândut în afara botului" if outside else None,
        "Completare · totalul vânzării:" if follow_up else None,
        profit,
        f"Cumpărat {cents(entry_price)} → vândut {cents(price)}" if entry_price else f"Vândut la {cents(price)}",
        f"Vândut parțial: {number(shares)} din {number(shares + remaining)} shares" if remaining >= Decimal("0.01") else None,
        f"Încasat: {money(received)}",
    ) + balance_line(received, expected_balance) + f"\nOra {clock(at_utc)}"


def balance_line(received: Decimal, expected: Decimal | None = None) -> str:
    """Placeholder with the least the wallet must show: Polymarket may still answer with the
    balance from before the sale, and an old amount must not be presented as the new one."""
    least = max(received, expected or Decimal("0")) - Decimal("0.05")
    return f"\n[[BALANCE:{max(least, Decimal('0')):.2f}]]"


def with_balance(text: str, balance: Decimal | None) -> str:
    """Put the wallet balance in, or drop the line when it is unknown or older than the sale."""
    def line(found: re.Match[str]) -> str:
        if balance is None or balance < Decimal(found.group(1)):
            return ""
        return f"\nSold cont: <b>{money(balance)}</b>"
    return BALANCE_TOKEN.sub(line, text)


def start_message(*, buy_price: Decimal, sell_price: Decimal, stake: Decimal | None, minute: int,
                  matches: int, position: str | None) -> str:
    amount = "tot soldul" if stake is None else number(stake).removesuffix(",00") + " $"
    listed = "1 meci" if matches == 1 else f"{matches} meciuri" if matches % 100 < 20 and matches else f"{matches} de meciuri"
    return _lines(
        START_TITLE,
        f"BUY {cents(buy_price)} · SELL {cents(sell_price)} · STAKE {amount}",
        f"Exclude la minutul {minute} · {listed} în listă",
        f"Poziție deschisă: <b>{match_title(position)}</b>" if position else None,
    ) + "\n[[BALANCE:0]]"


def stop_message(*, position: str | None, selling: bool) -> str:
    if position is None:
        details = "Nicio poziție deschisă"
    else:
        details = f"Poziție deschisă: <b>{match_title(position)}</b>\n" + (
            "Ordinul de vânzare rămâne în Polymarket" if selling
            else "⚠️ Nu există ordin de vânzare în Polymarket")
    return _lines(STOP_TITLE, details) + "\n[[BALANCE:0]]"


def withdrawal_message(wallet: str, amount: Decimal, *, arrived: bool) -> str:
    """Telegram has no text colour, so the green circle marks the amount."""
    text = number(amount).removesuffix(",00")
    return _lines(
        f"💸💸💸 <b>{html.escape(wallet)}</b> 🟢 <b>{text}$</b> 💸💸💸",
        "✅ Banii au ajuns" if arrived else "⏳ Trimis, aștept confirmarea",
    )


def alert(icon: str, title: str, *lines: str | None, commands: tuple[str, ...] = ()) -> str:
    """The common shape of every warning. ``lines`` are HTML; escape outside values with ``safe``."""
    text = _lines(f"{icon} <b>{title}</b>", *lines)
    if commands:
        steps = "\n\n".join(f"Comanda {index}:\n<code>{html.escape(command, quote=False)}</code>"
                            for index, command in enumerate(commands, 1))
        text += "\n\nRulează în Termius (doar citesc) și trimite rezultatul. Atinge o comandă ca să o copiezi.\n\n" + steps
    return text


def safe(value: Any, limit: int = 300) -> str:
    return html.escape(str(value)[:limit], quote=False)


def plain(text: str) -> str:
    """The same message without formatting, for when Telegram refuses the HTML."""
    return html.unescape(re.sub(r"</?(?:b|code)>", "", text))


def _bold_match(name: str | None) -> str | None:
    return f"<b>{match_title(name)}</b>" if name else None


# ---- orders -----------------------------------------------------------------------------------

def _reason(text: str) -> str:
    lowered = text.casefold()
    for needle, meaning in (
        ("not enough balance", "sold sau permisiune insuficientă"), ("minimum", "sub minimul Polymarket"),
        ("min size", "sub minimul Polymarket"), ("tick", "preț neacceptat de piață"),
        ("orderbook", "piața nu mai acceptă ordine"), ("closed", "piața este închisă"),
        ("restricted", "Polymarket nu permite tranzacții de pe server"),
    ):
        if needle in lowered:
            return f"{meaning} ({safe(text)})"
    return safe(text)


def order_rejected(side: str, name: str | None, reason: str, *, attempt: int = 1, attempts: int = 3) -> str:
    if side != "BUY":
        following = "Botul încearcă din nou singur"
    elif attempt < attempts:
        following = f"Încercarea {attempt} din {attempts}, botul mai încearcă"
    else:
        following = f"Au fost {attempts} încercări, botul trece la alt meci"
    return alert("❌", f"ORDIN RESPINS · {side}", _bold_match(name), f"Motiv: {_reason(reason)}", following)


def _order_size(shares: Any, price: Any) -> str | None:
    try:
        return f"{number(Decimal(str(shares)))} shares la {cents(Decimal(str(price)))}"
    except (ArithmeticError, ValueError):
        return None


def order_uncertain(side: str, name: str | None, reason: str, *, shares: Any = None, price: Any = None) -> str:
    return alert("⚠️", f"ORDIN INCERT · {side}", _bold_match(name), _order_size(shares, price),
                 f"Motiv: {_reason(reason)}", "Botul verifică singur în aproximativ 2 minute")


def order_unresolved(side: str, name: str | None, commands: tuple[str, ...], *, shares: Any = None, price: Any = None) -> str:
    return alert("🚨", f"ORDIN NECLARIFICAT · {side}", _bold_match(name), _order_size(shares, price),
                 "Botul nu a putut afla ce s-a întâmplat cu ordinul și nu cumpără alt meci până atunci.",
                 "Verifică ordinul în Polymarket.", commands=commands)


def order_resolved(side: str, name: str | None, *, found: bool) -> str:
    return alert("✅", f"ORDIN CLARIFICAT · {side}", _bold_match(name),
                 "Există în Polymarket, botul îl urmărește" if found else "Nu a ajuns în Polymarket, botul continuă")


# ---- end of a position ------------------------------------------------------------------------

def _total_result(result: Decimal, invested: Decimal) -> str:
    share = (result / invested * 100).quantize(Decimal("0.1")) if invested > 0 else Decimal("0")
    percent = ("−" if share < 0 else "+") + number(abs(share), 1).removesuffix(",0")
    return f"{money(result, sign=True)} ({percent}%)"


def position_won(name: str, payout: Decimal, invested: Decimal, sold_net: Decimal, at_utc: str,
                 expected_balance: Decimal | None = None) -> str:
    return _lines("🏆 <b>POZIȚIE CÂȘTIGATĂ</b>", _bold_match(name),
                  f"Profit: <b>{_total_result(payout + sold_net - invested, invested)}</b>",
                  f"Încasat: {money(payout)}") + (
        balance_line(payout, expected_balance) + f"\nOra {clock(at_utc)}")


def position_lost(name: str, invested: Decimal, sold_net: Decimal, at_utc: str) -> str:
    return _lines("🔻 <b>POZIȚIE PIERDUTĂ</b>", _bold_match(name),
                  f"Rezultat: <b>{_total_result(sold_net - invested, invested)}</b>",
                  "Meciul s-a terminat fără gol") + f"\n[[BALANCE:0]]\nOra {clock(at_utc)}"


def position_aligned(name: str, before: Decimal, after: Decimal, commands: tuple[str, ...]) -> str:
    return alert("🔒", "POZIȚIE CORECTATĂ", _bold_match(name),
                 f"Din {number(before)} în {number(after)} shares, cât este în portofel",
                 "Nu am găsit vânzarea, deci profitul nu este calculat.", commands=commands)


def redeem_retry(name: str) -> str:
    return alert("🔁", "ÎNCASARE RELUATĂ", _bold_match(name),
                 "Prima încercare nu a trecut, iar shares sunt încă în portofel.",
                 "Botul încasează din nou. Dacă este oprit, încasează după START.")


# ---- engine errors ----------------------------------------------------------------------------

_ERRORS = {  # reason: (explanation, whether server commands help)
    "server_ip_geoblock": ("Polymarket nu permite tranzacții de pe server.", True),
    "closed_only_mode": ("Contul Polymarket poate doar să vândă, nu să cumpere.", True),
    "trading_approvals_missing": ("Lipsesc aprobările de tranzacționare ale contului.", True),
    "untracked_open_orders": ("Ai în Polymarket ordine puse de mână. Botul nu cumpără cât timp există.", False),
    "untracked_positions_or_share_mismatch": (
        "Ai în Polymarket o poziție pe care botul nu o are în evidență. Botul nu cumpără cât timp există.", False),
    "relayer_key_missing_redeem_waiting": ("Poziția este câștigată, dar lipsește cheia pentru încasare.", True),
    "redeem_outcome_unknown": ("Încasarea a fost trimisă, dar răspunsul s-a pierdut. Botul verifică singur în Polymarket.", False),
    "redeem_unproven": ("Nu găsesc nici încasarea, nici shares în portofel. Botul nu cumpără. Verifică în Polymarket.", True),
    "market_resolved_without_clear_winner": ("Piața s-a închis fără un câștigător clar. Verifică în Polymarket.", True),
}
_ERROR_PREFIXES = (
    ("preflight_", "Contul Polymarket nu a putut fi verificat."),
    ("entry_plan_", "Cumpărarea nu a putut fi calculată pentru acest meci."),
    ("cancel_", "Ordinul de cumpărare nu a putut fi anulat."),
    ("sync_", "Poziția nu a putut fi comparată cu Polymarket."),
)
_ERROR_TITLES = {"safety_block": ("⛔", "AUTOMATIZARE BLOCATĂ"), "position_blocked": ("🔒", "POZIȚIE DE VERIFICAT"),
                 "order_failed": ("❌", "ORDIN NEANULAT")}


def engine_error(option: str | None, reason: str, name: str | None, commands: tuple[str, ...]) -> str:
    icon, title = _ERROR_TITLES.get(str(option), ("⚠️", "EROARE BOT"))
    if reason in _ERRORS:
        explanation, useful = _ERRORS[reason]
        return alert(icon, title, _bold_match(name), explanation, commands=commands if useful else ())
    explanation = next((text for prefix, text in _ERROR_PREFIXES if reason.startswith(prefix)),
                       "Un pas al botului a eșuat. Botul încearcă din nou singur.")
    return alert(icon, title, _bold_match(name), explanation, f"Detaliu tehnic: {safe(reason)}", commands=commands)


# ---- connections and server -------------------------------------------------------------------

def connection_down(name: str, explanation: str, lasted: str, commands: tuple[str, ...],
                    state: str = "CĂZUT") -> str:
    return alert("🔴", f"{name} · {state}", explanation, f"De {lasted}", commands=commands)


def connection_up(name: str, lasted: str) -> str:
    return alert("🟢", f"{name} · RESTABILIT", f"Întrerupere: {lasted}")


def funds_low(balance: Decimal, needed: Decimal) -> str:
    return alert("💰", "FONDURI INSUFICIENTE", f"Sold cont: <b>{money(balance)}</b>", f"Necesar: {money(needed)}",
                 "Botul nu poate cumpăra.")


def balance_changed(gap: Decimal, balance: Decimal) -> str:
    return alert("⚖️", "SOLD SCHIMBAT", f"Diferență: <b>{money(gap, sign=True)}</b>", f"Sold cont: <b>{money(balance)}</b>",
                 "Nu vine de la bot. Poate fi o depunere, o retragere sau un pariu pus de tine. "
                 "Dacă nu, verifică în Polymarket.")


# ---- match list -------------------------------------------------------------------------------

def queue_low(remaining: int) -> str:
    left = ("Nu a mai rămas niciun meci în listă" if remaining == 0 else "În listă a rămas 1 meci" if remaining == 1
            else f"În listă au rămas {remaining} meciuri")
    return alert("📋", "LISTA SE TERMINĂ", left, "Pregătește următoarele meciuri.")


def name_learned(title: str, learned: str) -> str:
    return alert("🔗", "NUME ASOCIAT AUTOMAT", _bold_match(title), safe(learned), "Verifică în Polymarket.")


def no_event(title: str, candidates: list[str]) -> str:
    return alert("🔍", "FĂRĂ EVENIMENT POLYMARKET", _bold_match(title), "La aceeași oră există:",
                 *(f"• {safe(item)}" for item in candidates[:15]),
                 "Dacă unul este meciul tău, apasă pe el.")

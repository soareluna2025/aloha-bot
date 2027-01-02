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


def owner_zone() -> Any:
    """The owner's time zone: Sweden unless configured otherwise."""
    try:
        return ZoneInfo(os.getenv("ALOHABOT_TELEGRAM_TIMEZONE", "Europe/Stockholm"))
    except (ZoneInfoNotFoundError, ValueError):
        return timezone.utc


def clock(value: Any) -> str:
    """Hour and minute in the owner's time zone (Sweden unless configured otherwise)."""
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(owner_zone()).strftime("%H:%M")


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


def who(bot: str | None, title: str) -> str:
    """"Bot A · CUMPĂRARE"; a bet from before the bots keeps the plain title."""
    return f"{html.escape(bot)} · {title}" if bot else title


def buy_message(*, name: str, invested: Decimal, price: Decimal, shares: Decimal, at_utc: str,
                match: dict[str, Any] | None = None, follow_up: bool = False, bot: str | None = None) -> str:
    return _lines(
        f"🟢 <b>{who(bot, 'CUMPĂRARE' if bot else 'CUMPĂRARE · BUY')}</b>",
        f"<b>{match_title(name)}</b>",
        "Completare · totalul poziției:" if follow_up else None,
        f"Investit: <b>{money(invested)}</b>",
        f"Preț: {cents(price)} · {number(shares)} shares",
        match_moment(match),
        f"Ora {clock(at_utc)}",
    )


def sell_message(*, name: str, received: Decimal, price: Decimal, shares: Decimal, at_utc: str,
                 cost: Decimal | None, entry_price: Decimal | None, remaining: Decimal,
                 outside: bool = False, follow_up: bool = False, expected_balance: Decimal | None = None,
                 bot: str | None = None) -> str:
    profit = None
    if cost is not None and cost > 0:
        result = received - cost
        share = (result / cost * 100).quantize(Decimal("0.1"))
        percent = ("−" if share < 0 else "+") + number(abs(share), 1).removesuffix(",0")
        profit = f"Profit: <b>{money(result, sign=True)} ({percent}%)</b>"
    return _lines(
        f"🔴 <b>{who(bot, 'VÂNZARE' if bot else 'VÂNZARE · SELL')}</b>",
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


def start_message(*, buy_prices: list[Decimal], sell_price: Decimal, first_minute: int, minute: int,
                  matches: int, bots: list[tuple[str, Decimal, Decimal | None]], bets: list[tuple[str | None, str]]) -> str:
    """``bots``: the ones switched on (name, free money, fixed stake); ``bets``: (bot, match)."""
    low, high = min(buy_prices), max(buy_prices)
    listed = "1 meci" if matches == 1 else f"{matches} meciuri" if matches % 100 < 20 and matches else f"{matches} de meciuri"
    return _lines(
        START_TITLE,
        "BUY " + (cents(low) if low == high else f"{cents(low)}–{cents(high)} după λ") + f" · SELL {cents(sell_price)}",
        *(f"{html.escape(name)}: {money(free)} liberi · miza "
          + ("tot soldul lui" if stake is None else number(stake).removesuffix(",00") + " $") for name, free, stake in bots),
        None if bots else "Niciun bot nu este pornit: nu cumpără nimic",
        f"Cumpără între minutele {first_minute} și {minute} · {listed} în listă",
        *(f"{who(bot, 'pariu deschis')}: <b>{match_title(name)}</b>" for bot, name in bets),
    ) + "\n[[BALANCE:0]]"


def stop_message(*, bets: list[tuple[str | None, str, bool]]) -> str:
    """``bets``: (bot, match, whether its SELL waits in Polymarket)."""
    details = [f"{who(bot, 'pariu deschis')}: <b>{match_title(name)}</b>\n" + (
        "Ordinul de vânzare rămâne în Polymarket" if selling
        else "⚠️ Nu există ordin de vânzare în Polymarket") for bot, name, selling in bets]
    return _lines(STOP_TITLE, *(details or ["Nicio poziție deschisă"])) + "\n[[BALANCE:0]]"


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


def order_rejected(side: str, name: str | None, reason: str, *, attempt: int = 1, attempts: int = 3,
                   bot: str | None = None) -> str:
    if side != "BUY":
        following = "Botul încearcă din nou singur"
    elif attempt < attempts:
        following = f"Încercarea {attempt} din {attempts}, botul mai încearcă"
    else:
        following = f"Au fost {attempts} încercări, botul trece la alt meci"
    return alert("❌", who(bot, f"ORDIN RESPINS · {side}"), _bold_match(name), f"Motiv: {_reason(reason)}", following)


def _order_size(shares: Any, price: Any) -> str | None:
    try:
        return f"{number(Decimal(str(shares)))} shares la {cents(Decimal(str(price)))}"
    except (ArithmeticError, ValueError):
        return None


def order_uncertain(side: str, name: str | None, reason: str, *, shares: Any = None, price: Any = None,
                    bot: str | None = None) -> str:
    return alert("⚠️", who(bot, f"ORDIN INCERT · {side}"), _bold_match(name), _order_size(shares, price),
                 f"Motiv: {_reason(reason)}", "Botul verifică singur în aproximativ 2 minute")


def order_unresolved(side: str, name: str | None, commands: tuple[str, ...], *, shares: Any = None, price: Any = None,
                     bot: str | None = None) -> str:
    return alert("🚨", who(bot, f"ORDIN NECLARIFICAT · {side}"), _bold_match(name), _order_size(shares, price),
                 "Botul nu a putut afla ce s-a întâmplat cu ordinul și nu cumpără alt meci până atunci.",
                 "Verifică ordinul în Polymarket.", commands=commands)


def order_resolved(side: str, name: str | None, *, found: bool, bot: str | None = None) -> str:
    return alert("✅", who(bot, f"ORDIN CLARIFICAT · {side}"), _bold_match(name),
                 "Există în Polymarket, botul îl urmărește" if found else "Nu a ajuns în Polymarket, botul continuă")


# ---- end of a position ------------------------------------------------------------------------

def _total_result(result: Decimal, invested: Decimal) -> str:
    share = (result / invested * 100).quantize(Decimal("0.1")) if invested > 0 else Decimal("0")
    percent = ("−" if share < 0 else "+") + number(abs(share), 1).removesuffix(",0")
    return f"{money(result, sign=True)} ({percent}%)"


def position_won(name: str, payout: Decimal, invested: Decimal, sold_net: Decimal, at_utc: str,
                 expected_balance: Decimal | None = None, bot: str | None = None) -> str:
    return _lines(f"🏆 <b>{who(bot, 'POZIȚIE CÂȘTIGATĂ')}</b>", _bold_match(name),
                  f"Profit: <b>{_total_result(payout + sold_net - invested, invested)}</b>",
                  f"Încasat: {money(payout)}") + (
        balance_line(payout, expected_balance) + f"\nOra {clock(at_utc)}")


def position_half(name: str, payout: Decimal, invested: Decimal, sold_net: Decimal, at_utc: str,
                  expected_balance: Decimal | None = None, bot: str | None = None) -> str:
    return _lines(f"↩️ <b>{who(bot, 'MECI ANULAT')}</b>", _bold_match(name),
                  f"Rezultat: <b>{_total_result(payout + sold_net - invested, invested)}</b>",
                  f"Polymarket a plătit 50¢ pe acțiune: {money(payout)}") + (
        balance_line(payout, expected_balance) + f"\nOra {clock(at_utc)}")


def position_lost(name: str, invested: Decimal, sold_net: Decimal, at_utc: str, bot: str | None = None) -> str:
    return _lines(f"🔻 <b>{who(bot, 'POZIȚIE PIERDUTĂ')}</b>", _bold_match(name),
                  f"Rezultat: <b>{_total_result(sold_net - invested, invested)}</b>",
                  "Meciul s-a terminat fără gol") + f"\n[[BALANCE:0]]\nOra {clock(at_utc)}"


def position_aligned(name: str, before: Decimal, after: Decimal, commands: tuple[str, ...],
                     bot: str | None = None) -> str:
    return alert("🔒", who(bot, "POZIȚIE CORECTATĂ"), _bold_match(name),
                 f"Din {number(before)} în {number(after)} shares, cât este în portofel",
                 "Nu am găsit vânzarea, deci profitul nu este calculat.", commands=commands)


def trade_failed(side: str, name: str, shares: Decimal, price: Decimal, amount: Decimal, *, bought: bool, over: bool,
                 bot: str | None = None) -> str:
    if over:
        result = "Pariul este deja încheiat. Evidența este corectată."
    elif side == "BUY":
        result = f"{money(amount)} s-au întors la bot." + ("" if bought else " Meciul nu se mai cumpără.")
    else:
        result = "Acțiunile s-au întors în pariu. Botul le vinde din nou."
    return alert("↩️", who(bot, f"TRANZACȚIE ANULATĂ · {side}"), _bold_match(name),
                 f"Polymarket a anulat-o: {_order_size(shares, price)}", result)


def redeem_retry(name: str, bot: str | None = None) -> str:
    return alert("🔁", who(bot, "ÎNCASARE RELUATĂ"), _bold_match(name),
                 "Prima încercare nu a trecut, iar shares sunt încă în portofel.",
                 "Botul încasează din nou. Dacă este oprit, încasează după START.")


# ---- engine errors ----------------------------------------------------------------------------

_ERRORS = {  # reason: (explanation, whether server commands help)
    "server_ip_geoblock": ("Polymarket nu permite tranzacții de pe server.", True),
    "closed_only_mode": ("Contul Polymarket poate doar să vândă, nu să cumpere.", True),
    "trading_approvals_missing": ("Lipsesc aprobările de tranzacționare ale contului.", True),
    "untracked_open_orders": ("Ai în Polymarket ordine puse de mână. Niciun bot nu cumpără cât timp există.", False),
    "untracked_positions_or_share_mismatch": (
        "Ai în Polymarket o poziție pe care nu a deschis-o niciun bot. Niciun bot nu cumpără cât timp există.", False),
    "relayer_key_missing_redeem_waiting": ("Poziția este câștigată, dar lipsește cheia pentru încasare.", True),
    "redeem_outcome_unknown": ("Încasarea a fost trimisă, dar răspunsul s-a pierdut. Botul verifică singur în Polymarket.", False),
    "redeem_unproven": ("Nu găsesc nici încasarea, nici shares în portofel. Acest bot nu cumpără. Verifică în Polymarket.", True),
    "shares_missing_result_unknown": (
        "Shares nu mai sunt în portofel, iar rezultatul nu este cunoscut. Poziția rămâne deschisă și acest bot nu cumpără.", True),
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


def engine_error(option: str | None, reason: str, name: str | None, commands: tuple[str, ...],
                 bot: str | None = None) -> str:
    icon, title = _ERROR_TITLES.get(str(option), ("⚠️", "EROARE BOT"))
    title = who(bot, title)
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


def bot_stake_problem(bot: str, free: Decimal, stake: Decimal | None, *, below_minimum: bool = False) -> str:
    """Told once; the bot starts again by itself when it has the money."""
    chosen = "tot soldul lui" if stake is None else money(stake)
    return alert("💰", who(bot, "NU POATE CUMPĂRA"), f"Bani liberi: <b>{money(free)}</b> · miza: {chosen}",
                 "Miza este sub minimul Polymarket." if below_minimum else "Banii lui nu ajung pentru miză.",
                 "Dă-i bani sau schimbă miza în Setări. Ceilalți boți continuă.")


def bot_program_done(bot: str, why: str, *, open_bet: bool = False) -> str:
    return alert("🛑", who(bot, "OPRIT"), safe(why[:1].upper() + why[1:]),
                 "Pariul deschis merge până la capăt." if open_bet else None,
                 "Cumpără din nou doar după ce îl pornești tu.")


def bots_money_short(missing: Decimal) -> str:
    return alert("⛔", "NICIUN BOT NU CUMPĂRĂ", f"În cont sunt cu <b>{money(missing)}</b> mai puțin decât ai dat boților.",
                 "Poate fi o retragere sau un pariu pus de tine.",
                 "Ia din banii unui bot în Setări, ca suma boților să încapă în cont. Pariurile deschise continuă.")


def bots_money_restored() -> str:
    return alert("✅", "BANII BOȚILOR SUNT DIN NOU ACOPERIȚI", "Boții pot cumpăra.")


def balance_changed(gap: Decimal, balance: Decimal) -> str:
    return alert("⚖️", "SOLD SCHIMBAT", f"Diferență: <b>{money(gap, sign=True)}</b>", f"Sold cont: <b>{money(balance)}</b>",
                 "Nu vine de la bot. Poate fi o depunere, o retragere sau un pariu pus de tine. "
                 "Dacă nu, verifică în Polymarket.")


# ---- match list -------------------------------------------------------------------------------

def name_learned(title: str, learned: str) -> str:
    return alert("🔗", "NUME ASOCIAT AUTOMAT", _bold_match(title), safe(learned), "Verifică în Polymarket.")


def no_event(title: str, candidates: list[str]) -> str:
    return alert("🔍", "FĂRĂ EVENIMENT POLYMARKET", _bold_match(title), "La aceeași oră există:",
                 *(f"• {safe(item)}" for item in candidates[:15]),
                 "Dacă unul este meciul tău, apasă pe el.")

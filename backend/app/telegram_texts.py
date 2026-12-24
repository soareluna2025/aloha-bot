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
                 outside: bool = False, follow_up: bool = False) -> str:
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
    ) + f"\n[[BALANCE:{max(received - Decimal('0.01'), Decimal('0')):.2f}]]" + f"\nOra {clock(at_utc)}"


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


def sample_control() -> str:
    start = start_message(buy_price=Decimal("0.84"), sell_price=Decimal("0.99"), stake=Decimal("5"), minute=65,
                          matches=11, position=None)
    return "\n\n".join(with_balance(item, Decimal("7.32")) for item in (
        start, stop_message(position=None, selling=False), stop_message(position="Echipa A vs Echipa B", selling=True)))


def withdrawal_message(wallet: str, amount: Decimal, *, arrived: bool) -> str:
    """Telegram has no text colour, so the green circle marks the amount."""
    text = number(amount).removesuffix(",00")
    return _lines(
        f"💸💸💸 <b>{html.escape(wallet)}</b> 🟢 <b>{text}$</b> 💸💸💸",
        "✅ Banii au ajuns" if arrived else "⏳ Trimis, aștept confirmarea",
    )


def sample_withdrawal() -> str:
    return "\n\n".join((withdrawal_message("Wirex", Decimal("102"), arrived=False),
                        withdrawal_message("Exodus", Decimal("102"), arrived=True)))


def sample_buy(at_utc: str) -> str:
    return buy_message(name="Echipa A vs Echipa B", invested=Decimal("6.7988"), price=Decimal("0.92"),
                       shares=Decimal("7.39"), at_utc=at_utc,
                       match={"status": "live", "minute": 23, "score": {"home": 0, "away": 0}})


def sample_sell(at_utc: str) -> str:
    return with_balance(sell_message(
        name="Echipa A vs Echipa B", received=Decimal("7.3161"), price=Decimal("0.99"), shares=Decimal("7.39"),
        at_utc=at_utc, cost=Decimal("6.7988"), entry_price=Decimal("0.92"), remaining=Decimal("0"),
    ), Decimal("7.32"))

"""What the dashboard shows for each bot and for the money nobody has. Reads only."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from . import bots
from .telegram_texts import owner_zone

ALERTS = {"funds": "Banii lui nu ajung pentru miză.", "minimum": "Miza este sub minimul Polymarket."}
BLOCKERS = {
    "untracked_open_orders": "Există în cont un ordin pe care nu l-a pus niciun bot.",
    "untracked_positions_or_share_mismatch": "Există în cont o poziție pe care nu a deschis-o niciun bot.",
    "bots_money_short": "Contul nu mai acoperă banii boților.",
    "unverified": "Contul nu poate fi verificat acum.",
}

PROBLEMS = {*ALERTS.values(), *BLOCKERS.values()}


def _amount(value: Any) -> Decimal | None:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() else None


def _money(value: Decimal | None) -> float | None:
    return None if value is None else round(float(value), 6)


def unbooked(listed: list[dict[str, Any]], account: dict[str, Any]) -> Decimal:
    """The most that bets may already have paid into the account without the books knowing it.

    Shares gone from the wallet while the books still hold them are a sale (or a win paid out) being recorded.
    On 1 January 2027 such a sale waited 17 minutes: its 8.68 $ looked unallocated, were given to a bot, and
    were then counted once more as the bet's own. Until it is booked, that money belongs to the bot of the bet.
    """
    positions = (account.get("account_data") or {}).get("positions") or {}
    items = positions.get("items")
    if items is None or positions.get("status") == "not_synced" or (positions.get("count") or 0) > len(items):
        return Decimal("0")  # the wallet's shares are not all known
    wallet, result = _wallet_values(account), Decimal("0")
    for bot in listed:
        if bot["bet"] is not None:
            held = wallet.get(str(bot["bet"]["asset_id"]), (Decimal("0"),))[0]
            gone = Decimal(str(bot["bet"]["filled_shares"] or 0)) - held
            if gone > bots.TOLERANCE:
                result += gone  # a share never pays more than 1 $
    return result


def _wallet_values(account: dict[str, Any]) -> dict[str, tuple[Decimal, Decimal | None, bool]]:
    """asset id -> (shares, value now, still worth something) from the account reading."""
    result = {}
    for item in ((account.get("account_data") or {}).get("positions") or {}).get("items") or []:
        asset = str(item.get("asset_id") or item.get("asset") or item.get("token_id") or "")
        size = _amount(item.get("current_size", item.get("size")))
        if asset and size:
            value = next((_amount(item.get(key)) for key in ("current_value", "currentValue", "value")
                          if _amount(item.get(key)) is not None), None)
            result[asset] = (size, value, bool(value))
    return result


def _state(bot: dict[str, Any], *, running: bool, blocker: str | None, now: datetime) -> tuple[str, str]:
    """(state, one short line)."""
    if bot["bet"] is not None:
        if not bot["bet"]["bought_at_utc"]:
            return "order", "Ordin pus, așteaptă să cumpere" if bot["enabled"] else "Oprit: anulează ordinul"
        return "bet", "" if bot["enabled"] else "Oprit: duce pariul la capăt, apoi nu mai cumpără"
    if not bot["enabled"]:
        return "off", "Oprit"
    if blocker:
        return "waiting", BLOCKERS.get(blocker, BLOCKERS["unverified"])
    if bot["alert"] or bot["free"] < bots.needed(bot):
        return "waiting", ALERTS.get(bot["alert"] or "funds", ALERTS["funds"])
    if not running:
        return "waiting", "Așteaptă START"
    if bots.waits(bot, now):
        begins = datetime.fromisoformat(bot["run_from_utc"].replace("Z", "+00:00")).astimezone(owner_zone())
        later = begins.date() > now.astimezone(owner_zone()).date()
        return "waiting", f"Pornește {'mâine ' if later else ''}la {begins:%H:%M}"
    return "free", "Caută cel mai bun meci"


def screen(
    database: Any, account: dict[str, Any], money: bots.Account, now: datetime, *,
    running: bool, blocker: str | None, bet_matches: list[dict[str, Any]],
    sell_cents: float,
) -> dict[str, Any]:
    """{"bots": [...], "split": {...}}: sum of the balances + unallocated = the whole account."""
    data = account.get("account_data") or {}
    cash = _amount((data.get("balance") or {}).get("total"))
    wallet = _wallet_values(account)
    with database.connection() as conn:
        listed = bots.listing(conn)
        money.observe(conn, cash, (account.get("connection") or {}).get("checked_at_utc"))
        left = money.unallocated(conn)
    if left is not None and left > 0:
        left = max(Decimal("0"), left - unbooked(listed, account))
    # Money that left the account: known as soon as the reading is believed, not after the Telegram message.
    short = left is not None and not money.settling and left < -bots.TOLERANCE
    if short:
        blocker = blocker or "bots_money_short"
    elif blocker == "bots_money_short" and not money.settling:
        blocker = None  # already put right by the owner; the engine sees it at its next pass
    ours, result = set(), []
    for bot in listed:
        bet, view = bot["bet"], None
        in_bet = Decimal("0")
        if bet is not None:
            asset, shares = str(bet["asset_id"]), Decimal(str(bet["filled_shares"] or 0))
            ours.add(asset)
            seen = wallet.get(asset)
            price = seen[1] / seen[0] if seen and seen[1] is not None else None
            in_bet = shares * price if price is not None else bet["cost"]
            match = next((item for item in bet_matches if item.get("position_id") == bet["id"]), None)
            view = {"match": match, "name": bet["match_name"], "shares": float(shares), "cost_usdc": _money(bet["cost"]),
                    "value_usdc": _money(in_bet), "now_cents": round(float(price * 100), 2) if price is not None else None,
                    "bought_cents": (match or {}).get("bought_cents"), "sell_cents": sell_cents}
        state, note = _state(bot, running=running, blocker=blocker, now=now)
        result.append({
            "id": bot["id"], "name": bot["name"], "enabled": bot["enabled"], "state": state, "note": note,
            "stake_mode": bot["stake_mode"], "stake_amount_usdc": int(bot["stake_amount_usdc"]),
            "balance_usdc": _money(bot["free"] + in_bet), "free_usdc": _money(bot["free"] - bot["reserved"]),
            "in_bet_usdc": _money(in_bet + bot["reserved"]), "earned_usdc": _money(bot["earned"] + in_bet),
            "problem": note in PROBLEMS,
            "program": {"from": bots.hour(bot["from_minute"]), "to": bots.hour(bot["to_minute"]),
                        "stop_wins": bot["stop_wins"], "wins": bot["wins"], "stopped": bot["stopped_why"]},
            "bet": view})
    outside = sum((value[1] for asset, value in wallet.items() if asset not in ours and value[1]), Decimal("0"))
    return {"bots": result, "split": {
        # What can be given, and what lies in bets that no bot placed.
        "unallocated_usdc": _money(left), "outside_usdc": _money(outside), "short": short,
        "settling": money.settling}}

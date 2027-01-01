"""One short Romanian line telling the owner what the bot is doing or what stops it."""

from __future__ import annotations

from typing import Any

from .entry_choice import entry_rank

_BLOCKERS = {
    "polymarket_available_balance_empty": "nu sunt bani în cont",
    "polymarket_allowance_zero": "contul nu are permisiunea de cheltuire",
    "polymarket_allowance_unverified": "permisiunea de cheltuire nu este verificată",
    "polymarket_balance_not_synced": "soldul nu este sincronizat",
    "polymarket_positions_not_synced": "pozițiile nu sunt sincronizate",
    "polymarket_orders_not_synced": "ordinele nu sunt sincronizate",
    "polymarket_activity_not_synced": "activitatea contului nu este sincronizată",
    "polymarket_not_authenticated": "contul Polymarket nu este autentificat",
    "real_order_execution_not_enabled": "execuția reală este oprită",
}

_REASONS = {
    "eligible": "urmează să parieze pe el",
    "match_not_live": "așteaptă să înceapă",
    "score_not_0_0": "scorul nu mai este 0-0",
    "score_channel_down": "canalul de scor Polymarket nu răspunde",
    "red_card_present": "are cartonaș roșu",
    "red_card_data_missing": "lipsesc datele despre cartonașe",
    "minute_limit_reached": "a trecut de minutul setat",
    "minute_too_early": "așteaptă minutul de la care cumpără",
    "action_missing": "nu are statistici live",
    "action_not_sent": "AlohaScan nu trimite încă acțiunea din ultimele 10 minute",
    "action_collecting": "se adună date pentru ultimele 10 minute",
    "no_action_now": "fără acțiune acum",
    "waiting_for_second_match": "așteaptă al doilea meci, cel mult 60 de secunde",
    "alone_without_enough_action": "singurul meci bun, așteaptă mai multă acțiune",
    "match_data_stale_or_unsynchronized": "Aloha nu a trimis date noi",
    "fee_schedule_unknown": "comisionul pieței nu poate fi verificat",
    "entry_price_above_configured_limit": "prețul este prea sus față de BUY",
    "stake_below_polymarket_minimum": "suma este sub minimul Polymarket",
    "entry_plan_ValueError": "banii botului nu ajung pentru miză",
    "event_not_found": "nu există pe Polymarket",
    "over_0_5_market_not_found": "nu are piața Over 0.5",
    "event_ambiguous": "nu poate fi identificat sigur pe Polymarket",
    "market_not_accepting_orders": "piața este închisă",
    "market_closed_or_status_unknown": "piața este închisă",
    "market_quote_stale_or_unsynchronized": "cotația nu este proaspătă",
    "ask_depth_missing": "nu sunt oferte de vânzare",
    "market_quote_not_websocket_valid": "prețul live nu a sosit încă",
    "execution_disabled_dry_run": "execuția reală este oprită",
}


def _names(match: dict[str, Any]) -> str:
    return " – ".join(str((match.get(side) or {}).get("name") or "?") for side in ("home", "away"))


def _bet_note(bot: dict[str, Any]) -> str:
    match = bot["bet"].get("match") or {}
    title = _names(match) if match else str(bot["bet"].get("name") or bot["name"])
    if bot.get("state") == "order":
        return f"{title}: ordin pus, așteaptă să cumpere."
    score = match.get("score") or {}
    goal = any(int(score.get(side) or 0) > 0 for side in ("home", "away"))
    return f"{title}: " + ("s-a dat gol, așteaptă banii." if goal else "are pariu, așteaptă golul.")


def bot_note(
    *, state: str, blockers: list[str], gate_blocker: str | None,
    decisions: dict[str, dict[str, Any]], matches: list[dict[str, Any]],
    orders: list[dict[str, Any]], bots: list[dict[str, Any]], wallet_blocker: str | None = None,
) -> str:
    """``bots``: the list the dashboard shows (bots_screen.py)."""
    if state == "starting":
        return "Se verifică contul înainte de pornire."
    if state == "stopping":
        return "Se oprește: anulează ordinul de cumpărare."
    if state != "running":
        if not blockers:
            return ""
        reasons = dict.fromkeys(
            _BLOCKERS.get(code, "contul Polymarket nu este gata") for code in blockers)
        return "START blocat: " + ", ".join(reasons) + "."
    unsure = next((item for item in orders if str(item.get("status")) == "submission_unknown"), None)
    if unsure:
        return f"{unsure.get('bot_name') or 'Bot'}: ordin incert, verifică în Polymarket."
    if gate_blocker:
        return "Polymarket nu permite tranzacționarea acum."
    busy = [bot for bot in bots if bot.get("bet")]
    if wallet_blocker:
        return {"untracked_open_orders": "Nu cumpără: există un ordin în cont pe care nu l-a pus niciun bot.",
                "bots_money_short": "Nu cumpără: în cont sunt mai puțini bani decât ai dat boților.",
                }.get(wallet_blocker, "Nu cumpără: există o poziție în cont pe care nu a deschis-o niciun bot.")
    free = [bot for bot in bots if bot.get("enabled") and not bot.get("bet")]
    if not free:
        if not busy:
            return "Niciun bot nu este pornit: nu se cumpără nimic."
        if len(busy) > 1:
            return f"{len(busy)} pariuri: fiecare bot își urmărește meciul."
        return _bet_note(busy[0])
    if all(bot.get("problem") for bot in free):
        return f"{free[0]['name']}: {free[0]['note'].rstrip('.')}."
    if not matches:
        return "Așteaptă meciuri: Aloha le trimite când sunt live."
    # Every match is checked; report the one closest to a BUY, not simply the first in the list.
    def closeness(item: dict[str, Any]) -> int:
        entry = decisions.get(str(item.get("source_match_id") or ""))
        if entry is None:
            return 3
        reason = str(entry.get("reason") or "")
        if reason in ("waiting_for_second_match", "alone_without_enough_action"):
            return -1
        if reason in ("match_not_live",):
            return 2
        return 1 if reason in ("score_not_0_0", "red_card_present", "minute_limit_reached", "minute_too_early",
                               "action_missing", "action_not_sent", "action_collecting", "no_action_now") else 0

    # Equally close: the one the bot takes first.
    match = min(matches, key=lambda item: (closeness(item), *entry_rank(item)))
    decision = decisions.get(str(match.get("source_match_id") or ""))
    if decision is None:
        return "Verifică meciurile."
    reason = str(decision.get("reason") or "")
    checked = sum(1 for item in matches if str(item.get("source_match_id") or "") in decisions)
    total = f" (verificate {checked} meciuri)" if checked > 1 else ""
    return f"{_names(match)}: {_REASONS.get(reason, 'nu îndeplinește condițiile')}{total}."

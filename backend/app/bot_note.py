"""One short Romanian line telling the owner what the bot is doing or what stops it."""

from __future__ import annotations

from typing import Any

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
    "eligible": "îndeplinește condițiile",
    "match_not_live": "așteaptă să înceapă",
    "score_not_0_0": "scorul nu mai este 0-0",
    "red_card_present": "are cartonaș roșu",
    "red_card_data_missing": "lipsesc datele despre cartonașe",
    "minute_limit_reached": "a trecut de minutul setat",
    "match_data_stale_or_unsynchronized": "Aloha nu a trimis date noi",
    "ask_already_at_or_below_limit": "prețul este deja la BUY sau sub el",
    "entry_price_above_configured_limit": "prețul este prea sus față de BUY",
    "stake_below_polymarket_minimum": "suma este sub minimul Polymarket",
    "entry_plan_ValueError": "soldul nu ajunge pentru STAKE",
    "event_not_found": "nu există pe Polymarket",
    "over_0_5_market_not_found": "nu are piața Over 0.5",
    "event_ambiguous": "nu poate fi identificat sigur pe Polymarket",
    "market_not_accepting_orders": "piața este închisă",
    "market_closed_or_status_unknown": "piața este închisă",
    "market_quote_stale_or_unsynchronized": "cotația nu este proaspătă",
    "ask_depth_missing": "nu sunt oferte de vânzare",
    "execution_disabled_dry_run": "execuția reală este oprită",
}


def _side(order: dict[str, Any]) -> str:
    return str(order.get("side") or "").upper()


def bot_note(
    *, state: str, blockers: list[str], gate_blocker: str | None,
    decisions: dict[str, dict[str, Any]], matches: list[dict[str, Any]],
    orders: list[dict[str, Any]], has_position: bool,
) -> str:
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
    if any(str(item.get("status")) == "submission_unknown" for item in orders):
        return "Ordin incert: verifică în Polymarket."
    if any(_side(item) == "BUY" for item in orders):
        return "Ordinul de cumpărare este pus și așteaptă."
    if has_position:
        return "Are o poziție deschisă: nu cumpără alt meci până se închide."
    if gate_blocker:
        return "Polymarket nu permite tranzacționarea acum."
    if not matches:
        return "Nu are niciun meci în listă."
    match = matches[0]
    decision = decisions.get(str(match.get("source_match_id") or ""))
    if decision is None:
        return "Verifică meciurile."
    names = " – ".join(str((match.get(side) or {}).get("name") or "?") for side in ("home", "away"))
    reason = str(decision.get("reason") or "")
    return f"{names}: {_REASONS.get(reason, 'nu îndeplinește condițiile')}."

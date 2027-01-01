"""START and STOP messages, filled in from the bot's own database.

A problem while collecting the details must never cost the message itself, so both functions
fall back to the plain headline.
"""
from __future__ import annotations

import logging
from datetime import datetime
from decimal import Decimal
from typing import Any

from . import bots, telegram_texts
from .match_eligibility import within_selection_window

LOGGER = logging.getLogger(__name__)


def _open_bets(database: Any) -> list[dict[str, Any]]:
    return [item for item in database.live_open_positions()
            if Decimal(str(item.get("filled_shares") or "0")) > 0]


def started(database: Any, now: datetime) -> str:
    try:
        settings = database.get_bot_settings()
        return telegram_texts.start_message(
            buy_prices=[Decimal(price) / 10000 for price in settings["buy_steps_x100"]],
            sell_price=Decimal(settings["min_sell_price_cents_x100"]) / 10000,
            first_minute=int(settings["min_minute"]),
            minute=int(settings["exclude_minute"]),
            matches=sum(within_selection_window(item, now) for item in database.eligible_selected_matches()),
            bots=[(bot["name"], bot["free"],
                   Decimal(bot["stake_amount_usdc"]) if bot["stake_mode"] == "fixed" else None)
                  for bot in bots.overview(database) if bot["enabled"]],
            bets=[(item["bot_name"], str(item["match_name"])) for item in _open_bets(database)],
        )
    except Exception:
        LOGGER.exception("START message details are unavailable")
        return telegram_texts.START_TITLE


def stopped(database: Any) -> str:
    try:
        selling = {str(item.get("position_id")) for item in database.live_orders_requiring_reconciliation()
                   if str(item.get("side") or "").upper() == "SELL" and item.get("exchange_order_id")}
        return telegram_texts.stop_message(
            bets=[(item["bot_name"], str(item["match_name"]), str(item["id"]) in selling)
                  for item in _open_bets(database)])
    except Exception:
        LOGGER.exception("STOP message details are unavailable")
        return telegram_texts.STOP_TITLE

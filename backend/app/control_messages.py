"""START and STOP messages, filled in from the bot's own database.

A problem while collecting the details must never cost the message itself, so both functions
fall back to the plain headline.
"""
from __future__ import annotations

import logging
from datetime import datetime
from decimal import Decimal
from typing import Any

from . import telegram_texts
from .match_eligibility import within_selection_window

LOGGER = logging.getLogger(__name__)


def _open_position(database: Any) -> dict[str, Any] | None:
    return next((item for item in database.live_open_positions()
                 if Decimal(str(item.get("filled_shares") or "0")) > 0), None)


def started(database: Any, now: datetime) -> str:
    try:
        settings = database.get_bot_settings()
        position = _open_position(database)
        return telegram_texts.start_message(
            buy_price=Decimal(settings["max_buy_price_cents_x100"]) / 10000,
            sell_price=Decimal(settings["min_sell_price_cents_x100"]) / 10000,
            stake=Decimal(str(settings["stake_amount_usdc"])) if settings["stake_mode"] == "fixed" else None,
            first_minute=int(settings["min_minute"]),
            minute=int(settings["exclude_minute"]),
            matches=sum(within_selection_window(item, now) for item in database.eligible_selected_matches()),
            position=str(position["match_name"]) if position else None,
        )
    except Exception:
        LOGGER.exception("START message details are unavailable")
        return telegram_texts.START_TITLE


def stopped(database: Any) -> str:
    try:
        position = _open_position(database)
        selling = position is not None and any(
            str(item.get("side") or "").upper() == "SELL" and item.get("exchange_order_id")
            and str(item.get("position_id")) == str(position["id"])
            for item in database.live_orders_requiring_reconciliation()
        )
        return telegram_texts.stop_message(
            position=str(position["match_name"]) if position else None, selling=selling)
    except Exception:
        LOGGER.exception("STOP message details are unavailable")
        return telegram_texts.STOP_TITLE

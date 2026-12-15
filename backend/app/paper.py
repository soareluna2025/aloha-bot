from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Callable, Any

MAX_ENTRY_PRICE = Decimal("0.85")
MIN_EXIT_BID = Decimal("0.99")
MAX_LIVE_MINUTE = 70
MAX_MATCH_AGE_SECONDS = 30
MAX_QUOTE_AGE_SECONDS = 15
ALLOWED_MARKET_SCOPE = "over_0_5_goals_yes"


def _decimal(value: Any) -> Decimal | None:
    try:
        result = Decimal(str(value))
        return result if result.is_finite() else None
    except (InvalidOperation, TypeError, ValueError):
        return None


def _timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc)


def _fresh(value: Any, now: datetime, max_age: int) -> bool:
    stamp = _timestamp(value)
    if stamp is None:
        return False
    age = (now - stamp).total_seconds()
    return 0 <= age <= max_age


@dataclass(frozen=True)
class EntryDecision:
    source_match_id: str
    eligible: bool
    reason: str
    kickoff_utc: str | None = None
    fixture_id: int | None = None
    best_ask: Decimal | None = None


@dataclass(frozen=True)
class PaperFill:
    accepted: bool
    reason: str
    fills: tuple[dict[str, Decimal], ...] = ()
    gross_amount: Decimal = Decimal("0")
    fees: Decimal = Decimal("0")
    total_amount: Decimal = Decimal("0")


def evaluate_entry_candidate(
    match: dict[str, Any],
    market: dict[str, Any] | None,
    now: datetime | None = None,
) -> EntryDecision:
    """Fail-closed evaluation of the user's live-entry rules; never sends an order."""
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        return EntryDecision(str(match.get("source_match_id") or ""), False, "clock_not_timezone_aware")

    source_id = str(match.get("source_match_id") or "")
    source = match.get("source") if isinstance(match.get("source"), dict) else {}
    try:
        fixture_id = int(source.get("fixture_id"))
    except (TypeError, ValueError):
        return EntryDecision(source_id, False, "fixture_id_missing_or_invalid")

    if not source_id or source_id != str(fixture_id):
        return EntryDecision(source_id, False, "fixture_identity_mismatch", fixture_id=fixture_id)

    kickoff = _timestamp(match.get("kickoff_utc"))
    if kickoff is None:
        return EntryDecision(source_id, False, "kickoff_missing_or_invalid", fixture_id=fixture_id)
    if not _fresh(match.get("updated_at_utc"), current, MAX_MATCH_AGE_SECONDS):
        return EntryDecision(source_id, False, "match_data_stale_or_unsynchronized", kickoff.isoformat(), fixture_id)

    status = str(match.get("status") or "").strip().casefold().replace("-", "_")
    status_short = str(match.get("status_short") or "").strip().upper()
    if status not in {"live", "in_play", "inplay"} and status_short not in {"1H", "2H", "ET", "LIVE"}:
        return EntryDecision(source_id, False, "match_not_live", kickoff.isoformat(), fixture_id)

    score = match.get("score") if isinstance(match.get("score"), dict) else {}
    if score.get("home") != 0 or score.get("away") != 0:
        return EntryDecision(source_id, False, "score_not_0_0", kickoff.isoformat(), fixture_id)

    cards = match.get("cards") if isinstance(match.get("cards"), dict) else {}
    if cards.get("home_red") is None or cards.get("away_red") is None:
        return EntryDecision(source_id, False, "red_card_data_missing", kickoff.isoformat(), fixture_id)
    try:
        if int(cards["home_red"]) != 0 or int(cards["away_red"]) != 0:
            return EntryDecision(source_id, False, "red_card_present", kickoff.isoformat(), fixture_id)
    except (TypeError, ValueError):
        return EntryDecision(source_id, False, "red_card_data_invalid", kickoff.isoformat(), fixture_id)

    try:
        minute = int(match.get("minute"))
    except (TypeError, ValueError):
        return EntryDecision(source_id, False, "match_minute_missing_or_invalid", kickoff.isoformat(), fixture_id)
    if minute < 0 or minute >= MAX_LIVE_MINUTE:
        return EntryDecision(source_id, False, "minute_limit_reached", kickoff.isoformat(), fixture_id)

    if not isinstance(market, dict):
        return EntryDecision(source_id, False, "market_data_missing", kickoff.isoformat(), fixture_id)
    if market.get("status") != "matched" or market.get("market_scope") != ALLOWED_MARKET_SCOPE:
        return EntryDecision(source_id, False, "authorized_over_0_5_yes_market_not_matched", kickoff.isoformat(), fixture_id)
    if market.get("quote_valid") is not True or market.get("quote_connection") not in {"websocket", "rest"}:
        return EntryDecision(source_id, False, "market_quote_not_websocket_valid", kickoff.isoformat(), fixture_id)
    quote_time = market.get("quote_confirmed_at_utc") or market.get("last_market_update_at_utc")
    if not _fresh(quote_time, current, MAX_QUOTE_AGE_SECONDS):
        return EntryDecision(source_id, False, "market_quote_stale_or_unsynchronized", kickoff.isoformat(), fixture_id)

    book = market.get("book") if isinstance(market.get("book"), dict) else {}
    if book.get("depth_valid") is not True:
        return EntryDecision(source_id, False, "full_order_book_depth_missing", kickoff.isoformat(), fixture_id)
    asks = book.get("asks")
    if not isinstance(asks, list) or not asks:
        return EntryDecision(source_id, False, "ask_depth_missing", kickoff.isoformat(), fixture_id)
    best_ask = _decimal(book.get("best_ask"))
    ask_prices = [_decimal(level.get("price")) for level in asks if isinstance(level, dict)]
    if len(ask_prices) != len(asks) or any(price is None or price <= 0 or price > 1 for price in ask_prices):
        return EntryDecision(source_id, False, "ask_depth_invalid", kickoff.isoformat(), fixture_id)
    if best_ask is None or best_ask <= 0 or best_ask > 1:
        return EntryDecision(source_id, False, "best_ask_invalid", kickoff.isoformat(), fixture_id)
    if min(ask_prices) != best_ask:
        return EntryDecision(source_id, False, "best_ask_depth_mismatch", kickoff.isoformat(), fixture_id)
    if best_ask > MAX_ENTRY_PRICE:
        return EntryDecision(source_id, False, "entry_price_above_85_cents", kickoff.isoformat(), fixture_id)
    return EntryDecision(source_id, True, "eligible", kickoff.isoformat(), fixture_id, best_ask)


def select_first_eligible(
    matches: list[dict[str, Any]],
    markets_by_match: dict[str, dict[str, Any]],
    now: datetime | None = None,
) -> tuple[EntryDecision | None, list[EntryDecision]]:
    """Selects deterministically by kickoff then numeric fixture_id; no market discovery."""
    decisions = [
        evaluate_entry_candidate(
            match,
            markets_by_match.get(str(match.get("source_match_id") or "")),
            now,
        )
        for match in matches
    ]
    eligible = [item for item in decisions if item.eligible]
    eligible.sort(key=lambda item: (item.kickoff_utc or "", item.fixture_id or 0))
    return (eligible[0] if eligible else None), decisions


def simulate_fok_buy(
    requested_shares: Decimal,
    asks: list[dict[str, Any]],
    fee_calculator: Callable[[Decimal, Decimal], Decimal] | None,
    max_price: Decimal = MAX_ENTRY_PRICE,
) -> PaperFill:
    """Simulates an all-or-nothing buy against full ask depth; no live order is sent."""
    if requested_shares <= 0:
        return PaperFill(False, "requested_shares_must_be_positive")
    if fee_calculator is None:
        return PaperFill(False, "fee_model_unverified")
    levels: list[tuple[Decimal, Decimal]] = []
    try:
        for level in asks:
            price, size = _decimal(level.get("price")), _decimal(level.get("size"))
            if price is None or size is None or price <= 0 or price > 1 or size <= 0:
                return PaperFill(False, "order_book_level_invalid")
            levels.append((price, size))
    except (AttributeError, TypeError):
        return PaperFill(False, "order_book_invalid")
    levels.sort(key=lambda item: item[0])

    remaining = requested_shares
    fills: list[dict[str, Decimal]] = []
    gross = Decimal("0")
    fees = Decimal("0")
    for price, size in levels:
        if remaining <= 0:
            break
        if price > max_price:
            break
        quantity = min(remaining, size)
        try:
            fee = _decimal(fee_calculator(price, quantity))
        except Exception:
            return PaperFill(False, "fee_calculation_failed")
        if fee is None or fee < 0:
            return PaperFill(False, "fee_calculation_invalid")
        fills.append({"price": price, "shares": quantity, "fee": fee})
        gross += price * quantity
        fees += fee
        remaining -= quantity

    if remaining > 0:
        return PaperFill(False, "fok_depth_or_price_limit_insufficient")
    return PaperFill(True, "fok_filled_in_paper", tuple(fills), gross, fees, gross + fees)



def polymarket_fee_calculator(rate: Decimal, exponent: Decimal) -> Callable[[Decimal, Decimal], Decimal]:
    """Builds the current CLOB V2 per-market fee function; fees round to 5 decimals."""
    if rate < 0 or exponent < 0:
        raise ValueError("fee rate and exponent must be non-negative")

    def calculate(price: Decimal, shares: Decimal) -> Decimal:
        if price <= 0 or price >= 1 or shares < 0:
            raise ValueError("fee inputs are outside the valid range")
        fee = shares * rate * (price * (Decimal("1") - price)) ** exponent
        return fee.quantize(Decimal("0.00001"), rounding=ROUND_HALF_UP)

    return calculate


def simulate_fok_buy_budget(
    budget: Decimal,
    asks: list[dict[str, Any]],
    fee_calculator: Callable[[Decimal, Decimal], Decimal] | None,
    max_price: Decimal = MAX_ENTRY_PRICE,
) -> PaperFill:
    """Simulates a budget-sized FOK buy, including per-level fees and the 85-cent cap."""
    if budget <= 0:
        return PaperFill(False, "available_balance_must_be_positive")
    if fee_calculator is None:
        return PaperFill(False, "fee_model_unverified")
    levels: list[tuple[Decimal, Decimal]] = []
    try:
        for level in asks:
            price, size = _decimal(level.get("price")), _decimal(level.get("size"))
            if price is None or size is None or price <= 0 or price > 1 or size <= 0:
                return PaperFill(False, "order_book_level_invalid")
            levels.append((price, size))
    except (AttributeError, TypeError):
        return PaperFill(False, "order_book_invalid")
    levels.sort(key=lambda item: item[0])

    remaining = budget
    gross = Decimal("0")
    fees = Decimal("0")
    fills: list[dict[str, Decimal]] = []
    share_unit = Decimal("0.000001")
    dust_limit = Decimal("0.00001")

    for price, size in levels:
        if remaining <= dust_limit:
            break
        if price > max_price:
            break
        try:
            full_fee = _decimal(fee_calculator(price, size))
        except Exception:
            return PaperFill(False, "fee_calculation_failed")
        if full_fee is None or full_fee < 0:
            return PaperFill(False, "fee_calculation_invalid")
        full_cost = price * size + full_fee
        if full_cost <= remaining:
            quantity, fee = size, full_fee
        else:
            max_units = int(min(size, remaining / price) / share_unit)
            low, high, best = 0, max_units, 0
            while low <= high:
                mid = (low + high) // 2
                candidate = share_unit * mid
                try:
                    candidate_fee = _decimal(fee_calculator(price, candidate))
                except Exception:
                    return PaperFill(False, "fee_calculation_failed")
                if candidate_fee is None or candidate_fee < 0:
                    return PaperFill(False, "fee_calculation_invalid")
                if price * candidate + candidate_fee <= remaining:
                    best, low = mid, mid + 1
                else:
                    high = mid - 1
            if best == 0:
                continue
            quantity = share_unit * best
            fee = _decimal(fee_calculator(price, quantity))
            if fee is None or fee < 0:
                return PaperFill(False, "fee_calculation_invalid")
        amount = price * quantity + fee
        fills.append({"price": price, "shares": quantity, "fee": fee})
        gross += price * quantity
        fees += fee
        remaining -= amount

    if remaining > dust_limit:
        return PaperFill(False, "fok_depth_or_price_limit_insufficient")
    return PaperFill(True, "fok_filled_in_paper", tuple(fills), gross, fees, gross + fees)


def simulate_take_profit_sell(
    shares: Decimal,
    bids: list[dict[str, Any]],
    fee_calculator: Callable[[Decimal, Decimal], Decimal] | None,
) -> PaperFill:
    """Simulates a full-depth sell only at bids >= 99 cents; otherwise holds."""
    if shares <= 0:
        return PaperFill(False, "position_shares_must_be_positive")
    if fee_calculator is None:
        return PaperFill(False, "fee_model_unverified")
    levels: list[tuple[Decimal, Decimal]] = []
    try:
        for level in bids:
            price, size = _decimal(level.get("price")), _decimal(level.get("size"))
            if price is None or size is None or price < MIN_EXIT_BID or price > 1 or size <= 0:
                continue
            levels.append((price, size))
    except (AttributeError, TypeError):
        return PaperFill(False, "order_book_invalid")
    levels.sort(key=lambda item: item[0], reverse=True)

    remaining = shares
    fills: list[dict[str, Decimal]] = []
    gross = Decimal("0")
    fees = Decimal("0")
    for price, size in levels:
        if remaining <= 0:
            break
        quantity = min(remaining, size)
        try:
            fee = _decimal(fee_calculator(price, quantity))
        except Exception:
            return PaperFill(False, "fee_calculation_failed")
        if fee is None or fee < 0:
            return PaperFill(False, "fee_calculation_invalid")
        fills.append({"price": price, "shares": quantity, "fee": fee})
        gross += price * quantity
        fees += fee
        remaining -= quantity
    if remaining > 0:
        return PaperFill(False, "take_profit_depth_insufficient_hold_position")
    return PaperFill(True, "take_profit_filled_in_paper", tuple(fills), gross, fees, gross - fees)


def simulate_resolution(shares: Decimal, invested_total: Decimal, outcome: str) -> dict[str, Any]:
    """Applies the resolved YES/NO outcome; unresolved outcomes never close a position."""
    normalized = str(outcome or "").strip().casefold()
    if normalized not in {"yes", "no"}:
        return {"closed": False, "reason": "market_resolution_unconfirmed"}
    if shares <= 0 or invested_total < 0:
        return {"closed": False, "reason": "position_accounting_invalid"}
    payout = shares if normalized == "yes" else Decimal("0")
    profit = payout - invested_total
    return {
        "closed": True,
        "outcome": normalized,
        "payout": payout,
        "net_profit": profit,
        "loss": profit < 0,
        "stop_latch_required": profit < 0,
    }


def withdrawal_due(
    closed_trades_since_checkpoint: int,
    balance: Decimal,
    has_open_position: bool,
    bot_stopped: bool,
) -> Decimal:
    """Returns the excess to withdraw at a 10-close checkpoint, or zero."""
    if closed_trades_since_checkpoint != 10:
        return Decimal("0")
    if has_open_position or bot_stopped or balance <= Decimal("100"):
        return Decimal("0")
    return balance - Decimal("100")


class PaperEngine:
    """Persistent, isolated paper ledger. This class has no live-order or wallet methods."""

    def __init__(self, database: Any) -> None:
        self.database = database

    @staticmethod
    def _now(value: datetime | None = None) -> str:
        current = value or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("timestamp_must_be_timezone_aware")
        return current.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")

    @staticmethod
    def _account(conn: Any) -> Any:
        row = conn.execute("SELECT * FROM paper_account WHERE id=1").fetchone()
        if row is None:
            raise RuntimeError("paper_account_not_initialized")
        return row

    @staticmethod
    def _audit(conn: Any, event_type: str, detail: dict[str, Any], at: str) -> None:
        conn.execute(
            "INSERT INTO audit_log(event_type,detail,created_at_utc) VALUES(?,?,?)",
            (event_type, json.dumps(detail, sort_keys=True, separators=(",", ":")), at),
        )

    @staticmethod
    def _ledger(
        conn: Any,
        event_key: str,
        event_type: str,
        delta_available: Decimal,
        delta_locked: Decimal,
        delta_withdrawn: Decimal,
        available: Decimal,
        locked: Decimal,
        withdrawn: Decimal,
        detail: dict[str, Any],
        at: str,
    ) -> bool:
        if conn.execute("SELECT 1 FROM paper_ledger WHERE idempotency_key=?", (event_key,)).fetchone():
            return False
        conn.execute(
            """INSERT INTO paper_ledger(
                idempotency_key,event_type,delta_available,delta_locked,delta_withdrawn,
                available_after,locked_after,withdrawn_after,detail_json,created_at_utc
            ) VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (
                event_key, event_type, str(delta_available), str(delta_locked), str(delta_withdrawn),
                str(available), str(locked), str(withdrawn),
                json.dumps(detail, sort_keys=True, separators=(",", ":")), at,
            ),
        )
        return True

    @staticmethod
    def _decision(conn: Any, source_match_id: str, eligible: bool, reason: str,
                  detail: dict[str, Any], at: str) -> None:
        previous = conn.execute(
            "SELECT eligible,reason,created_at_utc FROM paper_decisions WHERE source_match_id=? ORDER BY id DESC LIMIT 1",
            (source_match_id,),
        ).fetchone()
        if previous and previous["eligible"] == int(eligible) and previous["reason"] == reason:
            previous_at = _timestamp(previous["created_at_utc"])
            current_at = _timestamp(at)
            if previous_at and current_at and (current_at - previous_at).total_seconds() < 30:
                return
        conn.execute(
            """INSERT INTO paper_decisions(source_match_id,eligible,reason,detail_json,created_at_utc)
               VALUES(?,?,?,?,?)""",
            (source_match_id, int(eligible), reason,
             json.dumps(detail, sort_keys=True, separators=(",", ":")), at),
        )

    def configure_balance(self, initial_balance: Decimal, event_key: str) -> dict[str, Any]:
        amount = _decimal(initial_balance)
        if amount is None or amount <= 0 or not event_key:
            return {"ok": False, "reason": "initial_balance_or_event_key_invalid"}
        at = self._now()
        with self.database.connection() as conn:
            account = self._account(conn)
            if account["state"] != "unconfigured":
                self._audit(conn, "paper_configure_refused", {"reason": "account_already_configured"}, at)
                return {"ok": False, "reason": "paper_account_already_configured"}
            available, zero = amount, Decimal("0")
            if not self._ledger(conn, event_key, "paper_initial_balance", amount, zero, zero,
                                available, zero, zero, {"initial_balance": str(amount)}, at):
                return {"ok": False, "reason": "duplicate_event"}
            conn.execute(
                """UPDATE paper_account SET state='stopped',initial_balance=?,available_balance=?,
                   locked_balance='0',withdrawn_balance='0',closed_trade_count=0,
                   closed_since_checkpoint=0,loss_latch=0,stop_reason=NULL,updated_at_utc=? WHERE id=1""",
                (str(amount), str(amount), at),
            )
            self._audit(conn, "paper_account_configured", {"initial_balance": str(amount)}, at)
        return {"ok": True, "state": "stopped", "available_balance": str(amount)}

    def start(self, event_key: str) -> dict[str, Any]:
        if not event_key:
            return {"ok": False, "reason": "event_key_required"}
        reconciliation = self.reconcile()
        if not reconciliation["ok"]:
            return {"ok": False, "reason": "reconciliation_required"}
        at = self._now()
        with self.database.connection() as conn:
            account = self._account(conn)
            if not event_key:
                return {"ok": False, "reason": "event_key_required"}
            if account["state"] != "stopped" or account["loss_latch"]:
                self._audit(conn, "paper_start_refused", {"state": account["state"], "loss_latch": account["loss_latch"]}, at)
                return {"ok": False, "reason": "paper_account_not_restartable"}
            open_count = conn.execute("SELECT COUNT(*) FROM paper_positions WHERE status='open'").fetchone()[0]
            if open_count:
                self._audit(conn, "paper_start_refused", {"reason": "open_position_exists"}, at)
                return {"ok": False, "reason": "open_position_exists"}
            available = Decimal(account["available_balance"] or "0")
            locked = Decimal(account["locked_balance"])
            withdrawn = Decimal(account["withdrawn_balance"])
            if not self._ledger(conn, event_key, "paper_start", Decimal("0"), Decimal("0"), Decimal("0"),
                                available, locked, withdrawn, {}, at):
                return {"ok": False, "reason": "duplicate_event"}
            conn.execute("UPDATE paper_account SET state='running',stop_reason=NULL,updated_at_utc=? WHERE id=1", (at,))
            self._audit(conn, "paper_started", {}, at)
        return {"ok": True, "state": "running"}

    def stop(self, event_key: str) -> dict[str, Any]:
        if not event_key:
            return {"ok": False, "reason": "event_key_required"}
        at = self._now()
        with self.database.connection() as conn:
            account = self._account(conn)
            if account["state"] != "running":
                self._audit(conn, "paper_stop_refused", {"state": account["state"]}, at)
                return {"ok": False, "reason": "paper_account_not_running"}
            open_position = conn.execute("SELECT 1 FROM paper_positions WHERE status='open' LIMIT 1").fetchone()
            new_state = "stopping" if open_position else "stopped"
            available = Decimal(account["available_balance"] or "0")
            locked = Decimal(account["locked_balance"])
            withdrawn = Decimal(account["withdrawn_balance"])
            if not self._ledger(conn, event_key, "paper_stop", Decimal("0"), Decimal("0"), Decimal("0"),
                                available, locked, withdrawn, {"state": new_state}, at):
                return {"ok": False, "reason": "duplicate_event"}
            conn.execute("UPDATE paper_account SET state=?,stop_reason='user_stop',updated_at_utc=? WHERE id=1", (new_state, at))
            self._audit(conn, "paper_stop_requested", {"state": new_state}, at)
        return {"ok": True, "state": new_state}

    def manual_reset_loss_latch(self, event_key: str, reason: str, operator_confirmed: bool = False) -> dict[str, Any]:
        at = self._now()
        if not event_key:
            return {"ok": False, "reason": "event_key_required"}
        if not operator_confirmed or not reason.strip():
            return {"ok": False, "reason": "explicit_manual_confirmation_and_reason_required"}
        with self.database.connection() as conn:
            account = self._account(conn)
            if account["state"] != "loss_latched" or not account["loss_latch"]:
                return {"ok": False, "reason": "loss_latch_not_active"}
            available = Decimal(account["available_balance"] or "0")
            locked = Decimal(account["locked_balance"])
            withdrawn = Decimal(account["withdrawn_balance"])
            if not self._ledger(conn, event_key, "paper_manual_loss_reset", Decimal("0"), Decimal("0"), Decimal("0"),
                                available, locked, withdrawn, {"reason": reason}, at):
                return {"ok": False, "reason": "duplicate_event"}
            conn.execute(
                """UPDATE paper_account SET state='stopped',loss_latch=0,stop_reason=NULL,updated_at_utc=? WHERE id=1""",
                (at,),
            )
            self._audit(conn, "paper_loss_latch_manually_reset", {"reason": reason}, at)
        return {"ok": True, "state": "stopped"}

    def evaluate_queue(
        self, matches: list[dict[str, Any]], markets_by_match: dict[str, dict[str, Any]],
        now: datetime | None = None,
    ) -> dict[str, Any]:
        at = self._now(now)
        _, decisions = select_first_eligible(matches, markets_by_match, now)
        with self.database.connection() as conn:
            account = self._account(conn)
            open_position = conn.execute("SELECT source_match_id FROM paper_positions WHERE status='open' LIMIT 1").fetchone()
            for decision in decisions:
                self._decision(conn, decision.source_match_id, decision.eligible, decision.reason,
                               {"fixture_id": decision.fixture_id, "best_ask": str(decision.best_ask) if decision.best_ask is not None else None}, at)
            if account["state"] != "running":
                self._audit(conn, "paper_queue_refused", {"reason": "paper_account_not_running"}, at)
                return {"selected": None, "reason": "paper_account_not_running", "decisions": len(decisions)}
            if open_position:
                self._audit(conn, "paper_queue_refused", {"reason": "global_position_already_open", "source_match_id": open_position["source_match_id"]}, at)
                return {"selected": None, "reason": "global_position_already_open", "decisions": len(decisions)}

            eligible_order = []
            for decision in decisions:
                if not decision.eligible:
                    continue
                prior = conn.execute(
                    "SELECT 1 FROM paper_positions WHERE source_match_id=?",
                    (decision.source_match_id,),
                ).fetchone()
                if prior:
                    continue
                last_ineligible = conn.execute(
                    "SELECT COALESCE(MAX(id),0) AS id FROM paper_decisions WHERE source_match_id=? AND eligible=0",
                    (decision.source_match_id,),
                ).fetchone()["id"]
                first_eligible = conn.execute(
                    """SELECT created_at_utc FROM paper_decisions
                       WHERE source_match_id=? AND eligible=1 AND reason='eligible' AND id>?
                       ORDER BY id LIMIT 1""",
                    (decision.source_match_id, last_ineligible),
                ).fetchone()
                first_seen = _timestamp(first_eligible["created_at_utc"]) if first_eligible else None
                kickoff = _timestamp(decision.kickoff_utc)
                if first_seen is None or kickoff is None or decision.fixture_id is None:
                    self._audit(conn, "paper_queue_refused", {
                        "reason": "eligible_ordering_timestamp_missing",
                        "source_match_id": decision.source_match_id,
                    }, at)
                    return {"selected": None, "reason": "eligible_ordering_uncertain", "decisions": len(decisions)}
                eligible_order.append((first_seen, kickoff, decision.fixture_id, decision.source_match_id))

            if not eligible_order:
                return {"selected": None, "reason": "no_eligible_match", "decisions": len(decisions)}
            eligible_order.sort(key=lambda item: (item[0], item[1], item[2]))
            selected_id = eligible_order[0][3]
        return {"selected": selected_id, "reason": "first_eligible_match", "decisions": len(decisions)}

    def open_position(
        self, match: dict[str, Any], market: dict[str, Any],
        fee_calculator: Callable[[Decimal, Decimal], Decimal] | None, event_key: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        at = self._now(now)
        source_id = str(match.get("source_match_id") or "")
        decision = evaluate_entry_candidate(match, market, now)
        with self.database.connection() as conn:
            account = self._account(conn)
            if account["state"] != "running":
                reason = "paper_account_not_running"
                self._decision(conn, source_id, False, reason, {}, at)
                return {"ok": False, "reason": reason}
            if not decision.eligible:
                self._decision(conn, source_id, False, decision.reason, {}, at)
                self._audit(conn, "paper_entry_refused", {"source_match_id": source_id, "reason": decision.reason}, at)
                return {"ok": False, "reason": decision.reason}
            if conn.execute("SELECT 1 FROM paper_positions WHERE status='open'").fetchone():
                self._decision(conn, source_id, False, "global_position_already_open", {}, at)
                return {"ok": False, "reason": "global_position_already_open"}
            if conn.execute("SELECT 1 FROM paper_positions WHERE source_match_id=?", (source_id,)).fetchone():
                self._decision(conn, source_id, False, "match_already_traded", {}, at)
                return {"ok": False, "reason": "match_already_traded"}
            if not event_key:
                return {"ok": False, "reason": "event_key_required"}
            available = Decimal(account["available_balance"] or "0")
            book = market.get("book") if isinstance(market.get("book"), dict) else {}
            fill = simulate_fok_buy_budget(available, book.get("asks", []), fee_calculator)
            if not fill.accepted:
                self._decision(conn, source_id, False, fill.reason, {}, at)
                self._audit(conn, "paper_entry_refused", {"source_match_id": source_id, "reason": fill.reason}, at)
                return {"ok": False, "reason": fill.reason}
            if fill.total_amount > available or fill.total_amount <= 0:
                self._decision(conn, source_id, False, "paper_fill_cost_out_of_balance", {}, at)
                return {"ok": False, "reason": "paper_fill_cost_out_of_balance"}
            shares = sum((item["shares"] for item in fill.fills), Decimal("0"))
            if shares <= 0:
                return {"ok": False, "reason": "paper_fill_has_no_shares"}
            locked = Decimal(account["locked_balance"]) + fill.total_amount
            new_available = available - fill.total_amount
            withdrawn = Decimal(account["withdrawn_balance"])
            if not self._ledger(conn, event_key, "paper_buy_fill", -fill.total_amount, fill.total_amount,
                                Decimal("0"), new_available, locked, withdrawn,
                                {"source_match_id": source_id, "shares": str(shares), "gross": str(fill.gross_amount),
                                 "fees": str(fill.fees), "fills": [{k: str(v) for k, v in x.items()} for x in fill.fills]}, at):
                return {"ok": False, "reason": "duplicate_event"}
            average = fill.gross_amount / shares
            position_id = "paper:" + source_id
            home_team = match.get("home_team") if isinstance(match.get("home_team"), dict) else {}
            away_team = match.get("away_team") if isinstance(match.get("away_team"), dict) else {}
            team_pair = " vs ".join(
                str(team.get("name") or "").strip() for team in (home_team, away_team)
                if str(team.get("name") or "").strip()
            )
            match_name = str(match.get("match_name") or match.get("name") or team_pair or source_id)
            match_minute = match.get("minute")
            conn.execute(
                """INSERT INTO paper_positions(
                    id,source_match_id,match_name,match_payload_json,status,shares,invested_total,entry_gross,entry_fees,
                    entry_average_price,created_at_utc
                ) VALUES(?,?,?,?,'open',?,?,?,?,?,?)""",
                (position_id, source_id, match_name,
                 json.dumps(match, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
                 str(shares), str(fill.total_amount), str(fill.gross_amount), str(fill.fees), str(average), at),
            )
            conn.execute(
                "UPDATE paper_account SET available_balance=?,locked_balance=?,updated_at_utc=? WHERE id=1",
                (str(new_available), str(locked), at),
            )
            self._decision(conn, source_id, True, "paper_entry_filled", {"shares": str(shares)}, at)
            self._audit(conn, "paper_entry_filled", {"source_match_id": source_id, "shares": str(shares),
                                                      "invested_total": str(fill.total_amount)}, at)
        return {
            "ok": True,
            "position_id": position_id,
            "match_name": match_name,
            "average_entry_price": str(average),
            "minute": match_minute,
            "shares": str(shares),
            "invested_total": str(fill.total_amount),
            "executed_at_utc": at,
            "available_balance": str(new_available),
        }

    def close_take_profit(
        self, source_match_id: str, market: dict[str, Any],
        fee_calculator: Callable[[Decimal, Decimal], Decimal] | None, event_key: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        at = self._now(now)
        with self.database.connection() as conn:
            account = self._account(conn)
            position = conn.execute("SELECT * FROM paper_positions WHERE source_match_id=? AND status='open'",
                                    (source_match_id,)).fetchone()
            if position is None:
                return {"ok": False, "reason": "open_paper_position_not_found"}
            if account["state"] not in {"running", "stopping"}:
                return {"ok": False, "reason": "position_management_not_allowed_in_current_state"}
            quote_time = market.get("quote_confirmed_at_utc") or market.get("last_market_update_at_utc")
            if market.get("status") != "matched" or market.get("market_scope") != ALLOWED_MARKET_SCOPE:
                self._decision(conn, source_match_id, False, "exit_market_not_authorized", {}, at)
                return {"ok": False, "reason": "exit_market_not_authorized"}
            if market.get("quote_valid") is not True or market.get("quote_connection") not in {"websocket", "rest"} or not _fresh(quote_time, datetime.now(timezone.utc), MAX_QUOTE_AGE_SECONDS):
                self._decision(conn, source_match_id, False, "exit_quote_stale_or_invalid", {}, at)
                return {"ok": False, "reason": "exit_quote_stale_or_invalid"}
            book = market.get("book") if isinstance(market.get("book"), dict) else {}
            if book.get("depth_valid") is not True:
                self._decision(conn, source_match_id, False, "exit_depth_missing", {}, at)
                return {"ok": False, "reason": "exit_depth_missing"}
            fill = simulate_take_profit_sell(Decimal(position["shares"]), book.get("bids", []), fee_calculator)
            if not fill.accepted:
                self._decision(conn, source_match_id, False, fill.reason, {}, at)
                return {"ok": False, "reason": fill.reason}
            if not event_key:
                return {"ok": False, "reason": "event_key_required"}
            invested = Decimal(position["invested_total"])
            available = Decimal(account["available_balance"] or "0")
            locked = Decimal(account["locked_balance"])
            withdrawn = Decimal(account["withdrawn_balance"])
            if locked < invested:
                conn.execute("UPDATE paper_account SET state='reconciliation_required',updated_at_utc=? WHERE id=1", (at,))
                self._audit(conn, "paper_exit_reconciliation_failure", {"reason": "locked_balance_below_position_cost"}, at)
                return {"ok": False, "reason": "locked_balance_below_position_cost"}
            proceeds = fill.total_amount
            profit = proceeds - invested
            new_available, new_locked = available + proceeds, locked - invested
            closed_count = int(account["closed_trade_count"]) + 1
            batch_count = int(account["closed_since_checkpoint"]) + 1
            loss = profit < 0
            new_state = "loss_latched" if loss else ("stopped" if account["state"] == "stopping" else "running")
            if not self._ledger(conn, event_key, "paper_sell_fill", proceeds, -invested, Decimal("0"),
                                new_available, new_locked, withdrawn,
                                {"source_match_id": source_match_id, "proceeds": str(proceeds),
                                 "invested": str(invested), "net_profit": str(profit)}, at):
                return {"ok": False, "reason": "duplicate_event"}
            conn.execute(
                """UPDATE paper_positions SET status='closed',exit_gross=?,exit_fees=?,payout=?,
                   net_profit=?,outcome='sold',closed_at_utc=? WHERE source_match_id=? AND status='open'""",
                (str(fill.gross_amount), str(fill.fees), str(proceeds), str(profit), at, source_match_id),
            )
            conn.execute(
                """UPDATE paper_account SET state=?,available_balance=?,locked_balance=?,
                   closed_trade_count=?,closed_since_checkpoint=?,loss_latch=?,stop_reason=?,updated_at_utc=?
                   WHERE id=1""",
                (new_state, str(new_available), str(new_locked), closed_count, batch_count,
                 int(loss), "loss" if loss else ("user_stop" if new_state == "stopped" else None), at),
            )
            self._audit(conn, "paper_position_closed_by_take_profit",
                        {"source_match_id": source_match_id, "net_profit": str(profit), "loss": loss}, at)
        withdrawal = self.maybe_withdraw("paper-withdrawal-check:" + str(closed_count))
        shares = Decimal(position["shares"])
        average_exit_price = fill.gross_amount / shares if shares else Decimal("0")
        return {
            "ok": True,
            "match_name": position["match_name"],
            "shares": str(shares),
            "average_exit_price": str(average_exit_price),
            "sold_at_utc": at,
            "net_profit": str(profit),
            "loss": loss,
            "state": new_state,
            "withdrawal": withdrawal,
        }

    def resolve_position(self, source_match_id: str, outcome: str, market_resolved: bool,
                         event_key: str) -> dict[str, Any]:
        at = self._now()
        normalized = str(outcome or "").casefold()
        if market_resolved is not True or normalized not in {"yes", "no"}:
            return {"ok": False, "reason": "market_resolution_unconfirmed"}
        if not event_key:
            return {"ok": False, "reason": "event_key_required"}
        with self.database.connection() as conn:
            account = self._account(conn)
            position = conn.execute("SELECT * FROM paper_positions WHERE source_match_id=? AND status='open'",
                                    (source_match_id,)).fetchone()
            if position is None:
                return {"ok": False, "reason": "open_paper_position_not_found"}
            if account["state"] not in {"running", "stopping"}:
                return {"ok": False, "reason": "position_management_not_allowed_in_current_state"}
            invested = Decimal(position["invested_total"])
            shares = Decimal(position["shares"])
            payout = shares if normalized == "yes" else Decimal("0")
            profit = payout - invested
            available = Decimal(account["available_balance"] or "0")
            locked = Decimal(account["locked_balance"])
            withdrawn = Decimal(account["withdrawn_balance"])
            if locked < invested:
                conn.execute("UPDATE paper_account SET state='reconciliation_required',updated_at_utc=? WHERE id=1", (at,))
                self._audit(conn, "paper_resolution_reconciliation_failure", {"reason": "locked_balance_below_position_cost"}, at)
                return {"ok": False, "reason": "locked_balance_below_position_cost"}
            new_available, new_locked = available + payout, locked - invested
            closed_count = int(account["closed_trade_count"]) + 1
            batch_count = int(account["closed_since_checkpoint"]) + 1
            loss = profit < 0
            new_state = "loss_latched" if loss else ("stopped" if account["state"] == "stopping" else "running")
            if not self._ledger(conn, event_key, "paper_resolution", payout, -invested, Decimal("0"),
                                new_available, new_locked, withdrawn,
                                {"source_match_id": source_match_id, "outcome": normalized,
                                 "payout": str(payout), "net_profit": str(profit)}, at):
                return {"ok": False, "reason": "duplicate_event"}
            conn.execute(
                """UPDATE paper_positions SET status='closed',payout=?,net_profit=?,outcome=?,
                   closed_at_utc=? WHERE source_match_id=? AND status='open'""",
                (str(payout), str(profit), normalized, at, source_match_id),
            )
            conn.execute(
                """UPDATE paper_account SET state=?,available_balance=?,locked_balance=?,
                   closed_trade_count=?,closed_since_checkpoint=?,loss_latch=?,stop_reason=?,updated_at_utc=?
                   WHERE id=1""",
                (new_state, str(new_available), str(new_locked), closed_count, batch_count,
                 int(loss), "loss" if loss else ("user_stop" if new_state == "stopped" else None), at),
            )
            self._audit(conn, "paper_position_resolved",
                        {"source_match_id": source_match_id, "outcome": normalized,
                         "net_profit": str(profit), "loss": loss}, at)
        withdrawal = self.maybe_withdraw("paper-withdrawal-check:" + str(closed_count))
        return {"ok": True, "outcome": normalized, "payout": str(payout),
                "net_profit": str(profit), "loss": loss, "state": new_state,
                "withdrawal": withdrawal}

    def maybe_withdraw(self, event_key: str) -> dict[str, Any]:
        if not event_key:
            return {"checked": False, "reason": "event_key_required"}
        at = self._now()
        with self.database.connection() as conn:
            account = self._account(conn)
            if account["state"] != "running":
                return {"checked": False, "reason": "withdrawals_blocked_by_stop_state"}
            if int(account["closed_since_checkpoint"]) != 10:
                return {"checked": False, "reason": "ten_trade_checkpoint_not_reached"}
            if conn.execute("SELECT 1 FROM paper_positions WHERE status='open'").fetchone():
                return {"checked": False, "reason": "open_position_exists"}
            available = Decimal(account["available_balance"] or "0")
            locked = Decimal(account["locked_balance"])
            withdrawn = Decimal(account["withdrawn_balance"])
            if available <= Decimal("100"):
                if not self._ledger(conn, event_key, "paper_withdrawal_check_no_excess",
                                    Decimal("0"), Decimal("0"), Decimal("0"),
                                    available, locked, withdrawn, {"balance": str(available)}, at):
                    return {"checked": False, "reason": "duplicate_event"}
                conn.execute("UPDATE paper_account SET closed_since_checkpoint=0,updated_at_utc=? WHERE id=1", (at,))
                self._audit(conn, "paper_withdrawal_check_no_excess", {"balance": str(available)}, at)
                return {"checked": True, "withdrawn": "0", "balance": str(available)}
            excess = available - Decimal("100")
            new_available, new_withdrawn = Decimal("100"), withdrawn + excess
            if not self._ledger(conn, event_key, "paper_withdrawal_simulated",
                                -excess, Decimal("0"), excess,
                                new_available, locked, new_withdrawn,
                                {"simulated_withdrawal": str(excess), "retained_balance": "100"}, at):
                return {"checked": False, "reason": "duplicate_event"}
            conn.execute(
                "UPDATE paper_account SET available_balance=?,withdrawn_balance=?,closed_since_checkpoint=0,updated_at_utc=? WHERE id=1",
                (str(new_available), str(new_withdrawn), at),
            )
            self._audit(conn, "paper_withdrawal_simulated",
                        {"amount": str(excess), "retained_balance": "100"}, at)
        return {"checked": True, "withdrawn": str(excess), "balance": "100"}

    def reconcile(self) -> dict[str, Any]:
        at = self._now()
        with self.database.connection() as conn:
            account = self._account(conn)
            rows = conn.execute(
                "SELECT delta_available,delta_locked,delta_withdrawn FROM paper_ledger"
            ).fetchall()
            ledger_available = sum((Decimal(row["delta_available"]) for row in rows), Decimal("0"))
            ledger_locked = sum((Decimal(row["delta_locked"]) for row in rows), Decimal("0"))
            ledger_withdrawn = sum((Decimal(row["delta_withdrawn"]) for row in rows), Decimal("0"))
            open_rows = conn.execute("SELECT invested_total FROM paper_positions WHERE status='open'").fetchall()
            position_locked = sum((Decimal(row["invested_total"]) for row in open_rows), Decimal("0"))
            actual_available = Decimal(account["available_balance"] or "0")
            actual_locked = Decimal(account["locked_balance"])
            actual_withdrawn = Decimal(account["withdrawn_balance"])
            ok = (
                ledger_available == actual_available
                and ledger_locked == actual_locked
                and ledger_withdrawn == actual_withdrawn
                and position_locked == actual_locked
                and len(open_rows) <= 1
            )
            if not ok:
                conn.execute(
                    "UPDATE paper_account SET state='reconciliation_required',stop_reason='ledger_mismatch',updated_at_utc=? WHERE id=1",
                    (at,),
                )
            self._audit(conn, "paper_restart_reconciliation",
                        {"ok": ok, "ledger_available": str(ledger_available),
                         "account_available": str(actual_available), "ledger_locked": str(ledger_locked),
                         "account_locked": str(actual_locked), "position_locked": str(position_locked),
                         "ledger_withdrawn": str(ledger_withdrawn),
                         "account_withdrawn": str(actual_withdrawn)}, at)
        return {"ok": ok, "state": "reconciled" if ok else "reconciliation_required"}

    def status(self) -> dict[str, Any]:
        with self.database.connection() as conn:
            account = self._account(conn)
            open_position = conn.execute(
                "SELECT source_match_id,match_name,shares,invested_total,created_at_utc FROM paper_positions WHERE status='open' LIMIT 1"
            ).fetchone()
            return {
                "state": account["state"],
                "initial_balance": account["initial_balance"],
                "available_balance": account["available_balance"],
                "locked_balance": account["locked_balance"],
                "withdrawn_balance": account["withdrawn_balance"],
                "closed_trade_count": account["closed_trade_count"],
                "closed_since_checkpoint": account["closed_since_checkpoint"],
                "loss_latch": bool(account["loss_latch"]),
                "open_position": dict(open_position) if open_position else None,
            }


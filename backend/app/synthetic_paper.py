from __future__ import annotations

import copy
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from .paper import EntryDecision, evaluate_entry_candidate, simulate_fok_buy_budget, simulate_take_profit_sell


def _utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class SyntheticPaperSimulator:
    """Isolated in-memory PAPER simulator. It never reads AlohaScan or Polymarket."""

    INITIAL_BALANCE = Decimal("50")
    ENTRY_BUDGET = Decimal("10")
    DURATION_SECONDS = 60
    HOLD_SECONDS = 8
    SYNTHETIC_EXIT_BID = Decimal("0.99")
    MAX_TRADES = 3

    SCENARIOS = (
        {"id": "90001", "name": "Northbridge FC vs Riverside United", "minute": 12, "kind": "trade", "active_after": 0, "price": "0.80"},
        {"id": "90002", "name": "Harbor City vs Mountain Rovers", "minute": 24, "kind": "trade", "active_after": 18, "price": "0.82"},
        {"id": "90003", "name": "Eastvale Athletic vs Kingsport", "minute": 36, "kind": "trade", "active_after": 36, "price": "0.84"},
        {"id": "90004", "name": "Westhaven Town vs Lakewood FC", "minute": 20, "kind": "red_card"},
        {"id": "90005", "name": "Oldcastle FC vs Greenford", "minute": 28, "kind": "score_already_open"},
        {"id": "90006", "name": "Southport Athletic vs Brookfield", "minute": 34, "kind": "goal_after_start"},
        {"id": "90007", "name": "Kingsley Rovers vs Fairview", "minute": 42, "kind": "overprice"},
        {"id": "90008", "name": "Ridgeway FC vs Milltown", "minute": 61, "kind": "late_minute"},
    )

    def __init__(self) -> None:
        self.state = "stopped"
        self._started_monotonic: float | None = None
        self._started_at: datetime | None = None
        self._session_id: str | None = None
        self._events: list[dict[str, Any]] = []
        self._logs: list[dict[str, Any]] = []
        self._position: dict[str, Any] | None = None
        self._closed_position: dict[str, Any] | None = None
        self._trade_history: list[dict[str, Any]] = []
        self._trade_sequence = 0
        self._realized_profit = Decimal("0")
        self._available = self.INITIAL_BALANCE
        self._last_decisions: dict[str, str] = {}
        self._elapsed_final = 0

    @staticmethod
    def _price_for(event: dict[str, Any], elapsed: float) -> Decimal:
        kind = event["kind"]
        if kind == "trade":
            if elapsed < event["active_after"]:
                return Decimal("0.90")
            return Decimal(event["price"])
        if kind == "red_card":
            return Decimal("0.82") if elapsed >= 20 else Decimal("0.88")
        if kind == "score_already_open":
            return Decimal("0.78")
        if kind == "goal_after_start":
            return Decimal("0.84") if elapsed >= 24 else Decimal("0.90")
        if kind == "overprice":
            return Decimal("0.86")
        return Decimal("0.80")

    def start(self) -> dict[str, Any]:
        if self.state == "running":
            return {"ok": False, "reason": "synthetic_session_already_running"}
        now = datetime.now(timezone.utc)
        self._started_at = now
        self._session_id = uuid.uuid4().hex
        self._started_monotonic = time.monotonic()
        self._available = self.INITIAL_BALANCE
        self._position = None
        self._closed_position = None
        self._trade_history = []
        self._trade_sequence = 0
        self._realized_profit = Decimal("0")
        self._logs = []
        self._last_decisions = {}
        self._elapsed_final = 0
        self._events = []
        for scenario in self.SCENARIOS:
            self._events.append({
                **scenario,
                "home_score": 0,
                "away_score": 0,
                "home_red": 0,
                "away_red": 0,
                "minute": scenario["minute"],
                "base_minute": scenario["minute"],
                "best_ask": "0.90",
                "eligible": False,
                "decision_reason": "not_evaluated",
                "action": "waiting",
            })
        self.state = "running"
        self._log("SESSION_STARTED", "Sesiune sintetică pornită manual; sold virtual separat: 50 USDC; maximum trei tranzacții.")
        self.tick()
        return {"ok": True, "state": self.state, "events": len(self._events), "max_trades": self.MAX_TRADES}

    def stop(self) -> dict[str, Any]:
        if self.state != "running":
            return {"ok": False, "reason": "synthetic_session_not_running"}
        self._elapsed_final = max(0, int(time.monotonic() - (self._started_monotonic or time.monotonic())))
        self.state = "stopped"
        self._log("SESSION_STOPPED", "Sesiune sintetică oprită manual.")
        return {"ok": True, "state": self.state}

    def _log(self, event_type: str, message: str, event: dict[str, Any] | None = None) -> None:
        elapsed = 0
        if self._started_monotonic is not None:
            elapsed = max(0, int(time.monotonic() - self._started_monotonic))
        self._logs.append({
            "elapsed_seconds": elapsed,
            "type": event_type,
            "message": message,
            "match_name": event.get("name") if event else None,
        })
        self._logs = self._logs[-100:]

    def _record_trade(self, event_type: str, position: dict[str, Any]) -> None:
        self._trade_history.append({
            "sequence": self._trade_sequence,
            "type": event_type,
            "source_match_id": position["source_match_id"],
            "match_name": position["match_name"],
            "position": copy.deepcopy(position),
            "elapsed_seconds": max(0, int(time.monotonic() - (self._started_monotonic or time.monotonic()))),
        })

    def tick(self) -> dict[str, Any]:
        if self.state != "running" or self._started_monotonic is None or self._started_at is None:
            return self.status()
        elapsed = max(0.0, time.monotonic() - self._started_monotonic)
        now = datetime.now(timezone.utc)
        matches: list[dict[str, Any]] = []
        markets: dict[str, dict[str, Any]] = {}

        for event in self._events:
            kind = event["kind"]
            minute = event["base_minute"] + int(elapsed // 12)
            home_score = 1 if kind == "score_already_open" or (kind == "goal_after_start" and elapsed >= 24) else 0
            home_red = 1 if kind == "red_card" and elapsed >= 12 else 0
            best_ask = self._price_for(event, elapsed)
            event.update({
                "minute": min(69, minute),
                "home_score": home_score,
                "away_score": 0,
                "home_red": home_red,
                "away_red": 0,
                "best_ask": str(best_ask),
            })
            kickoff = self._started_at - timedelta(minutes=event["base_minute"])
            match = {
                "source_match_id": event["id"],
                "source": {"fixture_id": int(event["id"])},
                "home_team": {"name": event["name"].split(" vs ")[0]},
                "away_team": {"name": event["name"].split(" vs ")[1]},
                "competition": {"name": "SYNTHETIC TEST LEAGUE"},
                "kickoff_utc": _utc(kickoff),
                "updated_at_utc": _utc(now),
                "status": "live",
                "status_short": "1H" if event["minute"] < 45 else "2H",
                "minute": event["minute"],
                "score": {"home": home_score, "away": 0},
                "cards": {"home_red": home_red, "away_red": 0},
            }
            market = {
                "status": "matched",
                "market_scope": "over_0_5_goals_yes",
                "quote_valid": True,
                "quote_connection": "websocket",
                "quote_confirmed_at_utc": _utc(now),
                "book": {
                    "depth_valid": True,
                    "best_ask": str(best_ask),
                    "asks": [{"price": str(best_ask), "size": "1000"}],
                },
            }
            matches.append(match)
            markets[event["id"]] = market

        decisions = []
        for match in matches:
            decision = evaluate_entry_candidate(match, markets.get(str(match["source_match_id"])), now)
            # The synthetic acceptance contract is deliberately stricter than the
            # shared PAPER evaluator: no synthetic entry after minute 60.
            if decision.eligible and int(match["minute"]) > 60:
                decision = EntryDecision(
                    decision.source_match_id,
                    False,
                    "minute_limit_reached",
                    decision.kickoff_utc,
                    decision.fixture_id,
                    decision.best_ask,
                )
            decisions.append(decision)
        decision_by_id = {item.source_match_id: item for item in decisions}
        traded_ids = {item["source_match_id"] for item in self._trade_history if item["type"] == "BUY"}
        eligible_new = [item for item in decisions if item.eligible and item.source_match_id not in traded_ids]
        eligible_new.sort(key=lambda item: (item.kickoff_utc or "", item.fixture_id or 0))
        selected = eligible_new[0] if eligible_new else None

        for event in self._events:
            decision = decision_by_id[event["id"]]
            event["eligible"] = decision.eligible
            event["decision_reason"] = decision.reason
            previous = self._last_decisions.get(event["id"])
            if previous != decision.reason:
                self._log("DECISION", f"{event['name']}: {decision.reason}; cotă {event['best_ask']}.", event)
                self._last_decisions[event["id"]] = decision.reason
            if self._position and self._position["source_match_id"] != event["id"]:
                event["action"] = "blocked_global_position"
            elif self._position and self._position["source_match_id"] == event["id"]:
                event["action"] = "virtual_position_open"
            elif event["id"] in traded_ids:
                event["action"] = "already_traded"
            else:
                event["action"] = "eligible_waiting" if decision.eligible else "not_eligible"

        if self._position is not None:
            held_seconds = elapsed - float(self._position["entry_elapsed_seconds"])
            if held_seconds >= self.HOLD_SECONDS:
                self._execute_sell()
                traded_ids.add(str(self._closed_position["source_match_id"]))

        if selected and self._position is None and self._trade_sequence < self.MAX_TRADES and elapsed < self.DURATION_SECONDS:
            event = next(item for item in self._events if item["id"] == selected.source_match_id)
            fill = simulate_fok_buy_budget(
                self.ENTRY_BUDGET,
                markets[selected.source_match_id]["book"]["asks"],
                lambda _price, _shares: Decimal("0"),
            )
            if fill.accepted:
                shares = sum((item["shares"] for item in fill.fills), Decimal("0"))
                self._available -= fill.total_amount
                self._trade_sequence += 1
                self._position = {
                    "source_match_id": selected.source_match_id,
                    "match_name": event["name"],
                    "average_entry_price": str(fill.gross_amount / shares),
                    "shares": str(shares),
                    "invested": str(fill.total_amount),
                    "entry_minute": event["minute"],
                    "entry_time": _utc(now),
                    "entry_elapsed_seconds": elapsed,
                    "trade_sequence": self._trade_sequence,
                    "status": "open",
                }
                self._closed_position = None
                event["action"] = "VIRTUAL_BUY"
                self._record_trade("BUY", self._position)
                self._log("VIRTUAL_BUY", f"BUY virtual #{self._trade_sequence}: {event['name']} la {event['best_ask']} (buget 10 USDC).", event)
            else:
                event["action"] = "buy_refused:" + fill.reason
                self._log("BUY_REFUSED", f"{event['name']}: {fill.reason}.", event)

        if elapsed >= self.DURATION_SECONDS:
            if self._position is not None:
                self._execute_sell()
            self._elapsed_final = self.DURATION_SECONDS
            self.state = "completed"
            self._log("SESSION_COMPLETED", "Sesiunea sintetică s-a încheiat.")
        return self.status()

    def _execute_sell(self) -> dict[str, Any]:
        if self._position is None:
            return {"ok": False, "reason": "synthetic_open_position_not_found"}
        shares = Decimal(self._position["shares"])
        invested = Decimal(self._position["invested"])
        fill = simulate_take_profit_sell(
            shares,
            [{"price": str(self.SYNTHETIC_EXIT_BID), "size": str(shares)}],
            lambda _price, _quantity: Decimal("0"),
        )
        if not fill.accepted:
            self._log("VIRTUAL_SELL_REFUSED", f"SELL virtual refuzat: {fill.reason}.")
            return {"ok": False, "reason": fill.reason}
        proceeds = fill.total_amount
        profit = proceeds - invested
        closed = {
            **self._position,
            "status": "closed",
            "exit_price": str(self.SYNTHETIC_EXIT_BID),
            "exit_proceeds": str(proceeds),
            "exit_time": _utc(datetime.now(timezone.utc)),
            "realized_profit": str(profit),
            "outcome": "synthetic_take_profit",
        }
        self._available += proceeds
        self._realized_profit += profit
        self._closed_position = closed
        self._position = None
        self._record_trade("SELL", closed)
        self._log(
            "VIRTUAL_SELL",
            f"SELL virtual #{closed['trade_sequence']}: {closed['match_name']} la {self.SYNTHETIC_EXIT_BID}; încasare {proceeds} USDC; rezultat {profit} USDC.",
        )
        return {"ok": True, "closed_position": copy.deepcopy(closed)}

    def close_position(self) -> dict[str, Any]:
        """Manual close remains available only after the synthetic session is stopped."""
        if self.state == "running":
            return {"ok": False, "reason": "synthetic_session_must_finish_before_close"}
        return self._execute_sell()

    def status(self) -> dict[str, Any]:
        elapsed = self._elapsed_final
        if self.state == "running" and self._started_monotonic is not None:
            elapsed = max(0, int(time.monotonic() - self._started_monotonic))
        locked = Decimal(self._position["invested"]) if self._position else Decimal("0")
        return {
            "mode": "synthetic_only",
            "session_id": self._session_id,
            "state": self.state,
            "elapsed_seconds": elapsed,
            "duration_seconds": self.DURATION_SECONDS,
            "initial_balance": str(self.INITIAL_BALANCE),
            "available_balance": str(self._available),
            "locked_balance": str(locked),
            "open_position": copy.deepcopy(self._position),
            "closed_position": copy.deepcopy(self._closed_position),
            "realized_profit": str(self._realized_profit),
            "total_balance": str(self._available + locked),
            "synthetic_exit_bid": str(self.SYNTHETIC_EXIT_BID),
            "max_trades": self.MAX_TRADES,
            "completed_trades": self._trade_sequence if self._position is None else self._trade_sequence - 1,
            "trade_history": copy.deepcopy(self._trade_history),
            "events": copy.deepcopy(self._events),
            "logs": copy.deepcopy(self._logs[-40:]),
            "real_data_access": False,
            "real_order_execution": False,
        }

from __future__ import annotations

import copy
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from .paper import evaluate_entry_candidate, select_first_eligible, simulate_fok_buy_budget, simulate_take_profit_sell


def _utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class SyntheticPaperSimulator:
    """Isolated in-memory PAPER simulator. It never reads AlohaScan or Polymarket."""

    INITIAL_BALANCE = Decimal("50")
    ENTRY_BUDGET = Decimal("10")
    DURATION_SECONDS = 60
    SYNTHETIC_EXIT_BID = Decimal("0.99")

    SCENARIOS = (
        {"id": "90001", "name": "Northbridge FC vs Riverside United", "minute": 12, "kind": "odds_ladder"},
        {"id": "90002", "name": "Harbor City vs Mountain Rovers", "minute": 24, "kind": "red_card"},
        {"id": "90003", "name": "Eastvale Athletic vs Kingsport", "minute": 32, "kind": "score_already_open"},
        {"id": "90004", "name": "Westhaven Town vs Lakewood FC", "minute": 58, "kind": "goal_after_start"},
        {"id": "90005", "name": "Oldcastle FC vs Greenford", "minute": 60, "kind": "control"},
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
        self._realized_profit = Decimal("0")
        self._available = self.INITIAL_BALANCE
        self._last_decisions: dict[str, str] = {}
        self._elapsed_final = 0

    @staticmethod
    def _price_for(kind: str, elapsed: float) -> Decimal:
        if kind == "odds_ladder":
            step = min(4, int(elapsed // 12))
            return (Decimal("0.89") - Decimal(step) / Decimal("100")).quantize(Decimal("0.01"))
        if kind == "red_card":
            return Decimal("0.82") if elapsed >= 50 else Decimal("0.88")
        if kind == "score_already_open":
            return Decimal("0.78")
        if kind == "goal_after_start":
            return Decimal("0.84") if elapsed >= 38 else Decimal("0.90")
        return Decimal("0.91")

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
                "best_ask": "0.89",
                "eligible": False,
                "decision_reason": "not_evaluated",
                "action": "waiting",
            })
        self.state = "running"
        self._log("SESSION_STARTED", "Sesiune sintetică pornită manual; sold virtual separat: 50 USDC.")
        self.tick()
        return {"ok": True, "state": self.state, "events": len(self._events)}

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
        item = {
            "elapsed_seconds": elapsed,
            "type": event_type,
            "message": message,
            "match_name": event.get("name") if event else None,
        }
        self._logs.append(item)
        self._logs = self._logs[-80:]

    def tick(self) -> dict[str, Any]:
        if self.state != "running" or self._started_monotonic is None or self._started_at is None:
            return self.status()
        elapsed = max(0.0, time.monotonic() - self._started_monotonic)
        now = datetime.now(timezone.utc)
        matches: list[dict[str, Any]] = []
        markets: dict[str, dict[str, Any]] = {}

        for event in self._events:
            kind = event["kind"]
            minute = event["base_minute"] + int(elapsed // 6)
            home_score = 1 if kind == "score_already_open" or (kind == "goal_after_start" and elapsed >= 30) else 0
            away_score = 0
            home_red = 1 if kind == "red_card" and elapsed >= 20 else 0
            best_ask = self._price_for(kind, elapsed)
            event.update({
                "minute": min(69, minute),
                "home_score": home_score,
                "away_score": away_score,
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
                "score": {"home": home_score, "away": away_score},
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

        selected, decisions = select_first_eligible(matches, markets, now)
        decision_by_id = {item.source_match_id: item for item in decisions}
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
            else:
                event["action"] = "eligible_waiting" if decision.eligible else "not_eligible"

        if selected and self._position is None:
            match = next(item for item in matches if item["source_match_id"] == selected.source_match_id)
            market = markets[selected.source_match_id]
            fill = simulate_fok_buy_budget(
                self.ENTRY_BUDGET,
                market["book"]["asks"],
                lambda _price, _shares: Decimal("0"),
            )
            event = next(item for item in self._events if item["id"] == selected.source_match_id)
            if fill.accepted:
                self._available -= fill.total_amount
                self._position = {
                    "source_match_id": selected.source_match_id,
                    "match_name": event["name"],
                    "average_entry_price": str(fill.gross_amount / sum((item["shares"] for item in fill.fills), Decimal("0"))),
                    "shares": str(sum((item["shares"] for item in fill.fills), Decimal("0"))),
                    "invested": str(fill.total_amount),
                    "entry_minute": event["minute"],
                    "entry_time": _utc(now),
                    "status": "open",
                }
                event["action"] = "VIRTUAL_BUY"
                self._log("VIRTUAL_BUY", f"BUY virtual: {event['name']} la {event['best_ask']} (buget 10 USDC).", event)
            else:
                event["action"] = "buy_refused:" + fill.reason
                self._log("BUY_REFUSED", f"{event['name']}: {fill.reason}.", event)

        if elapsed >= self.DURATION_SECONDS:
            self._elapsed_final = self.DURATION_SECONDS
            self.state = "completed"
            self._log("SESSION_COMPLETED", "Scenariile au ajuns la finalul intervalului automat.")
            if self._position is not None:
                close_result = self.close_position()
                if not close_result.get("ok"):
                    self._log("AUTO_CLOSE_FAILED", f"Închiderea automată a eșuat: {close_result.get('reason', 'unknown')}.")
        return self.status()


    def close_position(self) -> dict[str, Any]:
        """Close the synthetic position at a deterministic 99-cent test bid."""
        if self.state == "running":
            return {"ok": False, "reason": "synthetic_session_must_finish_before_close"}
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
        self._realized_profit = profit
        self._closed_position = closed
        self._position = None
        self._log(
            "VIRTUAL_SELL",
            f"SELL virtual: {closed['match_name']} la {self.SYNTHETIC_EXIT_BID}; încasare {proceeds} USDC; rezultat {profit} USDC.",
        )
        return {"ok": True, "closed_position": copy.deepcopy(closed)}

    def status(self) -> dict[str, Any]:
        elapsed = self._elapsed_final
        if self.state == "running" and self._started_monotonic is not None:
            elapsed = max(0, int(time.monotonic() - self._started_monotonic))
        return {
            "mode": "synthetic_only",
            "session_id": self._session_id,
            "state": self.state,
            "elapsed_seconds": elapsed,
            "duration_seconds": self.DURATION_SECONDS,
            "initial_balance": str(self.INITIAL_BALANCE),
            "available_balance": str(self._available),
            "locked_balance": str(Decimal(self._position["invested"]) if self._position else Decimal("0")),
            "open_position": copy.deepcopy(self._position),
            "closed_position": copy.deepcopy(self._closed_position),
            "realized_profit": str(self._realized_profit),
            "total_balance": str(self._available + (Decimal(self._position["invested"]) if self._position else Decimal("0"))),
            "synthetic_exit_bid": str(self.SYNTHETIC_EXIT_BID),
            "events": copy.deepcopy(self._events),
            "logs": copy.deepcopy(self._logs[-30:]),
            "real_data_access": False,
            "real_order_execution": False,
        }

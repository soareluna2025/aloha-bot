from __future__ import annotations

import asyncio
import copy
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from backend.app.live_trading import plan_limit_entry
from backend.app.paper import evaluate_entry_candidate
from backend.app.private_market_data import (
    PrivateMarketData,
    best_ask_display,
    find_event_for_match,
    normalize_team,
    parse_order_book,
)

NOW = datetime(2026, 12, 19, 20, 0, tzinfo=timezone.utc)
KICKOFF = "2026-12-19T19:30:00Z"
FORBIDDEN = {"create_market_order", "post_order", "cancel_wallet_orders", "redeem_positions"}
COND = "0xcond"


def match(source_id="1001", home="Inter Miami", away="Orlando City", minute=20) -> dict:
    return {
        "source_match_id": source_id, "source": {"fixture_id": int(source_id)},
        "home_team": {"name": home}, "away_team": {"name": away},
        "kickoff_utc": KICKOFF, "updated_at_utc": NOW.isoformat().replace("+00:00", "Z"),
        "status": "live", "status_short": "1H", "minute": minute, "added_time": 0,
        "score": {"home": 0, "away": 0}, "cards": {"home_red": 0, "away_red": 0},
    }


def total_market(mid="m-over05", question="Inter Miami vs. Orlando City: O/U 0.5", line=0.5,
                 labels=("Over", "Under"), tokens=("tok-over", "tok-under"), kind="totals") -> dict:
    """Shape of polymarket.models.gamma.market.Market.model_dump (SDK 0.24.0)."""
    return {
        "id": mid, "slug": mid, "condition_id": COND, "question": question,
        "state": {"active": True, "closed": False, "accepting_orders": True, "enable_order_book": True},
        "outcomes": {
            "yes": {"label": labels[0], "token_id": tokens[0], "position_id": "pos-" + tokens[0], "price": "0.8"},
            "no": {"label": labels[1], "token_id": tokens[1], "position_id": "pos-" + tokens[1], "price": "0.2"},
        },
        "trading": {"minimum_tick_size": "0.001", "fees_enabled": True,
                    "fee_schedule": {"exponent": 1, "rate": "0.03", "taker_only": True, "rebate_rate": "0.25"}},
        "resolution": {"resolution_status": "active", "uma_resolution_status": None},
        "sports": {"sports_market_type": kind, "line": line, "game_id": "77"},
    }


def event(eid="e1", title="Inter Miami vs. Orlando City", start="2026-12-19T19:30:00Z", markets=None,
          home="Inter Miami", away="Orlando City") -> dict:
    return {"id": eid, "title": title, "state": {"closed": False},
            "schedule": {"start_time": start},
            "sports": {"home_team_name": home, "away_team_name": away},
            "markets": markets if markets is not None else [
                total_market(),
                total_market("m-over25", "Inter Miami vs. Orlando City: O/U 2.5", 2.5, tokens=("a", "b")),
                total_market("m-team", "Inter Miami Team Total O/U 0.5", 0.5, tokens=("c", "d"), kind="team_totals"),
                total_market("m-half", "1st Half O/U 0.5", 0.5, tokens=("e", "f")),
            ]}


def order_book(asks=None, tick="0.001", asset="tok-over", cond=COND, timestamp=None) -> dict:
    return {"market": cond, "condition_id": cond, "asset_id": asset, "timestamp": timestamp,
            "bids": [{"price": "0.80", "size": "100"}],
            # SDK order: asks are descending (highest first).
            "asks": asks if asks is not None else [{"price": "0.84", "size": "900"}, {"price": "0.83", "size": "500"}],
            "min_order_size": "5", "tick_size": tick, "neg_risk": False}


class FakeClient:
    def __init__(self, events=None, patch=None, book=None):
        self.events = events if events is not None else [event()]
        self.patch = patch or (lambda detail: detail)
        self.book = book if book is not None else order_book()
        self.calls: list[str] = []

    def __getattr__(self, name):
        if name in FORBIDDEN:
            raise AssertionError(f"order method {name} must never be reached")
        raise AttributeError(name)

    async def get_sports(self):
        self.calls.append("get_sports")
        return [{"id": 1, "sport": "soccer"}]

    async def list_events(self, **filters):
        self.calls.append("list_events")
        return self.events

    async def get_market(self, *, id=None, slug=None, url=None, include_tag=None, locale=None):
        self.calls.append(f"get_market:{id or slug}")
        for item in self.events:
            for market in item["markets"]:
                if market["id"] == id or market["slug"] == slug:
                    return self.patch(copy.deepcopy(market))
        raise KeyError(id)

    async def get_order_book(self, *, asset_id=None, token_id=None):
        self.calls.append(f"get_order_book:{asset_id}")
        return self.book


def run(coro):
    return asyncio.run(coro)


def service(client, **kwargs) -> PrivateMarketData:
    return PrivateMarketData(client, clock=lambda: NOW, **kwargs)


def with_state(**state):
    def apply(detail):
        detail["state"].update(state)
        return detail
    return apply


class EventMatchingTests(unittest.TestCase):
    def test_team_names_ignore_accents_case_and_club_noise(self):
        self.assertEqual(normalize_team("Atlético de Madrid FC"), normalize_team("atletico madrid"))

    def test_requires_both_teams_and_start_time(self):
        found, reason = find_event_for_match(match(), [event()])
        self.assertEqual((found["id"], reason), ("e1", "event_matched"))
        _, reason = find_event_for_match(match(away="Chicago Fire"), [event()])
        self.assertEqual(reason, "event_not_found")
        late = event(start="2026-12-20T19:30:00Z")
        _, reason = find_event_for_match(match(), [late])
        self.assertEqual(reason, "event_not_found")

    def test_two_plausible_events_fail_closed(self):
        _, reason = find_event_for_match(match(), [event("e1"), event("e2")])
        self.assertEqual(reason, "event_ambiguous")


class MarketResolutionTests(unittest.TestCase):
    def test_selects_only_match_total_over_0_5_over_token(self):
        client = FakeClient()
        result = run(service(client).resolve_market(match(), [event()]))
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["market_scope"], "over_0_5_goals_yes")
        self.assertEqual(result["yes_asset_id"], "tok-over")
        self.assertEqual(result["market_id"], "m-over05")
        self.assertEqual(result["condition_id"], COND)
        self.assertIn("get_order_book:tok-over", client.calls)
        self.assertNotIn("get_order_book:tok-under", client.calls)
        self.assertEqual(result["book"]["best_ask"], "0.83")
        self.assertEqual(result["book"]["tick_size"], "0.001")
        self.assertEqual(result["minimum_tick_size"], "0.001")
        self.assertEqual(result["fee_info"]["supported"], True)
        self.assertEqual((result["fee_info"]["rate"], result["fee_info"]["exponent"]), ("0.03", "1"))
        self.assertEqual(result["quote_connection"], "rest")

    def test_team_total_half_total_and_other_lines_are_never_chosen(self):
        only_bad = event(markets=[
            total_market("m-team", "Inter Miami Team Total O/U 0.5", tokens=("c", "d"), kind="team_totals"),
            total_market("m-half", "1st Half O/U 0.5", tokens=("e", "f")),
            total_market("m-25", "Inter Miami vs. Orlando City: O/U 2.5", 2.5, tokens=("a", "b")),
        ])
        result = run(service(FakeClient(events=[only_bad])).resolve_market(match(), [only_bad]))
        self.assertEqual(result["status"], "unmatched")
        self.assertEqual(result["reason"], "over_0_5_market_not_found")

    def test_team_total_without_a_kind_is_excluded_by_team_name(self):
        team = event(markets=[total_market("m-team", "Orlando City O/U 0.5", tokens=("c", "d"), kind="")])
        result = run(service(FakeClient(events=[team])).resolve_market(match(), [team]))
        self.assertEqual(result["reason"], "over_0_5_market_not_found")

    def test_yes_slot_labelled_under_is_never_used(self):
        odd = event(markets=[total_market(labels=("Under", "Over"))])
        result = run(service(FakeClient(events=[odd])).resolve_market(match(), [odd]))
        self.assertEqual(result["status"], "unmatched")

    def test_two_match_total_candidates_are_ambiguous(self):
        twin = event(markets=[total_market("a"), total_market("b", tokens=("x", "y"))])
        result = run(service(FakeClient(events=[twin])).resolve_market(match(), [twin]))
        self.assertEqual(result["reason"], "over_0_5_market_ambiguous")

    def test_closed_not_accepting_or_resolving_market_is_not_matched(self):
        closed = FakeClient(patch=with_state(closed=True))
        self.assertEqual(run(service(closed).resolve_market(match(), [event()]))["reason"],
                         "market_closed_or_status_unknown")
        unknown = FakeClient(patch=lambda d: {**d, "state": {"active": True}})
        self.assertEqual(run(service(unknown).resolve_market(match(), [event()]))["reason"],
                         "market_closed_or_status_unknown")
        paused = FakeClient(patch=with_state(accepting_orders=False))
        self.assertEqual(run(service(paused).resolve_market(match(), [event()]))["reason"],
                         "market_not_accepting_orders")

        def proposed(detail):
            detail["resolution"]["uma_resolution_status"] = "proposed"
            return detail
        self.assertEqual(run(service(FakeClient(patch=proposed)).resolve_market(match(), [event()]))["reason"],
                         "market_resolved_or_resolving")

        def resolved(detail):
            detail["resolution"]["resolution_status"] = "resolved"
            return detail
        self.assertEqual(run(service(FakeClient(patch=resolved)).resolve_market(match(), [event()]))["reason"],
                         "market_resolved_or_resolving")

    def test_missing_fee_schedule_is_reported_not_estimated(self):
        def no_fee(detail):
            detail["trading"]["fee_schedule"] = None
            return detail
        result = run(service(FakeClient(patch=no_fee)).resolve_market(match(), [event()]))
        self.assertEqual(result["fee_info"]["supported"], False)

    def test_book_for_another_asset_or_condition_is_rejected(self):
        other_asset = FakeClient(book=order_book(asset="tok-under"))
        self.assertEqual(run(service(other_asset).resolve_market(match(), [event()]))["reason"],
                         "order_book_asset_mismatch")
        other_cond = FakeClient(book=order_book(cond="0xother"))
        self.assertEqual(run(service(other_cond).resolve_market(match(), [event()]))["reason"],
                         "order_book_condition_mismatch")

    def test_client_failure_never_produces_a_price(self):
        class Broken(FakeClient):
            async def get_order_book(self, *, asset_id=None, token_id=None):
                raise RuntimeError("down")
        result = run(service(Broken()).resolve_market(match(), [event()]))
        self.assertEqual(result["status"], "unmatched")
        self.assertEqual(best_ask_display(result), "—")


class AssetIdCandidateTests(unittest.TestCase):
    def test_falls_back_to_position_id_when_token_id_is_not_a_book_id(self):
        class OnlyPosition(FakeClient):
            async def get_order_book(self, *, asset_id=None, token_id=None):
                self.calls.append(f"get_order_book:{asset_id}")
                if asset_id != "pos-tok-over":
                    raise KeyError(asset_id)
                return order_book(asset=asset_id)
        client = OnlyPosition()
        result = run(service(client).resolve_market(match(), [event()]))
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["yes_asset_id"], "pos-tok-over")
        self.assertEqual([c for c in client.calls if c.startswith("get_order_book")],
                         ["get_order_book:tok-over", "get_order_book:pos-tok-over"])

    def test_v2_markets_try_the_position_id_first_and_never_the_under_token(self):
        v2 = total_market()
        v2["version"] = "v2"
        evt = event(markets=[v2])

        class Echo(FakeClient):
            async def get_order_book(self, *, asset_id=None, token_id=None):
                self.calls.append(f"get_order_book:{asset_id}")
                return order_book(asset=asset_id)
        client = Echo(events=[evt])
        result = run(service(client).resolve_market(match(), [evt]))
        self.assertEqual(result["yes_asset_id"], "pos-tok-over")
        self.assertEqual([c for c in client.calls if c.startswith("get_order_book")],
                         ["get_order_book:pos-tok-over"])
        self.assertFalse(any("under" in c for c in client.calls))

    def test_every_candidate_failing_gives_no_price(self):
        class AllDown(FakeClient):
            async def get_order_book(self, *, asset_id=None, token_id=None):
                raise RuntimeError("down")
        result = run(service(AllDown()).resolve_market(match(), [event()]))
        self.assertEqual(result["status"], "unmatched")
        self.assertTrue(result["reason"].startswith("market_data_unavailable"))


class OrderBookTests(unittest.TestCase):
    def test_missing_tick_size_invalidates_the_book(self):
        parsed = parse_order_book({"asks": [{"price": "0.8", "size": "10"}]}, NOW)
        self.assertFalse(parsed["depth_valid"])
        self.assertIsNone(parsed["tick_size"])

    def test_bad_level_or_empty_asks_invalidate_the_book(self):
        for asks in ([], [{"price": "1.2", "size": "5"}], [{"price": "0.8", "size": "0"}], None):
            self.assertFalse(parse_order_book({"tick_size": "0.01", "asks": asks}, NOW)["depth_valid"])

    def test_quiet_book_with_old_last_change_is_valid_and_reports_its_age(self):
        old = (NOW - timedelta(seconds=600)).isoformat()
        parsed = parse_order_book({"tick_size": "0.01", "timestamp": old,
                                   "asks": [{"price": "0.8", "size": "10"}]}, NOW)
        self.assertTrue(parsed["depth_valid"])
        self.assertEqual(parsed["best_ask"], "0.8")
        self.assertEqual(parsed["book_age_seconds"], 600)

    def test_invalid_reason_and_age_are_reported(self):
        self.assertEqual(parse_order_book({"asks": [{"price": "0.8", "size": "10"}]}, NOW)["invalid_reason"], "tick_size")
        self.assertEqual(parse_order_book({"tick_size": "0.01", "asks": []}, NOW)["invalid_reason"], "no_asks")
        self.assertEqual(parse_order_book({"tick_size": "0.01", "asks": [{"price": "1.2", "size": "5"}]}, NOW)["invalid_reason"], "bad_level")
        ok = parse_order_book({"tick_size": "0.01", "asks": [{"price": "0.8", "size": "10"}]}, NOW)
        self.assertIsNone(ok["invalid_reason"])

    def test_descending_sdk_asks_are_sorted_and_best_ask_is_the_minimum(self):
        parsed = parse_order_book({"tick_size": "0.01", "asks": [
            {"price": "0.9", "size": "1"}, {"price": "0.8", "size": "2"}]}, NOW)
        self.assertEqual(parsed["best_ask"], "0.8")
        self.assertEqual([lvl["price"] for lvl in parsed["asks"]], ["0.8", "0.9"])


class DisplayTests(unittest.TestCase):
    def test_best_ask_in_cents_or_dash(self):
        result = run(service(FakeClient()).resolve_market(match(), [event()]))
        self.assertEqual(best_ask_display(result), "83¢")
        self.assertEqual(best_ask_display(None), "—")
        self.assertEqual(best_ask_display({"status": "unmatched"}), "—")
        half = {"status": "matched", "book": {"depth_valid": True, "best_ask": "0.835"}}
        self.assertEqual(best_ask_display(half), "83.5¢")


class ScaleAndSafetyTests(unittest.TestCase):
    def test_two_hundred_matches_use_one_discovery_call(self):
        matches, evs = [], []
        for i in range(200):
            home, away = f"Home{i}", f"Away{i}"
            matches.append(match(str(2000 + i), home, away))
            evs.append(event(f"e{i}", f"{home} vs. {away}", home=home, away=away, markets=[
                total_market(f"m{i}", f"{home} vs. {away}: O/U 0.5", tokens=(f"o{i}", f"u{i}"))]))

        class Many(FakeClient):
            async def get_order_book(self, *, asset_id=None, token_id=None):
                self.calls.append(f"get_order_book:{asset_id}")
                return order_book(asset=asset_id)
        client = Many(events=evs)
        results = run(service(client).resolve_markets(matches))
        self.assertEqual(len(results), 200)
        self.assertTrue(all(r["status"] == "matched" for r in results.values()))
        self.assertEqual(client.calls.count("list_events"), 1)

    def test_the_prices_of_six_matches_and_three_bets_are_read_together(self):
        """AlohaScan keeps six matches at the bot, next to those with a bet: reading one after another would be too slow."""
        teams = [(str(3000 + i), f"Home{i}", f"Away{i}") for i in range(9)]
        evs = [event(f"e{i}", f"{home} vs. {away}", home=home, away=away, markets=[
            total_market(f"m{i}", f"{home} vs. {away}: O/U 0.5", tokens=(f"o{i}", f"u{i}"))])
            for i, (_, home, away) in enumerate(teams)]
        running, most = 0, 0

        class Slow(FakeClient):
            async def get_order_book(self, *, asset_id=None, token_id=None):
                nonlocal running, most
                running += 1
                most = max(most, running)
                await asyncio.sleep(0.05)
                running -= 1
                return order_book(asset=asset_id)
        results = run(service(Slow(events=evs)).resolve_markets([match(*item) for item in teams]))
        self.assertEqual([item["quote_valid"] for item in results.values()], [True] * 9)
        self.assertGreaterEqual(most, 8)  # so nine prices take two rounds at most, once a second, and stay fresh for 15 s

    def test_discovery_failure_marks_every_match_unmatched(self):
        class NoDiscovery(FakeClient):
            async def list_events(self, **filters):
                raise RuntimeError("down")
        results = run(service(NoDiscovery()).resolve_markets([match(), match("1002", "A", "B")]))
        self.assertTrue(all(r["status"] == "unmatched" for r in results.values()))

    def test_no_order_method_is_ever_called(self):
        client = FakeClient()
        run(service(client).resolve_markets([match()]))
        self.assertFalse(any(name in call for call in client.calls for name in FORBIDDEN))


class PlannerContractTests(unittest.TestCase):
    def test_result_feeds_the_existing_entry_planner(self):
        result = run(service(FakeClient()).resolve_market(match(), [event()]))
        decision = evaluate_entry_candidate(match(), result, NOW)
        self.assertTrue(decision.eligible, decision.reason)
        plan = plan_limit_entry(
            {**match(), "lambda_total": 3.1}, result,
            {"stake_mode": "fixed", "stake_amount_usdc": 100, "buy_steps_x100": [8500] * 6, "exclude_minute": 70, "min_minute": 15},
            Decimal("500"), NOW,
        )
        self.assertTrue(plan.decision.eligible)
        self.assertEqual(plan.asset_id, "tok-over")

    def test_ask_above_ceiling_is_rejected_by_the_existing_rules(self):
        high = FakeClient(book=order_book(asks=[{"price": "0.90", "size": "500"}]))
        result = run(service(high).resolve_market(match(), [event()]))
        decision = evaluate_entry_candidate(match(), result, NOW)
        self.assertFalse(decision.eligible)


class ArchitectureGuardTests(unittest.TestCase):
    def test_module_has_no_public_client_or_forbidden_tokens(self):
        from pathlib import Path
        source = (Path(__file__).resolve().parents[1] / "app" / "private_market_data.py").read_text(encoding="utf-8")
        for token in ("AsyncPublicClient", "PolymarketPublicAccountSync", "PUBLIC_ACCOUNT_SYNC",
                      "POLYMARKET_ACCOUNT_SYNC", "httpx", "gamma-api", "clob.polymarket.com"):
            self.assertNotIn(token, source)


if __name__ == "__main__":
    unittest.main()


def test_team_name_written_as_one_or_two_words_matches():
    from backend.app.private_market_data import _sets_match, normalize_team

    assert _sets_match(normalize_team("Rasi Salai United"), normalize_team("Rasisalai United"))
    assert not _sets_match(normalize_team("Manchester United"), normalize_team("Manchester City"))

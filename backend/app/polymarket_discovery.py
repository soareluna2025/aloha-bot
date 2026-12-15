from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timezone
from typing import Any

GAMMA_BASE = "https://gamma-api.polymarket.com"
SOCCER_TAG_ID = "100350"
CACHE_SECONDS = 60
STRONG_MS = 3 * 60 * 60 * 1000
WEAK_MS = 60 * 60 * 1000
DROP = {
    "fc", "sc", "ac", "cf", "afc", "sco", "cd", "ud", "sd", "fk", "sk",
    "bk", "if", "ik", "as", "ss", "us", "club", "de", "the", "da", "del",
    "la", "le", "el", "cs", "ca", "cr", "sv", "vfb", "vfl", "tsv", "sg",
    "fsv", "rc", "rcd",
}
ALIASES = {
    "lyonnais": "lyon", "internazionale": "inter", "munchen": "munich",
    "utd": "united", "man": "manchester", "st": "saint",
}


def _tokens(value: Any) -> list[str]:
    raw = unicodedata.normalize("NFD", str(value or "").casefold())
    raw = "".join(ch for ch in raw if not unicodedata.combining(ch))
    raw = re.sub(r"&", " and ", raw)
    raw = re.sub(r"[^a-z0-9 ]+", " ", raw)
    return [
        ALIASES.get(token, token)
        for token in raw.split()
        if token and token not in DROP and not re.fullmatch(r"\d{4}", token)
    ]


def _dice(left: str, right: str) -> float:
    if len(left) < 2 or len(right) < 2:
        return 1.0 if left == right else 0.0

    def pairs(value: str) -> dict[str, int]:
        result: dict[str, int] = {}
        for i in range(len(value) - 1):
            pair = value[i:i + 2]
            result[pair] = result.get(pair, 0) + 1
        return result

    a, b = pairs(left), pairs(right)
    overlap = sum(min(count, b.get(key, 0)) for key, count in a.items())
    return 2 * overlap / ((len(left) - 1) + (len(right) - 1))


def _token_score(left: str, right: str) -> float:
    if left == right:
        return 1.0
    size = min(len(left), len(right))
    if size >= 4 and (left.startswith(right) or right.startswith(left)):
        return 0.9
    if size >= 5 and _dice(left, right) >= 0.8:
        return 0.85
    prefix = 0
    while prefix < size and left[prefix] == right[prefix]:
        prefix += 1
    if prefix >= 4 and prefix / size >= 0.65:
        return 0.8
    return 0.0


def team_similarity(left: str, right: str) -> float:
    a, b = _tokens(left), _tokens(right)
    if not a or not b:
        return 0.0
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    used: set[int] = set()
    total = 0.0
    for token in short:
        best, best_index = 0.0, -1
        for index, candidate in enumerate(long):
            if index in used:
                continue
            score = _token_score(token, candidate)
            if score > best:
                best, best_index = score, index
        if best_index >= 0:
            used.add(best_index)
        total += best
    penalty = max(0.7, 1 - 0.1 * (len(long) - len(short)))
    result = (total / len(short)) * penalty
    if len(short) == 1 and len(long) > 1 and len(short[0]) >= 3 and "".join(long).startswith(short[0]):
        result = max(result, 0.85 * max(0.7, 1 - 0.1 * (len(long) - 1)))
    return result


def _event_teams(event: dict[str, Any]) -> tuple[str, str] | None:
    teams = event.get("teams") if isinstance(event.get("teams"), list) else []
    home = next(
        (str(t.get("name") or "") for t in teams if str(t.get("ordering") or "").casefold() == "home"),
        "",
    )
    away = next(
        (str(t.get("name") or "") for t in teams if str(t.get("ordering") or "").casefold() == "away"),
        "",
    )
    if not home or not away:
        parsed = re.match(r"^(.+?)\s+vs\.?\s+(.+)$", str(event.get("title") or ""), re.I)
        if parsed:
            home = home or parsed.group(1).strip()
            away = away or parsed.group(2).strip()
    return (home, away) if home and away else None


def _timestamp(event: dict[str, Any]) -> float | None:
    # Soccer matching must use the scheduled kickoff, never the event/market
    # expiry date. Gamma exposes the sporting start as startTime.
    raw = event.get("startTime") or event.get("gameStartTime") or event.get("game_start_time")
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp() * 1000
    except (TypeError, ValueError):
        return None


def _records(raw_events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result, seen = [], set()
    for event in raw_events:
        slug, title = str(event.get("slug") or ""), str(event.get("title") or "")
        if not slug or slug in seen or " - " in title:
            continue
        teams, timestamp = _event_teams(event), _timestamp(event)
        if not teams or timestamp is None:
            continue
        seen.add(slug)
        market_versions = sorted({
            str(market.get("version") or "").casefold()
            for market in (event.get("markets") or [])
            if isinstance(market, dict) and market.get("version")
        })
        result.append({
            "slug": slug, "title": title, "home": teams[0],
            "away": teams[1], "timestamp_ms": timestamp,
            "id": str(event.get("id") or ""),
            "version": str(event.get("version") or "").casefold() or None,
            "market_versions": market_versions,
        })
    return result


def _match_events(events: list[dict[str, Any]], fixtures: list[dict[str, Any]]) -> tuple[dict[str, dict[str, Any]], set[str]]:
    candidates, ambiguous = [], set()
    for event in events:
        ranked = []
        for fixture in fixtures:
            fid = str(fixture.get("source_match_id") or "")
            home = ((fixture.get("home_team") or fixture.get("home") or {}).get("name") or "")
            away = ((fixture.get("away_team") or fixture.get("away") or {}).get("name") or "")
            kickoff = fixture.get("kickoff_utc")
            if not fid or not home or not away or not kickoff:
                continue
            try:
                dt = datetime.fromisoformat(str(kickoff).replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                distance = abs(dt.timestamp() * 1000 - event["timestamp_ms"])
            except (TypeError, ValueError):
                continue
            if distance > STRONG_MS:
                continue
            direct = (team_similarity(event["home"], home), team_similarity(event["away"], away))
            reverse = (team_similarity(event["home"], away), team_similarity(event["away"], home))
            scores = direct if sum(direct) >= sum(reverse) else reverse
            total, minimum = sum(scores), min(scores)
            kind = None
            if minimum >= 0.8:
                kind = "certain"
            elif distance <= 600_000 and minimum >= 0.6 and total >= 1.4 and max(scores) >= 0.85:
                # A kickoff coincidence plus only one recognizable team is
                # insufficient evidence to bind a market to a fixture.
                kind = "time"
            elif distance <= WEAK_MS and total >= 1.3 and minimum >= 0.4 and max(scores) >= 0.85:
                kind = "weak"
            if kind:
                ranked.append({
                    "event": event, "fixture_id": fid, "total": total, "kind": kind,
                    "score": total - 0.05 * (distance / 3_600_000),
                })
        ranked.sort(key=lambda item: item["score"], reverse=True)
        if not ranked:
            continue
        best = ranked[0]
        competing = [
            item for item in ranked[1:]
            if item["score"] >= best["score"] - 0.2
        ]
        if competing:
            ambiguous.add(best["fixture_id"])
            ambiguous.update(item["fixture_id"] for item in competing)
            continue
        candidates.append(best)

    # A single Aloha fixture must not silently choose between two Gamma events
    # that are equally plausible (for example, duplicate/alternate event rows).
    by_fixture: dict[str, list[dict[str, Any]]] = {}
    for candidate in candidates:
        by_fixture.setdefault(candidate["fixture_id"], []).append(candidate)
    unique_candidates = []
    for fixture_id, options in by_fixture.items():
        options.sort(key=lambda item: item["score"], reverse=True)
        if len(options) > 1 and options[1]["score"] >= options[0]["score"] - 0.2:
            ambiguous.add(fixture_id)
            continue
        unique_candidates.append(options[0])

    unique_candidates.sort(key=lambda item: item["score"], reverse=True)
    matched, used_events = {}, set()
    for candidate in unique_candidates:
        fid, slug = candidate["fixture_id"], candidate["event"]["slug"]
        if fid in ambiguous or slug in used_events:
            ambiguous.add(fid)
            matched.pop(fid, None)
            continue
        used_events.add(slug)
        matched[fid] = candidate["event"]
    return matched, ambiguous

def _full_match_line(market: dict[str, Any]) -> str | None:
    label = str(market.get("question") or market.get("groupItemTitle") or "")
    found = re.search(r"(.*?)O\s*/\s*U\s+(\d+(?:[.,]\d+)?)\s*$", label, re.I)
    if not found:
        return None
    prefix = found.group(1).strip()
    if re.search(r"1st|2nd|first|second|half|\b[12]h\b", prefix, re.I):
        return None
    # Polymarket's secondary soccer event labels the match total simply
    # "O/U 0.5". Some older events include "Home vs. Away: O/U 0.5".
    # Team totals add a team name after the colon and are always rejected.
    if prefix and not re.fullmatch(r".+?\s+vs\.?\s+.+?\s*:\s*", prefix, re.I):
        return None
    try:
        return f"{float(found.group(2).replace(',', '.')):.1f}"
    except ValueError:
        return None


async def _soccer_events(service: Any) -> list[dict[str, Any]]:
    import asyncio

    now = asyncio.get_running_loop().time()
    cached = getattr(service, "_aloha_soccer_events_cache", None)
    cached_at = getattr(service, "_aloha_soccer_events_cache_at", 0.0)
    if cached is not None and now - cached_at < CACHE_SECONDS:
        return cached
    lock = getattr(service, "_aloha_soccer_events_lock", None)
    if lock is None:
        lock = asyncio.Lock()
        service._aloha_soccer_events_lock = lock
    async with lock:
        now = asyncio.get_running_loop().time()
        cached = getattr(service, "_aloha_soccer_events_cache", None)
        cached_at = getattr(service, "_aloha_soccer_events_cache_at", 0.0)
        if cached is not None and now - cached_at < CACHE_SECONDS:
            return cached
        current = datetime.now(timezone.utc)
        start = (current.timestamp() - 4 * 3600)
        finish = (current.timestamp() + 11 * 86400)
        window = {
            "closed": "false",
            "start_time_min": datetime.fromtimestamp(start, timezone.utc).isoformat().replace("+00:00", "Z"),
            "start_time_max": datetime.fromtimestamp(finish, timezone.utc).isoformat().replace("+00:00", "Z"),
        }
        sports = await service._get_json(f"{GAMMA_BASE}/sports")
        series_ids = sorted({
            str(item.get("series"))
            for item in (sports if isinstance(sports, list) else [])
            if SOCCER_TAG_ID in str(item.get("tags") or "").split(",") and item.get("series")
        })
        raw_events, seen = [], set()

        async def collect(params: dict[str, Any], size: int, maximum: int) -> None:
            cursor = None
            total = 0
            while total < maximum:
                limit = min(100, size, maximum - total)
                query = {**params, "limit": limit}
                if cursor:
                    query["after_cursor"] = cursor
                page = await service._get_json(f"{GAMMA_BASE}/events/keyset", query)
                if not isinstance(page, dict) or not isinstance(page.get("events"), list):
                    raise ValueError("Gamma /events/keyset returned an invalid response.")
                events_page = page["events"]
                if not events_page:
                    break
                for event in events_page:
                    slug = str(event.get("slug") or "") if isinstance(event, dict) else ""
                    if slug and slug not in seen:
                        seen.add(slug)
                        raw_events.append(event)
                total += len(events_page)
                next_cursor = page.get("next_cursor")
                if not next_cursor or next_cursor == cursor:
                    break
                cursor = next_cursor

        tag_query_succeeded = False
        series_query_succeeded = False
        query_errors = []
        # The Soccer tag is the broad index for match events. Query it first;
        # scanning every league series on every cache refresh is wasteful and
        # scales poorly as Polymarket adds competitions.
        try:
            await collect({"tag_id": SOCCER_TAG_ID, "version": ("v1", "v2"), **window}, 100, 3000)
            tag_query_succeeded = True
        except Exception as exc:
            query_errors.append(exc)

        # Use league series only as a fallback when the tag query is empty or
        # unavailable. A successful non-empty tag result is sufficient for
        # the selected-fixture matcher.
        if not raw_events:
            for series_id in series_ids:
                try:
                    await collect({"series_id": series_id, "version": ("v1", "v2"), **window}, 200, 4000)
                    series_query_succeeded = True
                except Exception as exc:
                    query_errors.append(exc)
                    continue

        if not tag_query_succeeded and not series_query_succeeded:
            detail = "; ".join(f"{type(error).__name__}: {error}" for error in query_errors[-3:])
            raise RuntimeError("All Gamma soccer event queries failed. " + detail)
        if tag_query_succeeded and not raw_events and series_ids and not series_query_succeeded and query_errors:
            detail = "; ".join(f"{type(error).__name__}: {error}" for error in query_errors[-3:])
            raise RuntimeError("Gamma Soccer tag was empty and every series fallback failed. " + detail)
        result = _records(raw_events)
        service._aloha_soccer_events_cache = result
        service._aloha_soccer_events_cache_at = asyncio.get_running_loop().time()
        return result


def _market_outcome_identifiers(
    market: dict[str, Any],
) -> tuple[list[str], list[str | None], list[str | None]]:
    import json
    from .polymarket import _json_array

    raw = market.get("outcomes")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            raw = []
    entries: list[tuple[str | None, Any]] = []
    if isinstance(raw, dict):
        if "yes" in raw or "no" in raw:
            for key in ("yes", "no"):
                if key in raw:
                    entries.append((key, raw[key]))
        else:
            entries = [(str(key), value) for key, value in raw.items()]
    elif isinstance(raw, list):
        entries = [(None, value) for value in raw]

    labels: list[str] = []
    token_ids: list[str | None] = []
    position_ids: list[str | None] = []
    for key, entry in entries:
        if isinstance(entry, dict):
            label = entry.get("label") or entry.get("outcome") or key or ""
            token_id = entry.get("tokenId") or entry.get("token_id")
            position_id = entry.get("positionId") or entry.get("position_id")
        else:
            label = entry if entry is not None else key or ""
            token_id = None
            position_id = None
        labels.append(str(label))
        token_ids.append(str(token_id) if token_id else None)
        position_ids.append(str(position_id) if position_id else None)

    legacy_tokens = _json_array(market.get("clobTokenIds"))
    legacy_positions = _json_array(market.get("positionIds"))
    for index in range(len(labels)):
        if index < len(legacy_tokens) and not token_ids[index] and legacy_tokens[index]:
            token_ids[index] = str(legacy_tokens[index])
        if index < len(legacy_positions) and not position_ids[index] and legacy_positions[index]:
            position_ids[index] = str(legacy_positions[index])
    return labels, token_ids, position_ids


async def _secondary_market(service: Any, event: dict[str, Any]) -> dict[str, Any]:
    from .polymarket import ALLOWED_MARKET_SCOPE

    slug = event["slug"]
    secondary_response = await service._get_json(
        f"{GAMMA_BASE}/events/keyset",
        {"slug": f"{slug}-more-markets", "closed": "false", "version": ("v1", "v2"), "limit": 1},
    )
    secondary = secondary_response.get("events") if isinstance(secondary_response, dict) else None
    if not isinstance(secondary, list) or not secondary:
        return {
            "status": "not_found",
            "reason": "Aloha-compatible -more-markets event was not found.",
            "event_id": event["id"], "event_title": event["title"], "event_slug": slug,
        }
    secondary_event = secondary[0]
    candidates = {}
    unsupported_protocols = 0
    for market in secondary_event.get("markets") or []:
        if _full_match_line(market) != "0.5":
            continue
        if (
            market.get("closed") is True
            or market.get("active") is False
            or market.get("acceptingOrders") is False
            or market.get("enableOrderBook") is False
        ):
            continue
        outcomes, token_ids, position_ids = _market_outcome_identifiers(market)
        over_indexes = [
            i for i, outcome in enumerate(outcomes)
            if re.search(r"\bover\b", str(outcome or ""), re.I)
        ]
        if not over_indexes and [str(item).strip().casefold() for item in outcomes] == ["yes", "no"]:
            # For the strictly validated O/U 0.5 question, YES is the Over side.
            over_indexes = [0]
        if len(over_indexes) != 1:
            continue
        index = over_indexes[0]
        market_version = str(market.get("version") or "").casefold()
        secondary_version = str(secondary_event.get("version") or "").casefold()
        primary_version = str(event.get("version") or "").casefold()
        if market_version and secondary_version and market_version != secondary_version:
            unsupported_protocols += 1
            continue
        # The child market's explicit version is the most specific signal.
        # Fall back to the secondary event, then the matched primary event.
        version = market_version or secondary_version or primary_version
        has_positions = any(position_ids)
        has_tokens = any(token_ids)
        if version == "v2":
            protocol, assets = "v2", position_ids
        elif version == "v1":
            protocol, assets = "v1", token_ids
        elif not version and has_positions and not has_tokens:
            protocol, assets = "v2", position_ids
        elif not version and has_tokens and not has_positions:
            protocol, assets = "v1", token_ids
        else:
            # Unknown or conflicting protocol metadata must never silently
            # route a V2 position through a CTF token identifier (or vice versa).
            unsupported_protocols += 1
            continue
        if index >= len(assets) or not assets[index]:
            unsupported_protocols += 1
            continue
        condition_id = str(market.get("conditionId") or market.get("condition_id") or "")
        if not condition_id:
            unsupported_protocols += 1
            continue
        identity = str(market.get("id") or condition_id or market.get("slug") or "")
        if identity:
            candidates[identity] = (market, protocol, str(assets[index]))
    if len(candidates) != 1:
        if not candidates and unsupported_protocols:
            return {
                "status": "unsupported_protocol",
                "reason": "The Over 0.5 market has missing, conflicting, or unsupported V1/V2 outcome identifiers.",
                "event_id": event["id"], "event_title": event["title"],
                "event_slug": slug, "unsupported_protocol_candidates": unsupported_protocols,
            }
        return {
            "status": "not_found" if not candidates else "ambiguous",
            "reason": (
                "No active full-match Over 0.5 O/U market was found in the secondary event."
                if not candidates else
                "More than one full-match Over 0.5 market was found; manual verification is required."
            ),
            "event_id": event["id"], "event_title": event["title"],
            "event_slug": slug, "candidate_count": len(candidates),
        }
    market, protocol, yes_asset_id = next(iter(candidates.values()))
    return {
        "status": "matched", "reason": None, "protocol_version": protocol,
        "event_id": event["id"], "event_title": event["title"], "event_slug": slug,
        "market_id": str(market.get("id") or ""),
        "condition_id": market.get("conditionId") or market.get("condition_id"),
        "question": market.get("question") or market.get("groupItemTitle") or "",
        "market_slug": market.get("slug"), "market_scope": ALLOWED_MARKET_SCOPE,
        "yes_asset_id": yes_asset_id, "market_active": market.get("active"),
        "market_closed": market.get("closed"),
        "accepting_orders": market.get("acceptingOrders"),
        "liquidity": market.get("liquidityNum", market.get("liquidity")),
    }


def _fixture_fingerprint(fixtures: list[dict[str, Any]]) -> tuple[tuple[str, str, str, str], ...]:
    rows = []
    for fixture in fixtures:
        fid = str(fixture.get("source_match_id") or "")
        home = fixture.get("home_team") or fixture.get("home") or {}
        away = fixture.get("away_team") or fixture.get("away") or {}
        rows.append((
            fid,
            str(home.get("name") or ""),
            str(away.get("name") or ""),
            str(fixture.get("kickoff_utc") or ""),
        ))
    return tuple(sorted(rows))


async def _cached_match_events(
    service: Any,
    events: list[dict[str, Any]],
    fixtures: list[dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], set[str]]:
    import asyncio

    fingerprint = _fixture_fingerprint(fixtures)
    events_cached_at = getattr(service, "_aloha_soccer_events_cache_at", None)
    lock = getattr(service, "_aloha_soccer_match_lock", None)
    if lock is None:
        lock = asyncio.Lock()
        service._aloha_soccer_match_lock = lock
    async with lock:
        cached = getattr(service, "_aloha_soccer_match_cache", None)
        if (
            cached is not None
            and cached.get("fingerprint") == fingerprint
            and cached.get("events_cached_at") == events_cached_at
        ):
            return cached["matched"], cached["ambiguous"]
        matched, ambiguous = _match_events(events, fixtures)
        service._aloha_soccer_match_cache = {
            "fingerprint": fingerprint,
            "events_cached_at": events_cached_at,
            "matched": matched,
            "ambiguous": ambiguous,
        }
        return matched, ambiguous


async def discover_soccer_market(service: Any, match: dict[str, Any]) -> dict[str, Any]:
    fixture_id = str(match.get("source_match_id") or "")
    if not fixture_id:
        return {"status": "unmatched", "reason": "Missing Aloha source_match_id."}
    fixtures = service.database.selected_matches() if service.database is not None else [match]
    events = await _soccer_events(service)
    # Match the entire selected queue once per event-cache/fixture snapshot.
    # Without this cache, N parallel fixture refreshes each repeat the same
    # O(events × fixtures) matching pass, which becomes O(N² × events).
    matched, ambiguous = await _cached_match_events(service, events, fixtures)
    event = matched.get(fixture_id)
    if not event:
        if fixture_id in ambiguous:
            return {"status": "ambiguous", "reason": "AlohaScan Soccer matcher found competing fixture associations."}
        return {
            "status": "not_found",
            "reason": "No Soccer-tagged Gamma event matched both Aloha teams and kickoff using the AlohaScan matcher.",
        }
    return await _secondary_market(service, event)

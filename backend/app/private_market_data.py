"""Read-only Polymarket market data through the single private authenticated client.

Aloha-Bot talks to Polymarket only through the private Deposit Wallet client
(``AsyncSecureClient`` via ``PolymarketDepositWalletSDK``). This module never
calls a public Polymarket endpoint and never touches an order method.

Pipeline for each AlohaScan match:

1. ``list_events`` is read once per refresh (not once per match) and reused.
2. The Polymarket event is found by both team names + start time. Zero or
   several candidates fail closed.
3. Inside the event, exactly one match-total Over 0.5 Goals market is accepted:
   no team totals, no half totals, no Under/NO token.
4. ``get_market`` supplies fee_schedule, closed, resolution_status and
   minimum_tick_size; ``get_order_book`` supplies asks and the live tick_size.
5. The result is the ``market`` dict that ``evaluate_entry_candidate`` and
   ``plan_limit_entry`` already consume. Anything unverifiable becomes
   ``status != "matched"`` with a reason; nothing is estimated.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from typing import Any, Awaitable, Callable

from .team_aliases import AliasStore, alias_key

ALLOWED_MARKET_SCOPE = "over_0_5_goals_yes"
EVENT_START_TOLERANCE = timedelta(hours=3)
DEFAULT_CONCURRENCY = 8
NO_PRICE_DISPLAY = "—"

_TEAM_NOISE = {"fc", "cf", "sc", "ac", "afc", "fk", "sk", "club", "the", "de", "cd", "ca"}
_HALF_MARKERS = ("1st half", "first half", "2nd half", "second half", "1h", "2h", "half time")
# SDK 0.24.0: resolution_status is inactive|active|resolved; uma_resolution_status
# (requested|proposed|disputed|resolved) appears once settlement has started.
_BLOCKED_RESOLUTION = {"resolved"}


# --------------------------------------------------------------------------- helpers

def to_plain(value: Any) -> Any:
    """SDK models, dicts and simple objects all become plain dict/list/scalars."""
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        return {key: to_plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_plain(item) for item in value]
    if hasattr(value, "__dict__") and not isinstance(value, type):
        return {key: to_plain(item) for key, item in vars(value).items() if not key.startswith("_")}
    return value


def _decimal(value: Any) -> Decimal | None:
    if isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
        return number if number.is_finite() else None
    except (InvalidOperation, TypeError, ValueError):
        return None


def _timestamp(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        seconds = float(value) / 1000 if float(value) > 10_000_000_000 else float(value)
        parsed = datetime.fromtimestamp(seconds, tz=timezone.utc)
    elif isinstance(value, str) and value.strip():
        text = value.strip()
        if text.isdigit():
            return _timestamp(int(text))
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _first(data: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if data.get(key) not in (None, ""):
            return data[key]
    return None


def _deep(data: Any, *keys: str, depth: int = 4) -> Any:
    """Breadth-first lookup through nested dicts (never through lists).

    SDK 0.24.0 models are nested (Market.state.closed, Market.trading.fee_schedule,
    Event.schedule.start_time ...); flat dicts work too. False and 0 are real values.
    """
    level = [data]
    for _ in range(depth):
        following: list[Any] = []
        for node in level:
            if not isinstance(node, dict):
                continue
            for key in keys:
                if node.get(key) not in (None, ""):
                    return node[key]
            following.extend(value for value in node.values() if isinstance(value, dict))
        level = following
    return None


async def _collect(result: Any) -> list[Any]:
    """Accept an awaitable, an SDK paginator (iter_items), an async iterator or a list."""
    if inspect.isawaitable(result):
        result = await result
    if hasattr(result, "iter_items"):
        return [item async for item in result.iter_items()]
    if hasattr(result, "__aiter__"):
        return [item async for item in result]
    if result is None:
        return []
    if isinstance(result, (list, tuple)):
        return list(result)
    raise TypeError("unsupported SDK collection result")


def normalize_team(name: Any) -> frozenset[str]:
    return _normalize_team(str(name or ""))


# Every match is compared with every event, so the same names are normalized thousands of times.
@lru_cache(maxsize=50_000)
def _normalize_team(name: str) -> frozenset[str]:
    text = unicodedata.normalize("NFKD", name)
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).casefold()
    text = _APOSTROPHES.sub("", text).translate(_PLAIN_LETTERS)
    # "Wydad Athletic Club" == "Wydad AC"; a leading "Athletic Club" is a name and stays.
    text = re.sub(r"(?<=\w )athletic club\b", "ac", text)
    tokens = [token for token in re.split(r"[^a-z0-9]+", text) if token]
    tokens = [_TEAM_ALIASES.get(token, token) for token in tokens]
    meaningful = [token for token in tokens if token not in _TEAM_NOISE]
    return frozenset(meaningful or tokens)


# Azerbaijani and Turkish letters that Polymarket writes the English way: Şahdağ is Shahdag there.
# Only a name that really has these letters gets other spellings, so Aston never becomes Ashton.
_ENGLISH_SOUNDS = {"ş": ("s", "sh"), "ç": ("c", "ch"), "ğ": ("g", "gh")}
_AZERBAIJANI_SOUNDS = {"ə": ("a", "e"), "x": ("x", "kh"), "c": ("c", "j")}
MAX_SPELLINGS = 16


@lru_cache(maxsize=10_000)
def _spellings(name: str) -> tuple[frozenset[str], ...]:
    text = unicodedata.normalize("NFC", name).casefold()
    sounds = dict(_ENGLISH_SOUNDS)
    if "ə" in text:
        sounds.update(_AZERBAIJANI_SOUNDS)
    texts = [text]
    for letter, options in sounds.items():
        if letter in text and len(texts) * len(options) <= MAX_SPELLINGS:
            texts = [item.replace(letter, option) for option in options for item in texts]
    return tuple(dict.fromkeys([_normalize_team(name), *map(_normalize_team, texts)]))


def spellings(name: Any) -> tuple[frozenset[str], ...]:
    """The name as written first, then its English spellings."""
    return _spellings(str(name or ""))


def name_matches(ours: str, theirs: str) -> bool:
    return any(_sets_match(item, normalize_team(theirs)) for item in spellings(ours))


def shares_word(ours: str, theirs: str) -> bool:
    return any(_shares_distinctive_word(item, normalize_team(theirs)) for item in spellings(ours))


def _text_tokens(text: str) -> frozenset[str]:
    return normalize_team(text)


# --------------------------------------------------------------------------- event matching

_SLUG_BASE = re.compile(r"^(.*?\d{4}-\d{2}-\d{2})")
_SIDE_SPLIT = re.compile(r"\s+(?:vs\.?|v)\s+", re.IGNORECASE)

def _token_equal(a, b):
    # Fuzzy only for letter-only tokens (plural, Brest/Brestois): digits stay exact (Home1 != Home10).
    if a == b:
        return True
    if not (a.isalpha() and b.isalpha()):
        return False
    short, longer = (a, b) if len(a) <= len(b) else (b, a)
    return len(short) >= 4 and longer.startswith(short) and len(longer) - len(short) <= 3

def _sets_match(a, b):
    """The shorter token set must be covered by the longer one (prefix match, min 4 letters)."""
    if not a or not b:
        return False
    a, b = _drop_unshared_year(a, b)
    a, b = _join_split_words(a, b), _join_split_words(b, a)
    small, large = (a, b) if len(a) <= len(b) else (b, a)
    return all(any(_token_equal(x, y) for y in large) for x in small)

def _join_split_words(tokens, other):
    """"Rasi Salai" == "Rasisalai": two words are joined only when the other name has that exact word."""
    for word in other - tokens:
        for first in tokens:
            second = word[len(first):] if word.startswith(first) else ""
            if second and second != first and second in tokens and first.isalpha() and second.isalpha():
                return (tokens - {first, second}) | {word}
    return tokens

def _sides(text):
    head = re.split(r"\s*:\s*|\s+[-\u2013]\s+", str(text or ""), maxsplit=1)[0]
    parts = _SIDE_SPLIT.split(head)
    if len(parts) != 2:
        return None
    left, right = normalize_team(parts[0]), normalize_team(parts[1])
    return (left, right) if left and right else None

def _event_sides(event):
    sides = _sides(_first(event, "title", "name"))
    if sides:
        return sides
    home = normalize_team(_deep(event, "home_team_name"))
    away = normalize_team(_deep(event, "away_team_name"))
    return (home, away) if home and away else None

def _teams_match_sides(home, away, sides):
    return ((_sets_match(home, sides[0]) and _sets_match(away, sides[1]))
            or (_sets_match(home, sides[1]) and _sets_match(away, sides[0])))

def _event_start(event):
    for keys in (("start_time", "startTime", "game_start_time", "gameStartTime"), ("start_date", "startDate")):
        value = _timestamp(_deep(event, *keys))
        if value is not None:
            return value
    return None

def _event_text(event):
    parts = [str(_first(event, "title", "name", "slug") or "")]
    for key in ("home_team_name", "away_team_name"):
        parts.append(str(_deep(event, key) or ""))
    teams = _deep(event, "teams")
    if isinstance(teams, list):
        for team in teams:
            parts.append(str(team.get("name") if isinstance(team, dict) else team))
    return " ".join(parts)

def _slug_base(event):
    slug = str(_first(event, "slug") or "")
    if not slug:
        return "id:" + str(_first(event, "id") or id(event))
    found = _SLUG_BASE.match(slug)
    return found.group(1) if found else slug

def _merge_group(group):
    group = sorted(group, key=lambda e: 0 if str(_first(e, "slug") or "").endswith("-more-markets") else 1)
    merged, seen = dict(group[0]), set()
    markets = []
    for event in group:
        for market in (_deep(event, "markets") or []):
            key = str(market.get("id") or market.get("slug") or id(market)) if isinstance(market, dict) else None
            if key is None or key in seen:
                continue
            seen.add(key)
            markets.append(market)
    merged["markets"] = markets
    return merged

# Anchor rule: one team matches exactly, the other shares a distinctive word.
ANCHOR_START_TOLERANCE = timedelta(minutes=15)
_GENERIC_WORDS = frozenset(
    "united city town real atletico athletic sporting sport sports union deportivo racing rovers wanderers "
    "county dynamo dinamo olympic olimpia olimpico national nacional royal inter saint porto club team "
    "football futbol".split())
_SQUAD_MARKER = re.compile(r"^(u1[5-9]|u2[0-3]|ii|iii|b|w|women|ladies|femenino|feminino|reserves?|youth)$")


def _squad(tokens):
    return frozenset(t for t in tokens if _SQUAD_MARKER.match(t))


def _shares_distinctive_word(a, b):
    return any(len(t) >= 4 and t.isalpha() and t not in _GENERIC_WORDS for t in a & b)


def _known_name(name, side, aliases):
    return _sets_match(name, side) or side in aliases.get(alias_key(name), ())


def _strict_order(homes, aways, sides, aliases):
    """``homes`` and ``aways`` are the spellings of each team; any of them may match its side."""
    for first, second in (sides, sides[::-1]):
        if (any(_known_name(home, first, aliases) for home in homes)
                and any(_known_name(away, second, aliases) for away in aways)):
            return first, second
    return None


def _core(tokens):
    """Without club initials: "SS Arezzo" == "Arezzo", "L.R. Vicenza" == "Vicenza". Squad markers (B, W, II) stay."""
    return frozenset(t for t in tokens if len(t) > 2 or not t.isalpha() or _SQUAD_MARKER.match(t)) or tokens


def _anchor_order(homes, aways, sides):
    for first, second in (sides, sides[::-1]):
        if _squad(homes[0]) != _squad(first) or _squad(aways[0]) != _squad(second):
            continue
        same_home = _core(first) in {_core(home) for home in homes}
        same_away = _core(second) in {_core(away) for away in aways}
        if ((same_home and any(_shares_distinctive_word(away, second) for away in aways))
                or (same_away and any(_shares_distinctive_word(home, first) for home in homes))):
            return first, second
    return None


def _linked_order(homes, aways, sides, aliases):
    """AlohaScan already found this event: one recognizable team is enough, but the squads must be the same."""
    for first, second in (sides, sides[::-1]):
        if _squad(homes[0]) != _squad(first) or _squad(aways[0]) != _squad(second):
            continue
        if any(_known_name(ours, theirs, aliases) or _shares_distinctive_word(ours, theirs)
               for names, theirs in ((homes, first), (aways, second)) for ours in names):
            return first, second
    return None


def find_event_for_match(match, events, aliases=None):
    """The event AlohaScan linked (``polymarket_slug``), else a full name match (or learned name), else the anchor rule.

    A link never beats the names: if they point to another event the match stays without a price.

    The returned event carries ``matched_sides``: the event's own (home, away) name tokens.
    """
    aliases = aliases or {}
    home = normalize_team((match.get("home_team") or {}).get("name"))
    away = normalize_team((match.get("away_team") or {}).get("name"))
    homes = spellings((match.get("home_team") or {}).get("name"))
    aways = spellings((match.get("away_team") or {}).get("name"))
    kickoff = _timestamp(match.get("kickoff_utc"))
    if not home or not away or kickoff is None:
        return None, "match_identity_incomplete"
    slug = str(match.get("polymarket_slug") or "")
    wanted = _slug_base({"slug": slug}) if slug else None
    linked, linked_order = [], None
    groups, anchored, order = {}, {}, {}
    for event in events:
        start = _event_start(event)
        if start is None or abs(start - kickoff) > EVENT_START_TOLERANCE:
            continue
        sides = _event_sides(event)
        if sides is None:
            tokens = _text_tokens(_event_text(event))
            if (any(_sets_match(item, tokens) for item in homes)
                    and any(_sets_match(item, tokens) for item in aways)):
                groups.setdefault(_slug_base(event), []).append(event)
            continue
        if wanted and _slug_base(event) == wanted:
            linked_by = _linked_order(homes, aways, sides, aliases)
            if linked_by:
                linked.append(event)
                linked_order = linked_order or linked_by
        found = _strict_order(homes, aways, sides, aliases)
        if found:
            groups.setdefault(_slug_base(event), []).append(event)
            order[_slug_base(event)] = found
        elif abs(start - kickoff) <= ANCHOR_START_TOLERANCE:
            found = _anchor_order(homes, aways, sides)
            if found:
                anchored.setdefault(_slug_base(event), []).append(event)
                order[_slug_base(event)] = found
    if linked:
        if groups and wanted not in groups:
            return None, "event_ambiguous"
        event = dict(linked[0] if len(linked) == 1 else _merge_group(linked))
        event["matched_sides"] = linked_order
        return event, "event_matched"
    used_anchor = not groups
    groups = groups or anchored
    if not groups:
        return None, "event_not_found"
    if len(groups) > 1:
        return None, "event_ambiguous"
    base, group = next(iter(groups.items()))
    event = dict(group[0] if len(group) == 1 else _merge_group(group))
    if base in order:
        event["matched_sides"] = order[base]
        if used_anchor:
            event["learned_names"] = [(name, side) for name, side in zip((home, away), order[base])
                                      if not _sets_match(name, side)]
    return event, "event_matched"


def same_time_candidates(match, events, limit=5):
    """Event titles at the same kickoff, most similar first; shown to the user, never traded."""
    kickoff = _timestamp(match.get("kickoff_utc"))
    if kickoff is None:
        return []
    ours = frozenset().union(*spellings((match.get("home_team") or {}).get("name")),
                             *spellings((match.get("away_team") or {}).get("name")))
    scored = {}
    for event in events:
        start = _event_start(event)
        title = str(_first(event, "title", "name") or "")
        if start is None or not title or abs(start - kickoff) > ANCHOR_START_TOLERANCE:
            continue
        title = re.split(r"\s*:\s*|\s+[-\u2013]\s+", title, maxsplit=1)[0]
        scored[title] = len(ours & normalize_team(title))
    return sorted(scored, key=lambda t: (-scored[t], t))[:limit]


# --------------------------------------------------------------------------- market selection

def _market_text(market: dict[str, Any]) -> str:
    return " ".join(
        str(market.get(key) or "")
        for key in ("question", "title", "group_item_title", "groupItemTitle", "slug")
    ).casefold()


def _is_match_total_over_0_5(market: dict[str, Any], team_tokens: list[frozenset[str]]) -> bool:
    text = _market_text(market)
    line = _decimal(_deep(market, "line", "total_line", "totalLine"))
    kind = str(_deep(market, "sports_market_type", "sportsMarketType", "market_type") or "").casefold()
    if "team" in kind or "half" in kind or kind.startswith(("1h", "2h")):
        return False
    is_total = kind in {"totals", "total", "over_under", "total_goals"} or bool(
        re.search(r"\b(o/u|over/under|over|total)\b", text)
    )
    if not is_total:
        return False
    has_line = (line == Decimal("0.5")) if line is not None else bool(re.search(r"(?<![\d.])0\.5(?!\d)", text))
    if not has_line:
        return False
    if any(marker in text for marker in _HALF_MARKERS):
        return False
    # A match total names both teams (one per side of "A vs. B"); a team total names one.
    sides = _sides(_first(market, "question", "title"))
    if sides is not None:
        return _teams_match_sides(team_tokens[0], team_tokens[1], sides)
    text_tokens = _text_tokens(text)
    named = sum(1 for tokens in team_tokens if tokens and _sets_match(tokens, text_tokens))
    return named != 1


def _over_token(market: dict[str, Any]) -> tuple[list[str], str]:
    """Candidate asset ids of the Over/Yes outcome only; Under/No is never selected.

    SDK 0.24.0 exposes two ids per outcome: ``token_id`` (CTF token) and
    ``position_id`` (V2 position). Which one the order book accepts is confirmed at
    request time against the book's own asset_id, so both are returned, V2-first
    for V2 markets.
    """
    outcomes = _deep(market, "outcomes")
    if isinstance(outcomes, dict) and isinstance(outcomes.get("yes"), dict):
        yes = outcomes["yes"]  # SDK 0.24.0: Market.outcomes.yes / .no (MarketOutcome)
        if str(yes.get("label") or "").strip().casefold() not in {"over", "yes"}:
            return [], "over_outcome_not_unique"
        ids = [str(yes.get("token_id") or "").strip(), str(yes.get("position_id") or "").strip()]
        if str(_deep(market, "version") or "").casefold() == "v2":
            ids.reverse()
        candidates = [item for index, item in enumerate(ids) if item and item not in ids[:index]]
        return (candidates, "ok") if candidates else ([], "outcome_token_empty")
    token_ids = _first(market, "clob_token_ids", "clobTokenIds", "token_ids", "tokenIds")
    if isinstance(outcomes, str):
        outcomes = _parse_json_list(outcomes)
    if isinstance(token_ids, str):
        token_ids = _parse_json_list(token_ids)
    if not isinstance(outcomes, list) or not isinstance(token_ids, list) or len(outcomes) != len(token_ids):
        return [], "outcome_tokens_unavailable"
    labels = [str(label).strip().casefold() for label in outcomes]
    hits = [index for index, label in enumerate(labels) if label in {"over", "yes"}]
    if len(hits) != 1:
        return [], "over_outcome_not_unique"
    token = str(token_ids[hits[0]] or "").strip()
    return ([token], "ok") if token else ([], "outcome_token_empty")


def _parse_json_list(text: str) -> Any:
    import json
    try:
        return json.loads(text)
    except ValueError:
        return None


def select_over_0_5_market(
    event: dict[str, Any], match: dict[str, Any],
) -> tuple[dict[str, Any] | None, list[str], str]:
    markets = _deep(event, "markets")
    if not isinstance(markets, list):
        return None, [], "event_markets_unavailable"
    # Polymarket's own names when known, so team totals are still excluded after an alias match.
    team_tokens = list(event.get("matched_sides") or ()) or [
        normalize_team((match.get("home_team") or {}).get("name")),
        normalize_team((match.get("away_team") or {}).get("name")),
    ]
    candidates = [m for m in markets if isinstance(m, dict) and _is_match_total_over_0_5(m, team_tokens)]
    if not candidates:
        return None, [], "over_0_5_market_not_found"
    if len(candidates) > 1:
        return None, [], "over_0_5_market_ambiguous"
    asset_candidates, reason = _over_token(candidates[0])
    if not asset_candidates:
        return None, [], reason
    return candidates[0], asset_candidates, "ok"


# --------------------------------------------------------------------------- order book / fees

def parse_order_book(book: Any, now: datetime) -> dict[str, Any]:
    """Normalize an SDK order book; every doubt makes depth_valid False."""
    data = to_plain(book) if book is not None else {}
    data = data if isinstance(data, dict) else {}
    tick = _decimal(data.get("tick_size"))
    asks_raw = data.get("asks")
    result: dict[str, Any] = {
        "depth_valid": False, "tick_size": str(tick) if tick is not None else None,
        "best_ask": None, "asks": [], "book_timestamp_utc": None,
        "invalid_reason": None, "book_age_seconds": None, "min_order_size": None,
    }
    minimum = _decimal(data.get("min_order_size"))
    if minimum is not None and minimum > 0:
        result["min_order_size"] = str(minimum)
    if tick is None or not Decimal("0") < tick < Decimal("1"):
        result["tick_size"] = None
        result["invalid_reason"] = "tick_size"
        return result
    if not isinstance(asks_raw, list) or not asks_raw:
        result["invalid_reason"] = "no_asks"
        return result
    levels: list[dict[str, str]] = []
    for level in asks_raw:
        level = to_plain(level)
        price = _decimal(level.get("price")) if isinstance(level, dict) else None
        size = _decimal(level.get("size")) if isinstance(level, dict) else None
        if price is None or size is None or not Decimal("0") < price <= Decimal("1") or size <= 0:
            result["invalid_reason"] = "bad_level"
            return result
        levels.append({"price": str(price), "size": str(size)})
    levels.sort(key=lambda item: Decimal(item["price"]))
    stamp = _timestamp(data.get("timestamp"))
    if stamp is not None:
        result["book_timestamp_utc"] = _iso(stamp)
        age = (now - stamp).total_seconds()
        result["book_age_seconds"] = int(age)
        # The book timestamp is the time of the LAST CHANGE, so quiet markets legitimately carry old
        # timestamps. Freshness is enforced on the fetch time (quote_confirmed_at_utc, 15 s in live_trading).
    result.update(depth_valid=True, best_ask=levels[0]["price"], asks=levels)
    return result


def parse_fee_schedule(market: dict[str, Any]) -> dict[str, Any]:
    schedule = to_plain(_deep(market, "fee_schedule", "feeSchedule"))
    if not isinstance(schedule, dict):
        return {"supported": False, "reason": "fee_schedule_missing"}
    rate = _decimal(schedule.get("rate"))
    exponent = _decimal(schedule.get("exponent"))
    if rate is None or exponent is None or rate < 0 or exponent < 0:
        return {"supported": False, "reason": "fee_schedule_invalid"}
    return {"supported": True, "rate": str(rate), "exponent": str(exponent),
            "taker_only": schedule.get("taker_only")}


def best_ask_display(market: dict[str, Any] | None) -> str:
    """Best Ask in cents for the match card; '—' whenever it is not verified."""
    if not isinstance(market, dict) or market.get("status") != "matched":
        return NO_PRICE_DISPLAY
    book = market.get("book") if isinstance(market.get("book"), dict) else {}
    if book.get("depth_valid") is not True:
        return NO_PRICE_DISPLAY
    ask = _decimal(book.get("best_ask"))
    if ask is None:
        return NO_PRICE_DISPLAY
    cents = (ask * 100).normalize()
    return f"{cents:f}¢"


# --------------------------------------------------------------------------- service

LOGGER = logging.getLogger("uvicorn.error")
EVENT_CACHE_SECONDS = 60
# An older list still serves while the new one is read; past this age it is waited for.
EVENT_CACHE_MAX_SECONDS = 300
EVENT_RETRY_SECONDS = 5


class EventCache:
    """Event discovery is many pages and takes seconds; prices are read separately and never cached."""

    def __init__(self, ttl_seconds: float = EVENT_CACHE_SECONDS, *, timer: Callable[[], float] = time.monotonic,
                 max_seconds: float = EVENT_CACHE_MAX_SECONDS):
        self._ttl, self._timer, self._max = ttl_seconds, timer, max_seconds
        self._refresh: asyncio.Task | None = None
        self._failed_at: float | None = None
        self._events: list[dict[str, Any]] | None = None
        self._loaded_at = 0.0
        self._lock: asyncio.Lock | None = None
        self._loop: Any = None

    async def get(self, load: Callable[[], Awaitable[list[dict[str, Any]]]]) -> list[dict[str, Any]]:
        loop = asyncio.get_running_loop()
        if self._loop is not loop:
            self._loop, self._lock, self._refresh = loop, asyncio.Lock(), None
        if self._events is not None and self._timer() - self._loaded_at < self._max:
            if self._timer() - self._loaded_at >= self._ttl:
                self._refresh_soon(load)
            return self._events
        async with self._lock:
            if self._events is None or self._timer() - self._loaded_at >= self._ttl:
                events = await load()
                self._events, self._loaded_at = events, self._timer()
            return self._events

    def _refresh_soon(self, load: Callable[[], Awaitable[list[dict[str, Any]]]]) -> None:
        """Read the new list next to the work, so that a purchase never waits for it."""
        if self._refresh is not None and not self._refresh.done():
            return
        if self._failed_at is not None and self._timer() - self._failed_at < EVENT_RETRY_SECONDS:
            return

        async def refresh() -> None:
            try:
                events = await load()
            except Exception as exc:
                self._failed_at = self._timer()
                LOGGER.warning("Polymarket events not refreshed: %s", type(exc).__name__)
                return
            self._events, self._loaded_at, self._failed_at = events, self._timer(), None

        self._refresh = asyncio.create_task(refresh(), name="polymarket-events")


_SHARED_EVENTS = EventCache()

def _unmatched(reason: str, **extra: Any) -> dict[str, Any]:
    return {"status": "unmatched", "reason": reason, "market_scope": ALLOWED_MARKET_SCOPE,
            "quote_valid": False, "quote_connection": None, "book": {"depth_valid": False},
            **extra}


class PrivateMarketData:
    """Read-only market data on top of one authenticated client.

    ``client`` must expose get_sports, list_events, get_market and get_order_book.
    No order, cancel, redeem or transfer method is ever referenced here.
    """

    def __init__(
        self,
        client: Any,
        *,
        event_filters: dict[str, Any] | None = None,
        clock: Callable[[], datetime] | None = None,
        concurrency: int = DEFAULT_CONCURRENCY,
        aliases: AliasStore | None = None,
        event_cache: EventCache | None = None,
    ) -> None:
        self._aliases = aliases
        self._event_cache = event_cache
        self._client = client
        self._event_filters = dict(event_filters or {})
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._semaphore = asyncio.Semaphore(max(1, concurrency))

    async def list_sports(self) -> list[dict[str, Any]]:
        return [to_plain(item) for item in await _collect(self._client.get_sports())]

    async def refresh_events(self) -> list[dict[str, Any]]:
        """One discovery pass; the result is reused for every match in the cycle."""
        if self._event_cache is not None:
            return await self._event_cache.get(self._load_events)
        return await self._load_events()

    async def _load_events(self) -> list[dict[str, Any]]:
        events = await _collect(self._client.list_events(**_with_event_window(self._event_filters, self._clock())))
        # Converting thousands of models would freeze the dashboard and the price stream.
        plain = await asyncio.to_thread(lambda: [to_plain(event) for event in events])
        return [item for item in plain if isinstance(item, dict)]

    async def resolve_market(self, match: dict[str, Any], events: list[dict[str, Any]]) -> dict[str, Any]:
        source_id = str(match.get("source_match_id") or "")
        aliases = self._aliases.load() if self._aliases else {}
        event, reason = find_event_for_match(match, events, aliases)
        if event is None:
            extra = {"candidates": same_time_candidates(match, events)} if reason == "event_not_found" else {}
            return _unmatched(reason, source_match_id=source_id, **extra)
        market, asset_candidates, reason = select_over_0_5_market(event, match)
        if market is None or not asset_candidates:
            return _unmatched(reason, source_match_id=source_id,
                              event_id=str(_first(event, "id", "slug") or ""))
        learned = []
        if self._aliases:
            for name, side in event.get("learned_names") or []:
                if self._aliases.remember(name, side):
                    learned.append(f"{alias_key(name)} = {alias_key(side)}")
        market_id = _first(market, "id")
        market_slug = _first(market, "slug")
        if market_id is not None:
            market_lookup = {"id": str(market_id)}
        elif market_slug is not None:
            market_lookup = {"slug": str(market_slug)}
        else:
            return _unmatched("market_identifier_missing", source_match_id=source_id)
        async with self._semaphore:
            try:
                # SDK 0.24.0: get_market and get_order_book accept keyword arguments only.
                detail = to_plain(await self._client.get_market(**market_lookup))
            except Exception as exc:  # read-only failure: report, never guess
                return _unmatched(f"market_data_unavailable:{type(exc).__name__}",
                                  source_match_id=source_id)
            book: Any = None
            token = ""
            mismatch = False
            failure: Exception | None = None
            for candidate in asset_candidates:
                try:
                    candidate_book = await self._client.get_order_book(asset_id=candidate)
                except Exception as exc:
                    failure = exc
                    continue
                plain = to_plain(candidate_book)
                returned = str(plain.get("asset_id") or "") if isinstance(plain, dict) else ""
                if returned and returned != candidate:
                    mismatch = True
                    continue
                book, token = candidate_book, candidate
                break
        if book is None:
            reason = ("order_book_asset_mismatch" if mismatch
                      else f"market_data_unavailable:{type(failure).__name__}")
            return _unmatched(reason, source_match_id=source_id)
        now = self._clock()
        source = detail if isinstance(detail, dict) and detail else market
        closed = _deep(source, "closed")
        resolution = str(_deep(source, "resolution_status", "resolutionStatus") or "").strip().casefold()
        uma = str(_deep(source, "uma_resolution_status", "umaResolutionStatus") or "").strip().casefold()
        info = {
            "source_match_id": source_id,
            "learned_names": learned,
            "market_scope": ALLOWED_MARKET_SCOPE,
            "event_id": str(_first(event, "id", "slug") or ""),
            "market_id": str(market_id or market_slug or ""),
            "condition_id": str(_deep(source, "condition_id", "conditionId") or ""),
            "yes_asset_id": token,
            "closed": closed,
            "active": _deep(source, "active"),
            "accepting_orders": _deep(source, "accepting_orders", "acceptingOrders"),
            "resolution_status": resolution or None,
            "uma_resolution_status": uma or None,
            "fees_enabled": _deep(source, "fees_enabled", "feesEnabled"),
            "minimum_tick_size": str(_decimal(_deep(source, "minimum_tick_size", "minimumTickSize")) or "") or None,
            "fee_info": parse_fee_schedule(source),
        }
        if closed is not False:
            return {**_unmatched("market_closed_or_status_unknown"), **info}
        if (info["active"] is False or info["accepting_orders"] is False
                or _deep(source, "enable_order_book", "enableOrderBook") is False):
            return {**_unmatched("market_not_accepting_orders"), **info}
        if resolution in _BLOCKED_RESOLUTION or uma:
            return {**_unmatched("market_resolved_or_resolving"), **info}
        parsed = parse_order_book(book, now)
        plain_book = to_plain(book)
        plain_book = plain_book if isinstance(plain_book, dict) else {}
        book_asset = str(plain_book.get("asset_id") or "")
        book_condition = str(plain_book.get("condition_id") or "")
        if book_asset and book_asset != token:
            return {**_unmatched("order_book_asset_mismatch"), **info}
        if book_condition and info["condition_id"] and book_condition.casefold() != info["condition_id"].casefold():
            return {**_unmatched("order_book_condition_mismatch"), **info}
        valid = parsed["depth_valid"] is True and parsed["tick_size"] is not None
        return {
            **info,
            "status": "matched",
            "reason": "matched" if valid else "order_book_not_valid",
            "quote_valid": valid,
            "quote_connection": "rest" if valid else None,
            "quote_confirmed_at_utc": _iso(now) if valid else None,
            "book": parsed,
        }

    async def resolve_markets(self, matches: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """Any number of matches (3, 200, more): one discovery, bounded parallel reads."""
        try:
            events = await self.refresh_events()
        except Exception as exc:  # no discovery means no verified price for any match
            reason = f"event_discovery_unavailable:{type(exc).__name__}"
            return {str(match.get("source_match_id") or ""):
                    _unmatched(reason, source_match_id=str(match.get("source_match_id") or ""))
                    for match in matches}
        results = await asyncio.gather(*(self.resolve_market(match, events) for match in matches))
        return {str(match.get("source_match_id") or ""): result
                for match, result in zip(matches, results)}


# Football only (Gamma tag 100350, confirmed on real calls); closed events are never traded.
DEFAULT_EVENT_FILTERS: dict[str, Any] = {"tag_ids": 100350, "closed": False}


def default_market_data(client: Any) -> "PrivateMarketData":
    # Factory used by the LIVE worker: same read-only client, football-only discovery.
    return PrivateMarketData(client, event_filters=dict(DEFAULT_EVENT_FILTERS), aliases=AliasStore(),
                             event_cache=_SHARED_EVENTS)


_TEAM_NOISE = frozenset(_TEAM_NOISE) | frozenset({"bsc", "rc", "la", "a"})
_TEAM_ALIASES = {"lyonnais": "lyon", "st": "saint"}
# Letters that NFKD does not decompose (Azerbaijani, Turkish, Nordic, Polish).
_PLAIN_LETTERS = str.maketrans({"\u0259": "a", "\u0131": "i", "\u00f8": "o", "\u0142": "l", "\u0111": "d"})
_APOSTROPHES = re.compile(r"[`\x27\u2019\u02bc]")
_FOUNDING_YEAR = re.compile(r"^(18[5-9][0-9]|19[0-9]{2})$")


def _drop_unshared_year(a, b):
    """A founding year (1850-1999) is optional when the other name has no number."""
    years_a = frozenset(t for t in a if _FOUNDING_YEAR.match(t))
    years_b = frozenset(t for t in b if _FOUNDING_YEAR.match(t))
    if years_a and not years_b and not any(t.isdigit() for t in b) and a - years_a:
        return a - years_a, b
    if years_b and not years_a and not any(t.isdigit() for t in a) and b - years_b:
        return a, b - years_b
    return a, b


from datetime import timedelta as _timedelta

EVENT_PAGE_SIZE = 100
EVENT_WINDOW_BEHIND = _timedelta(hours=3)
EVENT_WINDOW_AHEAD = _timedelta(hours=72)


def _with_event_window(filters, now):
    """Discovery filters plus the kickoff window; explicit filters win."""
    out = {"page_size": EVENT_PAGE_SIZE}
    out.update(filters)
    out.setdefault("start_time_min", (now - EVENT_WINDOW_BEHIND).isoformat())
    out.setdefault("start_time_max", (now + EVENT_WINDOW_AHEAD).isoformat())
    return out

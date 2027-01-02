"""The bots (A, B, C, later more): one Polymarket account, one engine, separate money.

The money of a bot is only bookkeeping: nothing moves on Polymarket when it is given or taken.

    free money of a bot = given - taken + everything its own fills, fees and redemptions booked
    unallocated         = cash in the wallet - the free money of all bots

With a fixed stake a bot holds its stake and nothing more: see ``release_profit``.

The shares of a bet belong to the bot that bought them, so
sum of the bots + unallocated = the whole account, at any moment.
"""
from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from typing import Any, Callable, Iterable

from .telegram_texts import owner_zone

ACTIVE = "('pending_entry','open','partially_filled','closing')"
PENDING = """(m.reconcile_status IN ('pending','reconciliation_required')
              OR o.status IN ('pending_submit','submitting','submitted','submission_unknown','partially_filled'))"""
CENT = Decimal("0.01")
# Rounded fees: a difference this small is not missing money.
TOLERANCE = Decimal("0.05")
# The wallet reading and the books do not change in the same second.
SETTLE_SECONDS = 10
# The size of a SELL is rounded down: this much less than the bet is still the whole bet.
DUST = Decimal("0.02")
# The list of positions comes from another server and may still show shares that are sold.
LATE_LIST_SECONDS = 600
# By then the reading of the wallet shows a withdrawal.
WITHDRAWAL_SHOWS = timedelta(minutes=10)
# A trade is confirmed or cancelled long before: later it no longer holds any money.
UNSETTLED_FOR = timedelta(hours=24)

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS bots (
    id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, place INTEGER NOT NULL UNIQUE,
    enabled INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0,1)),
    stake_mode TEXT NOT NULL DEFAULT 'unlimited' CHECK (stake_mode IN ('fixed','unlimited')),
    stake_amount_usdc INTEGER NOT NULL DEFAULT 10 CHECK (stake_amount_usdc BETWEEN 1 AND 5000),
    alert TEXT, updated_at_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bot_money (
    id INTEGER PRIMARY KEY AUTOINCREMENT, bot_id TEXT NOT NULL REFERENCES bots(id),
    amount TEXT NOT NULL, reason TEXT NOT NULL CHECK (reason IN ('given','taken')),
    created_at_utc TEXT NOT NULL
);
"""
# Both need positions.bot_id, so they come after that column.
SCHEMA_ON_POSITIONS = f"""
-- One bet or BUY order per bot, whatever the code does. Only a bet that came back because its sale was
-- cancelled by Polymarket may stand beside a newer one; the bot buys nothing until both are over.
CREATE UNIQUE INDEX IF NOT EXISTS idx_positions_one_per_bot
    ON positions(bot_id) WHERE bot_id IS NOT NULL AND status IN {ACTIVE} AND returned_at_utc IS NULL;
-- The register: every movement of every bot, with the bot, the amount and the reason.
CREATE VIEW IF NOT EXISTS bot_ledger AS
    SELECT bot_id, amount, reason, NULL AS position_id, created_at_utc FROM bot_money
    UNION ALL
    SELECT p.bot_id, l.amount, l.event_type, p.id, l.created_at_utc
      FROM capital_ledger l LEFT JOIN orders o ON o.id=l.order_id
      JOIN positions p ON p.id=COALESCE(o.position_id,
           CASE WHEN l.external_ref LIKE 'live-redeem:%' THEN substr(l.external_ref,13) END)
     WHERE p.bot_id IS NOT NULL;
"""


# The program of a bot. Hours are minutes of the day in the owner's zone, both or none; run_* belong to one
# run, from the moment the owner switches it on until it is off again.
PROGRAM_COLUMNS = {
    "from_minute": "INTEGER", "to_minute": "INTEGER", "stop_wins": "INTEGER",
    "run_started_utc": "TEXT", "run_from_utc": "TEXT", "run_until_utc": "TEXT", "stopped_why": "TEXT",
}
MOST_WINS = 100


class BotError(ValueError):
    """Refused, with a text for the owner."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _time(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def dollars(value: Decimal) -> str:
    return f"{value.quantize(CENT, rounding=ROUND_DOWN):.2f}".replace(".", ",") + " $"


def prepare(conn: Any) -> None:
    """Tables and the first three bots: all off and with nothing. Old positions stay without a bot."""
    conn.executescript(SCHEMA)
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(positions)").fetchall()}
    if "bot_id" not in columns:
        conn.execute("ALTER TABLE positions ADD COLUMN bot_id TEXT REFERENCES bots(id)")
    if "bought_at_utc" not in columns:  # when the first fill was recorded
        conn.execute("ALTER TABLE positions ADD COLUMN bought_at_utc TEXT")
    if "returned_at_utc" not in columns:  # when its sale was cancelled after the bet had ended
        conn.execute("ALTER TABLE positions ADD COLUMN returned_at_utc TEXT")
    index = conn.execute("SELECT sql FROM sqlite_master WHERE name='idx_positions_one_per_bot'").fetchone()
    if index is not None and "returned_at_utc" not in index["sql"]:
        conn.execute("DROP INDEX idx_positions_one_per_bot")
    conn.executescript(SCHEMA_ON_POSITIONS)
    have = {row["name"] for row in conn.execute("PRAGMA table_info(bots)").fetchall()}
    for name, kind in PROGRAM_COLUMNS.items():
        if name not in have:
            conn.execute(f"ALTER TABLE bots ADD COLUMN {name} {kind}")
    if conn.execute("SELECT 1 FROM bots LIMIT 1").fetchone() is None:
        now = _iso(_utc_now())
        conn.executemany("INSERT INTO bots(id,name,place,updated_at_utc) VALUES (?,?,?,?)",
                         [(letter, f"Bot {letter}", place, now) for place, letter in enumerate("ABC", 1)])


def order_cost(request: dict[str, Any]) -> Decimal:
    """The most this BUY can take, fee included."""
    if request.get("budget") is not None:
        return Decimal(str(request["budget"]))
    return Decimal(str(request.get("size") or 0)) * Decimal(str(request.get("price") or 0))


def reserved(conn: Any, order_ids: Iterable[str] | None = None) -> dict[str, Decimal]:
    """Per bot: money promised to its unfinished BUY and not booked yet."""
    wanted = None if order_ids is None else set(order_ids)
    result: dict[str, Decimal] = {}
    for row in conn.execute(
        f"""SELECT o.id,p.bot_id,m.request_json FROM orders o JOIN live_order_metadata m ON m.order_id=o.id
            JOIN positions p ON p.id=o.position_id
            WHERE o.side='BUY' AND p.bot_id IS NOT NULL AND {PENDING}""").fetchall():
        if wanted is not None and str(row["id"]) not in wanted:
            continue
        spent = sum((Decimal(fill["shares"]) * Decimal(fill["price"]) + Decimal(fill["fee"]) for fill in conn.execute(
            "SELECT shares,price,fee FROM order_fills WHERE order_id=?", (row["id"],)).fetchall()), Decimal("0"))
        left = max(Decimal("0"), order_cost(json.loads(row["request_json"] or "{}")) - spent)
        result[row["bot_id"]] = result.get(row["bot_id"], Decimal("0")) + left
    return result


def money(conn: Any) -> dict[str, dict[str, Decimal]]:
    """Per bot: given (net), earned (net, booked by its own bets), free (both) and reserved."""
    result = {str(row["id"]): {"given": Decimal("0"), "earned": Decimal("0")}
              for row in conn.execute("SELECT id FROM bots ORDER BY place").fetchall()}
    for row in conn.execute("SELECT bot_id,amount,reason FROM bot_ledger").fetchall():
        kind = "given" if row["reason"] in ("given", "taken") else "earned"
        result[str(row["bot_id"])][kind] += Decimal(str(row["amount"]))
    held = reserved(conn)
    for bot_id, item in result.items():
        item["free"] = item["given"] + item["earned"]
        item["reserved"] = min(held.get(bot_id, Decimal("0")), max(item["free"], Decimal("0")))
    return result


def total_free(conn: Any) -> Decimal:
    return sum((item["free"] for item in money(conn).values()), Decimal("0"))


def listing(conn: Any) -> list[dict[str, Any]]:
    """Every bot in order, with its money, its bet (position) if it has one, and a second one that came back."""
    amounts = money(conn)
    bets: dict[str, list[dict[str, Any]]] = {}
    for row in conn.execute(
        f"""SELECT p.bot_id,p.id,p.match_name,p.source_match_id,p.status,p.filled_shares,p.average_entry_price,
                   p.created_at_utc,p.bought_at_utc,pm.asset_id,pm.condition_id,pm.redeem_status
            FROM positions p LEFT JOIN live_position_metadata pm ON pm.position_id=p.id
            WHERE p.bot_id IS NOT NULL AND p.status IN {ACTIVE} ORDER BY p.created_at_utc DESC""").fetchall():
        bets.setdefault(str(row["bot_id"]), []).append(dict(row))
    last = {str(row[0]): row[1] for row in conn.execute(
        "SELECT bot_id,MAX(bought_at_utc) FROM positions WHERE bot_id IS NOT NULL GROUP BY bot_id").fetchall()}
    result = []
    for row in conn.execute("SELECT * FROM bots ORDER BY place").fetchall():
        bot, mine = {**dict(row), **amounts[str(row["id"])]}, bets.get(str(row["id"]), [])
        bot["enabled"] = bool(row["enabled"])
        bot["last_buy_at_utc"] = last.get(str(row["id"]))
        bot["wins"] = _wins(conn, bot)
        for bet in mine:
            # What is still in the bet, at what it cost: the shares already sold took their part with them.
            fills = conn.execute(
                """SELECT f.shares,f.price,f.fee FROM order_fills f JOIN orders o ON o.id=f.order_id
                   WHERE o.position_id=? AND f.side='BUY'""", (bet["id"],)).fetchall()
            bought = sum((Decimal(item["shares"]) for item in fills), Decimal("0"))
            paid = sum((Decimal(item["shares"]) * Decimal(item["price"]) + Decimal(item["fee"]) for item in fills),
                       Decimal("0"))
            bet["cost"] = paid * Decimal(str(bet["filled_shares"] or 0)) / bought if bought else Decimal("0")
        bot["bet"], bot["returned_bets"] = mine[0] if mine else None, mine[1:]
        result.append(bot)
    return result


def _wins(conn: Any, bot: dict[str, Any]) -> int:
    """Bets bought in this run and closed with a profit. Zero while it is off: every run counts from the start."""
    started = _time(bot["run_started_utc"]) if bot["enabled"] else None
    if started is None:
        return 0
    booked: dict[str, Decimal] = {}
    for row in conn.execute(
        """SELECT l.position_id,l.amount,p.created_at_utc FROM bot_ledger l JOIN positions p ON p.id=l.position_id
           WHERE l.bot_id=? AND p.status='closed'""", (bot["id"],)).fetchall():
        created = _time(row["created_at_utc"])
        if created is not None and created >= started:
            booked[row["position_id"]] = booked.get(row["position_id"], Decimal("0")) + Decimal(str(row["amount"]))
    return sum(1 for amount in booked.values() if amount > 0)


def hour(minute: int | None) -> str | None:
    return None if minute is None else f"{minute // 60:02d}:{minute % 60:02d}"


def _window(bot: dict[str, Any], now: datetime) -> tuple[str | None, str | None]:
    """The hours of this run: the ones we are in, or the next ones. They may pass midnight."""
    first, last = bot["from_minute"], bot["to_minute"]
    if first is None or last is None:
        return None, None
    zone = owner_zone()
    for shift in (-1, 0, 1):
        day = now.astimezone(zone).date() + timedelta(days=shift)
        begin = datetime.combine(day, time(first // 60, first % 60), zone)
        end = datetime.combine(day + timedelta(days=int(last < first)), time(last // 60, last % 60), zone)
        if end > now:
            return _iso(begin), _iso(end)
    raise AssertionError("tomorrow ends after now")


def waits(bot: dict[str, Any], now: datetime) -> bool:
    """Switched on, but its hour has not come yet."""
    begins = _time(bot.get("run_from_utc"))
    return begins is not None and now < begins


def overview(database: Any) -> list[dict[str, Any]]:
    with database.connection() as conn:
        return listing(conn)


def names(database: Any) -> dict[str, str]:
    with database.connection() as conn:
        return {str(row["id"]): str(row["name"]) for row in conn.execute("SELECT id,name FROM bots").fetchall()}


def _begin(conn: Any, bot_id: str) -> dict[str, Any]:
    conn.execute("BEGIN IMMEDIATE")
    row = conn.execute("SELECT * FROM bots WHERE id=?", (bot_id,)).fetchone()
    if row is None:
        raise BotError("Botul nu există.")
    return dict(row)


def _audit(conn: Any, event: str, detail: dict[str, Any], now_utc: str) -> None:
    conn.execute("INSERT INTO audit_log(event_type,detail,created_at_utc) VALUES (?,?,?)",
                 (event, json.dumps(detail, separators=(",", ":"), ensure_ascii=False), now_utc))


def set_enabled(database: Any, bot_id: str, enabled: bool, now_utc: str) -> None:
    if not isinstance(enabled, bool):
        raise BotError("Butonul poate fi doar pornit sau oprit.")
    with database.connection() as conn:
        _switch(conn, _begin(conn, bot_id), enabled, now_utc)


def _switch(conn: Any, bot: dict[str, Any], enabled: bool, now_utc: str, why: str | None = None) -> None:
    if enabled and bot["enabled"]:
        return  # already running: its hours and its wins go on
    begins, ends = _window(bot, _time(now_utc) or _utc_now()) if enabled else (None, None)
    conn.execute(
        """UPDATE bots SET enabled=?,alert=NULL,run_started_utc=?,run_from_utc=?,run_until_utc=?,stopped_why=?,
           updated_at_utc=? WHERE id=?""",
        (int(enabled), now_utc if enabled else None, begins, ends, why, now_utc, bot["id"]))
    _audit(conn, "bot_switched", {"bot": bot["id"], "enabled": enabled, **({"why": why} if why else {})}, now_utc)


def _minute(value: Any) -> int | None:
    if value is None:
        return None
    parts = str(value).split(":")
    if len(parts) != 2 or not all(part.isascii() and part.isdigit() and len(part) == 2 for part in parts):
        raise BotError("Ora se scrie ca 16:00.")
    hours, minutes = int(parts[0]), int(parts[1])
    if hours > 23 or minutes > 59:
        raise BotError("Ora se scrie ca 16:00.")
    return hours * 60 + minutes


def set_program(database: Any, bot_id: str, begins: Any, ends: Any, wins: Any, start: Any, now_utc: str) -> None:
    """Its hours (both or none) and after how many won bets it stops (None = never). ``start``: also switch it on.

    A bot that is already on keeps its won bets, unless its new hours begin later.
    """
    first, last = _minute(begins), _minute(ends)
    if (first is None) != (last is None):
        raise BotError("Pune și ora de pornire, și ora de oprire.")
    if first is not None and first == last:
        raise BotError("Ora de oprire trebuie să fie alta decât ora de pornire.")
    if wins is not None and (type(wins) is not int or not 1 <= wins <= MOST_WINS):
        raise BotError(f"Numărul de câștiguri este între 1 și {MOST_WINS}.")
    if not isinstance(start, bool):
        raise BotError("Botul poate fi doar pornit sau lăsat cum este.")
    with database.connection() as conn:
        bot = {**_begin(conn, bot_id), "from_minute": first, "to_minute": last, "stop_wins": wins}
        conn.execute("UPDATE bots SET from_minute=?,to_minute=?,stop_wins=?,updated_at_utc=? WHERE id=?",
                     (first, last, wins, now_utc, bot_id))
        _audit(conn, "bot_program_updated", {"bot": bot_id, "from": hour(first), "to": hour(last), "wins": wins}, now_utc)
        if bot["enabled"]:
            now = _time(now_utc) or _utc_now()
            bot["run_from_utc"], bot["run_until_utc"] = _window(bot, now)
            started = now_utc if waits(bot, now) else bot["run_started_utc"] or now_utc
            conn.execute("UPDATE bots SET run_started_utc=?,run_from_utc=?,run_until_utc=? WHERE id=?",
                         (started, bot["run_from_utc"], bot["run_until_utc"], bot_id))
        elif start:
            _switch(conn, bot, True, now_utc)


def _done(bot: dict[str, Any], now: datetime) -> str | None:
    if not bot["enabled"]:
        return None
    if bot["stop_wins"] is not None and bot["wins"] >= bot["stop_wins"]:
        return f"{bot['wins']} din {bot['stop_wins']} câștigate"
    ends = _time(bot["run_until_utc"])
    return f"ora {hour(bot['to_minute'])}" if ends is not None and now >= ends else None


def finish_programs(database: Any, now_utc: str) -> list[dict[str, Any]]:
    """Switch off every bot whose program is over. Only the owner switches it on again; an open bet goes on."""
    now = _time(now_utc) or _utc_now()
    with database.connection() as conn:
        if not any(_done(bot, now) for bot in listing(conn)):  # almost always: no write lock for nothing
            return []
        conn.execute("BEGIN IMMEDIATE")
        finished = []
        for bot in listing(conn):
            why = _done(bot, now)
            if why:
                _switch(conn, bot, False, now_utc, why)
                finished.append({"id": bot["id"], "name": bot["name"], "why": why,
                                 "open_bet": bool(bot["bet"] and bot["bet"]["bought_at_utc"])})
    return finished


def set_stake(database: Any, bot_id: str, mode: Any, amount: Any, now_utc: str) -> None:
    if mode not in ("fixed", "unlimited"):
        raise BotError("Miza poate fi „Tot soldul lui” sau „Fixă”.")
    with database.connection() as conn:
        bot = _begin(conn, bot_id)
        amount = bot["stake_amount_usdc"] if amount is None else amount
        if type(amount) is not int or not 1 <= amount <= 5000:
            raise BotError("Miza fixă este o sumă întreagă, între 1 și 5.000 $.")
        conn.execute("UPDATE bots SET stake_mode=?,stake_amount_usdc=?,alert=NULL,updated_at_utc=? WHERE id=?",
                     (mode, amount, now_utc, bot_id))
        _audit(conn, "bot_stake_updated", {"bot": bot_id, "mode": mode, "amount": amount}, now_utc)


def parse_amount(value: Any) -> Decimal:
    try:
        amount = None if isinstance(value, bool) else Decimal(str(value).strip().replace(",", "."))
    except InvalidOperation:
        amount = None
    if amount is None or not amount.is_finite() or not CENT <= amount <= 10_000_000 or amount != amount.quantize(CENT):
        raise BotError("Suma trebuie să fie de cel puțin 0,01 $, cu cel mult două zecimale.")
    return amount


def move_money(
    database: Any, bot_id: str, amount: Decimal, base: Decimal | Callable[[Any], Split] | None, now_utc: str,
) -> None:
    """Give (positive) or take (negative). ``base``: see ``Account``; None = the account is not read yet.

    The API sends a function instead: it is asked here, in the transaction that writes the money, so nothing
    (a withdrawal, a trade just booked, another gift) comes between the check and the writing.
    """
    with database.connection() as conn:
        _begin(conn, bot_id)
        amounts = money(conn)
        if amount > 0:
            held = ""
            if callable(base):
                split = base(conn)
                base = None if split.spare is None else split.spare + split.given
                held = f" Alți {dollars(split.held)} sunt reținuți: {split.why}." if split.held else ""
            if base is None:
                raise BotError("Soldul contului nu este citit încă. Încearcă din nou în câteva secunde.")
            bot = conn.execute("SELECT stake_mode,stake_amount_usdc FROM bots WHERE id=?", (bot_id,)).fetchone()
            room = Decimal(bot["stake_amount_usdc"]) - max(Decimal("0"), amounts[bot_id]["free"])
            if bot["stake_mode"] == "fixed" and amount > max(Decimal("0"), room):
                raise BotError(f"Pe miză fixă botul ține doar miza. Îi mai poți da cel mult {dollars(max(Decimal('0'), room))}.")
            left = max(Decimal("0"), base - sum((item["given"] for item in amounts.values()), Decimal("0")))
            if amount > left:
                raise BotError(f"Poți da cel mult suma neîmpărțită: {dollars(left)}.{held}")
        else:
            free = max(Decimal("0"), amounts[bot_id]["free"] - amounts[bot_id]["reserved"])
            if -amount > free:
                raise BotError(f"Poți lua doar banii liberi ai botului: {dollars(free)}.")
        conn.execute("INSERT INTO bot_money(bot_id,amount,reason,created_at_utc) VALUES (?,?,?,?)",
                     (bot_id, str(amount), "given" if amount > 0 else "taken", now_utc))
        conn.execute("UPDATE bots SET alert=NULL,updated_at_utc=? WHERE id=?", (now_utc, bot_id))
        _audit(conn, "bot_money_moved", {"bot": bot_id, "amount": str(amount)}, now_utc)


def release_profit(database: Any, now_utc: str) -> dict[str, Decimal]:
    """A bot with a fixed stake keeps its stake; what is above goes to the unallocated money, where no bot reaches it.

    Only between bets, and only once the last movement has settled. "All its money" keeps and plays everything.
    Bookkeeping, like ``move_money``: nothing moves on Polymarket, so it also runs while the engine is stopped.
    """
    with database.connection() as conn:
        if not _above_stake(conn, now_utc):  # almost always: no write lock for nothing
            return {}
        conn.execute("BEGIN IMMEDIATE")
        released = _above_stake(conn, now_utc)
        for bot_id, above in released.items():
            conn.execute("INSERT INTO bot_money(bot_id,amount,reason,created_at_utc) VALUES (?,?,'taken',?)",
                         (bot_id, str(-above), now_utc))
            _audit(conn, "bot_profit_released", {"bot": bot_id, "amount": str(above)}, now_utc)
    return released


def _above_stake(conn: Any, now_utc: str) -> dict[str, Decimal]:
    now, result = _time(now_utc), {}
    for bot in listing(conn):
        if bot["stake_mode"] != "fixed" or bot["bet"] is not None or bot["reserved"] > 0:
            continue
        above = (bot["free"] - Decimal(bot["stake_amount_usdc"])).quantize(CENT, rounding=ROUND_DOWN)
        if above < CENT:
            continue
        moved = _time(conn.execute("SELECT MAX(created_at_utc) FROM bot_ledger WHERE bot_id=?", (bot["id"],)).fetchone()[0])
        if moved is None or (now - moved).total_seconds() >= SETTLE_SECONDS:
            result[str(bot["id"])] = above
    return result


def note_alert(database: Any, bot_id: str, code: str | None) -> bool:
    """Remember why a bot cannot buy. True only when this is news, so it is told once."""
    with database.connection() as conn:
        return conn.execute("UPDATE bots SET alert=? WHERE id=? AND alert IS NOT ?", (code, bot_id, code)).rowcount > 0


def stake_settings(settings: dict[str, Any], bot: dict[str, Any]) -> dict[str, Any]:
    """The common rules with the stake of this bot."""
    return {**settings, "stake_mode": bot["stake_mode"], "stake_amount_usdc": int(bot["stake_amount_usdc"])}


def needed(bot: dict[str, Any]) -> Decimal:
    """The least a bot must have free. "All its money" is judged against the market's own minimum later."""
    return Decimal(bot["stake_amount_usdc"]) if bot["stake_mode"] == "fixed" else Decimal("1")


def in_turn(bots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Switched on and without a bet: the one that bought longest ago first."""
    return sorted((bot for bot in bots if bot["enabled"] and bot["bet"] is None),
                  key=lambda bot: (bot["last_buy_at_utc"] or "", bot["place"]))


def possibly_filled(orders: list[dict[str, Any]], open_orders: list[Any]) -> list[dict[str, Any]]:
    """Our unfinished orders that Polymarket does not show as waiting exactly as we booked them.

    Only these can have moved money that the books do not have yet.
    """
    matched = {str(_field(item, "id") or ""): Decimal(str(_field(item, "size_matched") or 0)) for item in open_orders}
    return [order for order in orders
            if matched.get(str(order.get("exchange_order_id") or "")) is None
            or matched[str(order["exchange_order_id"])] > Decimal(str(order.get("filled_shares") or 0))]


def _field(item: Any, name: str) -> Any:
    return item.get(name) if isinstance(item, dict) else getattr(item, name, None)


def _number(value: Any) -> Decimal | None:
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def on_the_way(conn: Any, open_orders: list[Any] | None) -> dict[str, Decimal]:
    """Per bot: money that its unfinished BUY may have taken from the wallet before the books have it."""
    ours = [dict(row) for row in conn.execute(
        f"""SELECT o.id,o.exchange_order_id,o.filled_shares FROM orders o JOIN live_order_metadata m ON m.order_id=o.id
            JOIN positions p ON p.id=o.position_id WHERE o.side='BUY' AND p.bot_id IS NOT NULL AND {PENDING}""").fetchall()]
    return reserved(conn, (str(item["id"]) for item in possibly_filled(ours, open_orders or [])))


def unsettled(conn: Any, now: datetime, read: datetime | None = None) -> list[dict[str, Any]]:
    """Booked trades that the chain has not confirmed: until then what they moved may not show, or may come back.

    With ``read``, the time of a reading of the account, also those confirmed or cancelled (``cancelled``) since:
    that reading may be from before.
    """
    rows = [dict(row) for row in conn.execute(
        """SELECT o.position_id,p.bot_id,f.side,f.shares,f.price,f.fee,f.filled_at_utc,f.confirmed_at_utc AS ended_at_utc,
                  0 AS cancelled FROM order_fills f
           JOIN orders o ON o.id=f.order_id JOIN positions p ON p.id=o.position_id
           WHERE f.status IS NOT NULL AND (f.status<>'CONFIRMED' OR f.confirmed_at_utc IS NOT NULL)
           ORDER BY f.rowid DESC LIMIT 100""").fetchall()]
    rows += [dict(row) for row in conn.execute(
        """SELECT o.position_id,p.bot_id,f.side,f.shares,f.price,f.fee,NULL AS filled_at_utc,
                  f.failed_at_utc AS ended_at_utc,1 AS cancelled FROM failed_trades f
           JOIN orders o ON o.id=f.order_id JOIN positions p ON p.id=o.position_id
           WHERE f.side IS NOT NULL ORDER BY f.rowid DESC LIMIT 100""").fetchall()] if read else []

    def open_still(row: dict[str, Any]) -> bool:
        ended = _time(row["ended_at_utc"])
        if ended is not None:
            return read is not None and (read - ended).total_seconds() < SETTLE_SECONDS
        filled = _time(row["filled_at_utc"])
        return filled is None or now - filled < UNSETTLED_FOR
    return [row for row in rows if open_still(row)]


@dataclass(frozen=True)
class Reading:
    """One look at the account. The orders are read right after the cash; the shares come from a source that may be late."""

    cash: Decimal | None
    at: datetime | None
    orders: list[Any] | None = None             # waiting on Polymarket; None = not known
    shares: dict[str, Decimal] | None = None    # asset id -> shares; None = not known


def shares_of(positions: Iterable[Any]) -> dict[str, Decimal]:
    result = {}
    for item in positions:
        asset = next((str(_field(item, key)) for key in ("asset_id", "asset", "token_id") if _field(item, key)), "")
        size = next((_number(_field(item, key)) for key in ("current_size", "size") if _field(item, key) is not None), None)
        if asset and size:
            result[asset] = size
    return result


def reading(account: dict[str, Any]) -> Reading:
    """The reading that the dashboard already has (polymarket_account.account_status)."""
    data = account.get("account_data") or {}

    def items(name: str) -> list[Any] | None:
        block = data.get(name) or {}
        return None if block.get("status") == "not_synced" else block.get("items")
    positions = items("positions")
    return Reading(
        cash=_number((data.get("balance") or {}).get("total")),
        at=_time((account.get("connection") or {}).get("checked_at_utc")),
        orders=items("open_orders"), shares=None if positions is None else shares_of(positions))


@dataclass(frozen=True)
class Split:
    """What nobody has, in the account as it is known now."""

    spare: Decimal | None       # can be given or withdrawn; below zero = nothing can, None = the cash was never read
    held: Decimal               # kept aside on top of it until it is known whose it is
    why: str | None             # in one line, for the owner
    short: bool                 # money is missing: ``spare`` says how much
    settled: bool               # the last reading agrees with the one before
    given: Decimal              # what the bots had been given when this was counted

    @property
    def unallocated(self) -> Decimal | None:
        return self.spare if self.spare is None or self.short else max(Decimal("0"), self.spare)


def _names(names: Iterable[str]) -> str:
    return " și ".join(f"lui {name}" for name in names)


class Account:
    """The unallocated money. ``split`` is the only place that counts it: screen, API, withdrawal, alarm and MCP ask it.

    ``base`` = cash - what the bots' own bets booked = unallocated + everything given. Only the owner
    changes it (deposit, withdrawal, a bet by hand), so a reading taken while a trade is being booked
    is recognised: it is believed only when the next one says the same.

    On 1 January 2027 a sale waited 17 minutes to be booked: its 8.68 $ looked unallocated, were given to a bot,
    and were then counted once more as the bet's own. So a base that has changed holds back the most that the open
    bets may have paid (1 $ for a share), until each of them is confirmed:
      - its SELL still waits on Polymarket, in the reading of the cash; or
      - the list of positions has shown its shares for ten minutes since the base changed (that list may be late); or
      - the base is, to the cent, the one from when everything was confirmed: nothing has been paid.
    None of them counts while the chain has not confirmed its purchase: that one may still be cancelled and paid back.
    A bet that ends is booked, so nothing is held for ever.
    """

    def __init__(self) -> None:
        self.base: Decimal | None = None
        self._other: tuple[Decimal, datetime | None] | None = None  # a different base, seen in one reading so far
        self._least: Decimal | None = None       # the last reading, if it is from before the newest BUY
        self._read: datetime | None = None       # when that reading was made
        self._agreed: datetime | None = None     # the last reading that gave ``base``
        self._since: datetime | None = None      # the reading in which ``base`` appeared
        self._clean: Decimal | None = None       # the base when every open bet was confirmed
        self._listed: dict[str, datetime] = {}   # bet -> since when the list of positions shows its shares
        self._lock = threading.RLock()           # the screen, the API and the alarm ask from different threads

    @property
    def settling(self) -> bool:
        return self.base is None or self._other is not None

    def observe(self, conn: Any, cash: Any, checked_at_utc: Any) -> None:
        checked = _time(checked_at_utc)
        if cash is None or checked is None:
            return
        value = Decimal(str(cash)) - sum((item["earned"] for item in money(conn).values()), Decimal("0"))
        # Booked so close to the reading that the cash may be from before.
        recent = [Decimal(str(row["amount"])) for row in conn.execute(
            "SELECT amount,created_at_utc FROM bot_ledger WHERE reason NOT IN ('given','taken')").fetchall()
            if (booked := _time(row["created_at_utc"])) and (checked - booked).total_seconds() < SETTLE_SECONDS]
        self._least, self._read = value + sum((amount for amount in recent if amount < 0), Decimal("0")), checked
        if self.base is not None and (_same(value, self.base) or (recent and _same(value + sum(recent), self.base))):
            self._other, self._agreed = None, checked
        elif recent:
            self._other = (value, None)
        elif self.base is None or (self._other is not None and _same(self._other[0], value)
                                   and self._other[1] not in (None, checked)):
            self._since = self._other[1] if self._other and self._other[1] else checked
            self.base, self._other, self._agreed = value, None, checked
            self._listed.clear()
        elif self._other is None or self._other[1] != checked or self._other[0] != value:
            self._other = (value, checked)

    def split(self, conn: Any, seen: Reading, now: datetime) -> Split:
        with self._lock:
            self.observe(conn, seen.cash, seen.at)
            given = sum((item["given"] for item in money(conn).values()), Decimal("0"))
            if self._least is None:
                return Split(None, Decimal("0"), "se citește contul", False, False, given)
            bets = [dict(row) for row in conn.execute(
                f"""SELECT p.id,p.filled_shares,pm.asset_id,pm.redeem_status,b.name FROM positions p
                    JOIN bots b ON b.id=p.bot_id LEFT JOIN live_position_metadata pm ON pm.position_id=p.id
                    WHERE p.status IN {ACTIVE} ORDER BY b.place""").fetchall()]
            # The price of a BUY may still come back; the money of a sale may not be here yet, or never come.
            coming: dict[str, Decimal] = {}
            back: dict[str, Decimal] = {}  # the same for a cancelled BUY: the reading may have its price twice
            on_chain = unsettled(conn, now, self._agreed or self._read)
            for trade in on_chain:
                gross, fee, bot = Decimal(trade["shares"]) * Decimal(trade["price"]), Decimal(trade["fee"]), trade["bot_id"]
                if bot is not None and trade["side"] == "SELL":
                    coming[bot] = coming.get(bot, Decimal("0")) + gross - fee
                elif bot is not None and trade["cancelled"]:
                    back[bot] = back.get(bot, Decimal("0")) + gross + fee
            new = {trade["position_id"] for trade in on_chain if trade["side"] == "BUY"}
            for bet in bets:
                bet["unsettled"] = bet["id"] in new
            self._list(bets, seen)
            buying, leaving = on_the_way(conn, seen.orders), _leaving(conn, self._since, now)
            if not self.settling and not buying and not coming and not back and not leaving and not self._unconfirmed(bets, seen, self.base):
                self._clean = self.base

            expected = sum(buying.values(), Decimal("0")) + sum(coming.values(), Decimal("0"))
            if not self.settling and self.base + expected - given < -TOLERANCE:
                return Split(self.base + expected - given, Decimal("0"), None, True, True, given)
            # Each figure the account may really have -> what may not be ours to give of it. The smallest rest is sure.
            figures = {} if self.base is None else {self.base: leaving}
            if self.settling:
                figures[self._least] = max(figures.get(self._least, Decimal("0")), _leaving(conn, self._read, now))
            unconfirmed = {value: self._unconfirmed(bets, seen, value) for value in figures}
            twice = {value: Decimal("0") if self._clean is not None and _same(value, self._clean)
                     else sum(back.values(), Decimal("0")) for value in figures}
            least = min(value - gone - min(
                sum(unconfirmed[value].values(), Decimal("0")) + twice[value],
                # The account covered the bots, so a payment is never more than what was left beside their money.
                max(Decimal("0"), value - _most_given(conn, self._since if value == self.base else self._read)),
            ) for value, gone in figures.items())
            most, low = max(figures), min(figures)
            names = [item["name"] for item in bets if any(item["id"] in part for part in unconfirmed.values())]
            reasons = ["se confirmă pariul " + _names(names)] if names else []
            if expected and self._clean is not None and min(self._clean, low + expected) > low:
                most = max(most, min(self._clean, low + expected))
                bots = {str(row["id"]): row["name"] for row in conn.execute("SELECT id,name FROM bots ORDER BY place")}
                reasons += [text + _names(name for key, name in bots.items() if part.get(key)) for text, part in (
                    ("se confirmă cumpărarea ", buying), ("se confirmă vânzarea ", coming)) if any(part.values())]
            if any(twice.values()):
                reasons.append("se întorc banii " + _names(str(row["name"]) for row in conn.execute(
                    "SELECT id,name FROM bots ORDER BY place").fetchall() if back.get(str(row["id"]))))
            if leaving:
                reasons.append("o retragere tocmai a plecat")
            held = max(Decimal("0"), most - given) - max(Decimal("0"), least - given)
            if held < TOLERANCE:
                held, reasons = Decimal("0"), []
            elif not reasons:
                reasons = ["se recitește contul"]
            return Split(least - given, held, ", ".join(reasons) or None, False, not self.settling, given)

    def _list(self, bets: list[dict[str, Any]], seen: Reading) -> None:
        """Since when the list of positions has shown each bet whole. A list that is missing says nothing."""
        if seen.shares is None or seen.at is None:
            return
        for bet in bets:
            if self.settling or Decimal(str(bet["filled_shares"] or 0)) - seen.shares.get(str(bet["asset_id"]), Decimal("0")) > DUST:
                self._listed.pop(bet["id"], None)
            else:
                self._listed.setdefault(bet["id"], seen.at)

    def _unconfirmed(self, bets: list[dict[str, Any]], seen: Reading, value: Decimal) -> dict[str, Decimal]:
        """Bet -> the most it may have paid into the account without the books knowing it, if the base is ``value``."""
        if self._clean is not None and _same(value, self._clean):
            return {}
        waiting: dict[str, Decimal] = {}
        for order in seen.orders or []:
            whole, sold = _number(_field(order, "original_size")), _number(_field(order, "size_matched"))
            if str(_field(order, "side")).upper().endswith("SELL") and whole is not None and sold is not None:
                asset = str(_field(order, "asset_id"))
                waiting[asset] = waiting.get(asset, Decimal("0")) + whole - sold
        result = {}
        for bet in bets:
            shares, asset, still = Decimal(str(bet["filled_shares"] or 0)), str(bet["asset_id"]), Decimal("0")
            if str(bet["redeem_status"]) in ("None", "not_started") and not bet["unsettled"]:
                still = waiting.get(asset, Decimal("0"))
                since = self._listed.get(bet["id"])
                if (since and seen.at and seen.shares is not None and self.base is not None and _same(value, self.base)
                        and (seen.at - since).total_seconds() >= LATE_LIST_SECONDS):
                    still = max(still, seen.shares.get(asset, Decimal("0")))
            if shares - still > DUST:
                result[bet["id"]] = shares - still   # a share never pays more than 1 $
        return result


def _same(one: Decimal, other: Decimal) -> bool:
    return abs(one - other) < CENT / 100


def _most_given(conn: Any, since: datetime | None) -> Decimal:
    """The most the bots together had been given at any moment since then. What is taken from them later is sure money."""
    total = most = Decimal("0")
    for row in conn.execute("SELECT amount,created_at_utc FROM bot_money ORDER BY id").fetchall():
        total += Decimal(str(row["amount"]))
        moved = _time(row["created_at_utc"])
        most = max(most, total) if since and moved and moved > since else total
    return most


def _leaving(conn: Any, since: datetime | None, now: datetime) -> Decimal:
    """Withdrawals sent after the base was read: the money is gone, whatever the base still says.

    Only for a while: a withdrawal that never shows (a deposit of the same amount) must not hold money for ever.
    """
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='withdrawal_transfers'").fetchone() is None:
        return Decimal("0")
    result = Decimal("0")
    for row in conn.execute("""SELECT created_at_utc,amount_usdc FROM withdrawal_transfers
                               WHERE NOT (status='failed' AND transaction_id IS NULL) ORDER BY id DESC LIMIT 5""").fetchall():
        sent = _time(row["created_at_utc"])
        if sent and now - sent < WITHDRAWAL_SHOWS and (since is None or sent >= since):
            result += Decimal(row["amount_usdc"])
    return result

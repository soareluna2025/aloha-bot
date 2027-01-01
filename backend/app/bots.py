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
from datetime import datetime, time, timedelta, timezone
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from typing import Any, Iterable

from .telegram_texts import owner_zone

ACTIVE = "('pending_entry','open','partially_filled','closing')"
PENDING = """(m.reconcile_status IN ('pending','reconciliation_required')
              OR o.status IN ('pending_submit','submitting','submitted','submission_unknown','partially_filled'))"""
CENT = Decimal("0.01")
# Rounded fees: a difference this small is not missing money.
TOLERANCE = Decimal("0.05")
# After an executed BUY the next bot waits this long and for a new list from AlohaScan.
BUY_GAP_SECONDS = 60
# The wallet reading and the books do not change in the same second.
SETTLE_SECONDS = 10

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
-- One bet or BUY order per bot, whatever the code does.
CREATE UNIQUE INDEX IF NOT EXISTS idx_positions_one_per_bot
    ON positions(bot_id) WHERE bot_id IS NOT NULL AND status IN {ACTIVE};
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
    """Every bot in order, with its money and its bet (position) if it has one."""
    amounts = money(conn)
    bets = {str(row["bot_id"]): dict(row) for row in conn.execute(
        f"""SELECT p.bot_id,p.id,p.match_name,p.source_match_id,p.status,p.filled_shares,p.average_entry_price,
                   p.created_at_utc,p.bought_at_utc,pm.asset_id,pm.condition_id,pm.redeem_status
            FROM positions p LEFT JOIN live_position_metadata pm ON pm.position_id=p.id
            WHERE p.bot_id IS NOT NULL AND p.status IN {ACTIVE}""").fetchall()}
    last = {str(row[0]): row[1] for row in conn.execute(
        "SELECT bot_id,MAX(bought_at_utc) FROM positions WHERE bot_id IS NOT NULL GROUP BY bot_id").fetchall()}
    result = []
    for row in conn.execute("SELECT * FROM bots ORDER BY place").fetchall():
        bot, bet = {**dict(row), **amounts[str(row["id"])]}, bets.get(str(row["id"]))
        bot["enabled"] = bool(row["enabled"])
        bot["last_buy_at_utc"] = last.get(str(row["id"]))
        bot["wins"] = _wins(conn, bot)
        if bet is not None:
            # What is still in the bet, at what it cost: the shares already sold took their part with them.
            fills = conn.execute(
                """SELECT f.shares,f.price,f.fee FROM order_fills f JOIN orders o ON o.id=f.order_id
                   WHERE o.position_id=? AND f.side='BUY'""", (bet["id"],)).fetchall()
            bought = sum((Decimal(item["shares"]) for item in fills), Decimal("0"))
            paid = sum((Decimal(item["shares"]) * Decimal(item["price"]) + Decimal(item["fee"]) for item in fills),
                       Decimal("0"))
            bet["cost"] = paid * Decimal(str(bet["filled_shares"] or 0)) / bought if bought else Decimal("0")
        bot["bet"] = bet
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


def move_money(database: Any, bot_id: str, amount: Decimal, base: Decimal | None, now_utc: str) -> None:
    """Give (positive) or take (negative). ``base``: see ``Account``; None = the account is not read yet."""
    with database.connection() as conn:
        _begin(conn, bot_id)
        amounts = money(conn)
        if amount > 0:
            if base is None:
                raise BotError("Soldul contului nu este citit încă. Încearcă din nou în câteva secunde.")
            bot = conn.execute("SELECT stake_mode,stake_amount_usdc FROM bots WHERE id=?", (bot_id,)).fetchone()
            room = Decimal(bot["stake_amount_usdc"]) - max(Decimal("0"), amounts[bot_id]["free"])
            if bot["stake_mode"] == "fixed" and amount > max(Decimal("0"), room):
                raise BotError(f"Pe miză fixă botul ține doar miza. Îi mai poți da cel mult {dollars(max(Decimal('0'), room))}.")
            left = max(Decimal("0"), base - sum((item["given"] for item in amounts.values()), Decimal("0")))
            if amount > left:
                raise BotError(f"Poți da cel mult suma neîmpărțită: {dollars(left)}.")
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


def next_buy(conn: Any, bots: list[dict[str, Any]], unfilled_since: dict[str, datetime] | None = None) -> dict[str, Any]:
    """When the next BUY may be sent: {"at": datetime or None, "needs_list": bool}.

    An executed BUY holds the others for BUY_GAP_SECONDS and until AlohaScan sends its list again.
    An order that is still waiting holds them for BUY_GAP_SECONDS at most, however often it is moved.
    """
    bought = [moment for moment in (_time(bot["last_buy_at_utc"]) for bot in bots) if moment is not None]
    waits = list(bought)
    unfilled = {bot["id"]: _time(bot["bet"]["created_at_utc"]) for bot in bots
                if bot["bet"] is not None and not bot["bet"]["bought_at_utc"]}
    # The engine also remembers an order that is being moved: it counts from its first placing.
    waits += [moment for moment in {**unfilled, **(unfilled_since or {})}.values() if moment is not None]
    row = conn.execute("SELECT checked_at_utc FROM service_checks WHERE service='aloha_api'").fetchone()
    received = _time(row["checked_at_utc"]) if row and row["checked_at_utc"] else None
    return {"at": max(waits) + timedelta(seconds=BUY_GAP_SECONDS) if waits else None,
            "needs_list": bool(bought) and (received is None or received <= max(bought))}


def possibly_filled(orders: list[dict[str, Any]], open_orders: list[Any]) -> list[dict[str, Any]]:
    """Our unfinished orders that Polymarket does not show as waiting exactly as we booked them.

    Only these can have moved money that the books do not have yet.
    """
    def field(item: Any, name: str) -> Any:
        return item.get(name) if isinstance(item, dict) else getattr(item, name, None)

    matched = {str(field(item, "id") or ""): Decimal(str(field(item, "size_matched") or 0)) for item in open_orders}
    return [order for order in orders
            if matched.get(str(order.get("exchange_order_id") or "")) is None
            or matched[str(order["exchange_order_id"])] > Decimal(str(order.get("filled_shares") or 0))]


class Account:
    """The unallocated money, from the wallet reading that the dashboard already has.

    ``base`` = cash - what the bots' own bets booked = unallocated + everything given. Only the owner
    changes it (deposit, withdrawal, a bet by hand), so a reading taken while a trade is being booked
    is recognised: it is believed only when the next one says the same.
    """

    def __init__(self) -> None:
        self.base: Decimal | None = None
        self._other: tuple[Decimal, str] | None = None  # a different base, seen in one reading so far

    @property
    def settling(self) -> bool:
        return self.base is None or self._other is not None

    def observe(self, conn: Any, cash: Any, checked_at_utc: Any) -> None:
        checked = _time(checked_at_utc)
        if cash is None or checked is None:
            return
        unknown = conn.execute(
            f"""SELECT 1 FROM orders o JOIN live_order_metadata m ON m.order_id=o.id
                WHERE o.exchange_order_id IS NULL AND {PENDING}
                UNION ALL SELECT 1 FROM live_position_metadata pm JOIN positions p ON p.id=pm.position_id
                WHERE p.status IN {ACTIVE} AND pm.redeem_status IN ('submitting','reconciliation_required')
                LIMIT 1""").fetchone() is not None
        last = _time(conn.execute("SELECT MAX(created_at_utc) FROM capital_ledger").fetchone()[0])
        value = Decimal(str(cash)) - sum((item["earned"] for item in money(conn).values()), Decimal("0"))
        fresh = not unknown and (last is None or (checked - last).total_seconds() >= SETTLE_SECONDS)
        if self.base is not None and abs(value - self.base) < CENT / 100:
            self._other = None
        elif not fresh:
            self._other = (value, "")
        elif self.base is None or (self._other is not None and abs(self._other[0] - value) < CENT / 100
                                   and self._other[1] not in ("", str(checked_at_utc))):
            self.base, self._other = value, None
        elif self._other is None or self._other[1] != str(checked_at_utc) or self._other[0] != value:
            self._other = (value, str(checked_at_utc))

    def unallocated(self, conn: Any) -> Decimal | None:
        if self.base is None:
            return None
        return self.base - sum((item["given"] for item in money(conn).values()), Decimal("0"))

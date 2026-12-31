"""Test helper: give a bot money and switch it on, as the owner does from Setări."""
from backend.app import bots

STAMP = "2026-01-01T00:00:00Z"


def ready(db, *names, amount="1000", mode="unlimited", stake=None):
    for name in names or ("A",):
        with db.connection() as conn:
            conn.execute("INSERT INTO bot_money(bot_id,amount,reason,created_at_utc) VALUES (?,?,'given',?)",
                         (name, str(amount), STAMP))
        bots.set_stake(db, name, mode, stake, STAMP)
        bots.set_enabled(db, name, True, STAMP)


def books(db):
    """bot -> free money, as text with cents."""
    with db.connection() as conn:
        return {bot: f"{item['free']:.2f}" for bot, item in bots.money(conn).items()}

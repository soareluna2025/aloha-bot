"""What the TEST buttons send: every option rendered by the same functions as the real messages."""
from __future__ import annotations

from decimal import Decimal

from . import telegram_texts as texts
from .alerts import BOT_COMMANDS, NGINX_COMMANDS, SERVER_COMMANDS, SSL_COMMANDS

MATCH = "Echipa A vs Echipa B"
D = Decimal


def samples(option: str, at_utc: str) -> list[str]:
    down, up = texts.connection_down, texts.connection_up
    if option == "ssl_expiring":
        return [texts.alert("🔐", "CERTIFICAT SSL", "Expiră în 2 zile", commands=SSL_COMMANDS)]
    if option == "ssl_renewal_failed":
        return [texts.alert("🔐", "CERTIFICAT SSL", "Reînnoirea automată a eșuat", commands=SSL_COMMANDS)]
    if option == "ssl_expired":
        return [texts.alert("🔐", "CERTIFICAT SSL", "A expirat", commands=SSL_COMMANDS)]
    if option == "nginx_down":
        return [down("NGINX", "Dashboardul nu se poate deschide", "2 min", NGINX_COMMANDS)]
    if option == "https_restored":
        return [up("DASHBOARD", "5 min")]
    if option == "websocket":
        return [down("WEBSOCKET", "Prețurile live nu mai vin", "2 min", BOT_COMMANDS), up("WEBSOCKET", "5 min")]
    if option == "backend_api":
        return [down("BOT", "Serviciul nu răspunde. Pozițiile și ordinele nu sunt urmărite", "2 min", BOT_COMMANDS),
                up("BOT", "5 min")]
    if option == "aloha_scan":
        return [down("ALOHA SCAN", "Nu mai trimite date", "2 min", BOT_COMMANDS), up("ALOHA SCAN", "5 min")]
    if option == "polymarket_api":
        return [down("POLYMARKET", "Conexiunea nu funcționează", "2 min", BOT_COMMANDS), up("POLYMARKET", "5 min")]
    if option == "telegram_api":
        return [up("TELEGRAM", "5 min")]
    if option == "server_critical":
        return [down("DISC", "Aproape epuizat: 0,8 GB liberi", "2 min", SERVER_COMMANDS, "CRITIC")]
    if option == "buy_filled":
        return [texts.buy_message(name=MATCH, invested=D("6.7988"), price=D("0.92"), shares=D("7.39"), at_utc=at_utc,
                                  match={"status": "live", "minute": 23, "score": {"home": 0, "away": 0}}, bot="Bot A")]
    if option == "sell_filled":
        return [texts.with_balance(item, D(balance)) for balance, item in (
            ("7.32", texts.sell_message(name=MATCH, received=D("7.3161"), price=D("0.99"), shares=D("7.39"), at_utc=at_utc,
                               cost=D("6.7988"), entry_price=D("0.92"), remaining=D("0"), bot="Bot A")),
            ("7.39", texts.position_won(MATCH, D("7.39"), D("6.7988"), D("0"), at_utc, bot="Bot A")),
            ("0", texts.position_lost(MATCH, D("6.7988"), D("0"), at_utc, bot="Bot B")))]
    if option == "order_failed":
        return [texts.order_rejected("BUY", MATCH, "not enough balance / allowance", attempt=1, bot="Bot A")]
    if option == "live_control":
        return [texts.with_balance(item, D("7.32")) for item in (
            texts.start_message(buy_prices=[D("0.80"), D("0.96")], sell_price=D("0.99"), first_minute=15, minute=65, matches=11,
                                bots=[("Bot A", D("20"), None), ("Bot B", D("20"), D("5"))], bets=[]),
            texts.stop_message(bets=[]), texts.stop_message(bets=[("Bot A", MATCH, True)]),
            texts.bot_program_done("Bot A", "3 din 3 câștigate"))]
    if option == "withdrawal":
        return [texts.withdrawal_message("Wirex", D("102"), arrived=False),
                texts.withdrawal_message("Exodus", D("102"), arrived=True)]
    if option == "insufficient_funds":
        return [texts.bot_stake_problem("Bot C", D("3.20"), D("5"))]
    if option == "position_blocked":
        return [texts.engine_error(option, "redeem_outcome_unknown", MATCH, BOT_COMMANDS, "Bot A")]
    if option == "order_uncertain":
        return [texts.order_uncertain("SELL", MATCH, "timeout", shares="8.81", price="0.99", bot="Bot A"),
                texts.order_resolved("SELL", MATCH, found=True, bot="Bot A")]
    if option == "balance_mismatch":
        return [texts.balance_changed(D("-4"), D("3.32")), texts.bots_money_short(D("4"))]
    if option == "safety_block":
        return [texts.engine_error(option, "untracked_open_orders", None, ())]
    raise ValueError("unknown notification option: " + option)


def test_message(option: str, at_utc: str) -> str:
    return "🧪 TEST\n\n" + "\n\n".join(samples(option, at_utc))

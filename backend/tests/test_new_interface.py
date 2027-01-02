"""The new interface shares app.js with the main page, so it must keep every field that script uses."""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"


def read(path: str) -> str:
    return (FRONTEND / path).read_text(encoding="utf-8")


def ids(page: str) -> list[str]:
    return re.findall(r'\bid="([^"]+)"', page)


class NewInterfaceTests(unittest.TestCase):
    def setUp(self):
        self.old, self.new = read("index.html"), read("assets/nou/index.html")

    def test_every_style_rule_is_closed_and_the_phone_rule_is_not_inside_another(self):
        """One missing bracket hid the phone layout on 1 January 2027: the bottom bar moved with the page."""
        for path in ("assets/nou/nou.css", "assets/nou/inel.css", "assets/nou/laptop.css", "assets/css/app.css"):
            text, depth = re.sub(r"/\*.*?\*/", "", read(path), flags=re.S), 0
            for place, sign in enumerate(text):
                depth += {"{": 1, "}": -1}.get(sign, 0)
                self.assertGreaterEqual(depth, 0, path)
                if text.startswith("@media", place):
                    self.assertEqual(depth, 0, (path, text[place:place + 60]))
            self.assertEqual(depth, 0, path)
        self.assertRegex(read("assets/nou/nou.css"), r"html,body\{height:100%;min-height:0;overflow:hidden")

    def test_ids_are_unique(self):
        self.assertEqual(len(ids(self.new)), len(set(ids(self.new))))

    def test_every_field_the_shared_script_needs_is_present(self):
        used = set(re.findall(r'"([A-Za-z][A-Za-z0-9]+)"', read("assets/js/app.js")))
        self.assertEqual((used & set(ids(self.old))) - set(ids(self.new)) - {
            "tradingSummarySell", "tradingSummaryMinute"}, set())

    def test_the_same_notifications_and_wallets_are_offered(self):
        for attribute in ("data-notify", "data-notify-test", "data-wallet"):
            pattern = attribute + r'="([^"]+)"'
            self.assertEqual(sorted(re.findall(pattern, self.new)), sorted(re.findall(pattern, self.old)))
        self.assertEqual(self.new.count("data-critical"), self.old.count("data-critical"))

    def test_both_pages_load_the_same_version_of_the_shared_script(self):
        pattern = r'/assets/js/app\.js\?v=[^"]+'
        self.assertEqual(re.findall(pattern, self.new), re.findall(pattern, self.old))

    def test_the_balance_ring_has_its_fields_on_both_pages_and_sends_no_command(self):
        trial, ring, script = read("assets/nou/proba.html"), read("assets/nou/sold-inel.js"), read("assets/nou/proba.js")
        fields = lambda text: set(re.findall(r'(?:\$|put)\("([A-Za-z]+)"', text)) - {"soldSplit"}
        self.assertEqual(fields(ring) - set(ids(self.new)), set())
        self.assertEqual((fields(ring) | fields(script)) - set(ids(trial)), set())
        self.assertNotIn("fetch(", ring + read("assets/nou/inel.js"))
        self.assertEqual(set(re.findall(r'/api/v1/[a-z/]+', script)), {"/api/v1/dashboard", "/api/v1/auth/login"})
        self.assertNotIn("app.js", trial)

    def test_the_ring_listens_before_the_shared_script_speaks(self):
        self.assertLess(self.new.index("sold-inel.js"), self.new.index("/assets/js/app.js"))
        self.assertIn('CustomEvent("aloha:dashboard"', read("assets/js/app.js"))
        self.assertIn('addEventListener("aloha:dashboard"', read("assets/nou/sold-inel.js"))

    def test_the_start_bar_only_uses_the_shared_buttons(self):
        bar, script = read("assets/nou/buton.js"), read("assets/nou/nou.js")
        for word in ("fetch(", "/api/", "WebSocket"):
            self.assertNotIn(word, bar)
        self.assertLess(self.new.index("buton.js"), self.new.index("nou.js"))
        # A tap never starts the bot: only the finished slide, or the keyboard after a question.
        self.assertIn("button === start && !slid && (event.detail > 0 || !window.confirm(", script)

    def test_the_first_minute_has_its_own_control_next_to_the_last_one(self):
        self.assertLess(self.new.index('data-setting="minMinute"'), self.new.index('data-setting="minute"'))
        self.assertIn("Cumpără de la minutul", self.new)
        for page in (self.old, self.new):
            self.assertIn('id="minMinuteInput" type="number" inputmode="numeric" min="1" max="60"', page)

    def test_the_points_of_the_last_ten_minutes_took_the_place_of_the_average(self):
        shared = read("assets/js/app.js")
        self.assertIn("Number.isInteger(action.last10) ? String(action.last10)", shared)
        self.assertNotIn("action.average", shared)
        self.assertIn('.match-average::before{content:"Ultimele 10 min"', read("assets/nou/nou.css"))
        self.assertIn('content:"ultimele 10 min "', read("assets/css/app.css"))
        self.assertNotRegex(read("assets/nou/nou.js"), r"(?i)\bmedi[ae]\b")

    def test_the_message_of_the_bot_is_shown_inside_the_bar(self):
        script = read("assets/nou/nou.js")
        self.assertIn('class="power-source"><span id="botNote"', self.new)
        self.assertIn('$("botNote").textContent', script)
        # The wording the script takes apart comes from the server.
        note = (FRONTEND.parent / "backend/app/bot_note.py").read_text(encoding="utf-8")
        self.assertIn("(verificate {checked} meciuri)", note)
        self.assertIn('f"{_names(match)}: ', note)

    def test_every_bot_has_a_card_on_the_first_tab_and_a_block_in_the_settings(self):
        home, settings = self.new.split('data-page="setari"')[0], self.new.split('data-page="setari"')[1]
        # From the top: the bar, the ring, the bots, the money nobody has.
        places = [home.index(item) for item in ('id="powerCard"', 'id="soldCard"', 'id="botCards"', 'id="botSplit"')]
        self.assertEqual(places, sorted(places))
        self.assertIn("<span>Neîmpărțit", home)
        # Three pages: the doors, the bots, the rules.
        doors, money, rules = re.split(r'data-page="(?:boti|reguli)"', settings)
        for item in ('href="#boti"', 'href="#reguli"', "Altele"):
            self.assertIn(item, doors)
        self.assertLess(money.index("Banii boților"), money.index('id="botSettings"'))
        places = [rules.index(item) for item in ('id="steps"', 'id="minSellPriceInput"', 'id="minutePanel"', 'id="rulesBar"')]
        self.assertEqual(places, sorted(places))

    def test_the_single_price_is_gone_and_the_steps_are_those_of_the_server(self):
        for text in (self.old, self.new, *(read(path) for path in ("assets/js/app.js", "assets/nou/nou.js", "assets/nou/reguli.js",
                                                                   "assets/nou/cursa.js", "assets/nou/boti.js"))):
            self.assertNotRegex(text, r"(?i)max_?buy|next_buy|al doilea meci|60 de secunde")
        from backend.app import price_steps
        script = read("assets/nou/trepte.js")
        lows = json.loads(re.search(r"LOWS = (\[[^]]*\])", script)[1])
        self.assertEqual(lows, [0, *(float(low) for low in price_steps.BOUNDS)])
        self.assertIn(f"MIN = {price_steps.MIN_X100 // 100}, MAX = {price_steps.MAX_X100 // 100};", script)
        # One command, sent only after the confirmation in the save bar.
        self.assertEqual((script.count("fetch("), re.findall(r'"(/api/[^"]*)"', script)), (1, ["/api/v1/bot/settings"]))
        self.assertEqual(read("assets/nou/reguli.js").count("steps.save()"), 1)

    def test_the_bots_come_from_the_server_and_are_not_written_in_the_page(self):
        script = read("assets/nou/boti.js")
        for text in (script, self.new, read("assets/js/app.js"), read("assets/nou/sold-inel.js")):
            self.assertNotRegex(text, r"Bot [A-Z]\b")
        self.assertLess(self.new.index("boti.js"), self.new.index("/assets/js/app.js"))
        used = set(re.findall(r'\$\("([A-Za-z]+)"', script)) | {
            prefix + end for prefix in re.findall(r'drawSplit\("([A-Za-z]+)"', script) for end in ("", "Value", "Note")}
        self.assertEqual(used - set(ids(self.new)), set())
        self.assertIn("botSplitValue", used)

    def test_the_page_of_the_bots_commands_only_the_bots(self):
        script = read("assets/nou/boti.js")
        self.assertEqual(re.findall(r'"(/api/[^"]*)"', script), ["/api/v1/bots/"])
        self.assertEqual(script.count("fetch("), 1)
        server = (FRONTEND.parent / "backend/app/main.py").read_text(encoding="utf-8")
        self.assertIn('@app.put("/api/v1/bots/{bot_id}"', server)
        self.assertIn('@app.post("/api/v1/bots/{bot_id}/money"', server)

    def test_a_tap_on_the_ring_of_a_bot_only_opens_its_details(self):
        script, drawing = read("assets/nou/boti.js"), read("assets/nou/fire.js")
        ring = script[script.index("  function makeRing("):script.index("  // The sheet of one bot")]
        self.assertIn("() => openSheet(id, root)", ring)
        sheet = script[script.index("  // The sheet of one bot"):script.index("  // \"1.234,50\"")]
        for text in (ring, sheet, drawing):
            for word in ("send(", "fetch(", "/api/", "WebSocket"):
                self.assertNotIn(word, text)
        # The second half of a double tap never reaches the switch under the finger.
        self.assertIn('Date.now() - openedAt < 500) { event.preventDefault(); event.stopPropagation(); }', sheet)

    def test_money_can_be_taken_back_while_the_account_does_not_cover_the_bots(self):
        script = read("assets/nou/boti.js")
        ready = script[script.index("const ready = "):].split("\n")[0]
        for word in ("short", "unallocated", "held"):
            self.assertNotIn(word, ready)
        self.assertIn("spare() < 0 ? 0 :", script[script.index("const room = "):].split("\n")[0])

    def test_everything_the_cards_told_is_still_told_on_a_phone(self):
        script = read("assets/nou/boti.js")
        self.assertIn("sheet = edits ? null : makeCard(id)", script)  # the same card, with its switch, its match and its prices
        self.assertIn("if (sheet) drawCard(sheet, bot);", script)
        for item in ("sheetFree", "sheetIn", "sheetStake", "botProblems", "lastBets", "homeMatchName"):
            self.assertIn(item, ids(self.new))
        self.assertLess(self.new.index("fire.js"), self.new.index("boti.js"))

    def test_no_money_moves_before_the_confirmation(self):
        script = read("assets/nou/boti.js")
        self.assertEqual(script.count('"/money"'), 1)
        confirmed = script[script.index('$("moneySave").addEventListener("click"'):script.index('$("moneyUndo").addEventListener("click"')]
        self.assertIn('send(id, "/money", "POST"', confirmed)
        # Taken before given; after a refusal or a lost answer nothing is sent again by itself.
        self.assertIn(".sort((a, b) => a[2] - b[2])", confirmed)
        self.assertIn("moves.clear(); break;", confirmed)

    def test_the_drawn_rules_are_saved_by_the_shared_script(self):
        rules, drawing = read("assets/nou/reguli.js"), read("assets/nou/pupitru.js")
        for word in ("fetch(", "/api/", "WebSocket"):
            self.assertNotIn(word, rules + drawing)
        for save in ("saveSellPriceButton", "saveMinMinuteButton", "saveMinuteButton"):
            self.assertIn(save, rules)
            self.assertIn(save, ids(self.new))
        self.assertIn('"aloha:forget-drafts"', read("assets/js/app.js"))
        self.assertLess(self.new.index("pupitru.js"), self.new.index("boti.js"))
        self.assertLess(self.new.index("reguli.js"), self.new.index("/assets/js/app.js"))

    def test_before_the_first_match_the_page_tells_what_comes_and_when_the_bots_begin(self):
        script = read("assets/nou/cursa.js")
        for node in ("clockMatch", "waitBots", "waitStop", "dayHours", "daySays"):
            self.assertIn(f'id="{node}"', self.new)
            self.assertIn(f'$("{node}")', script)
        self.assertIn("window.AlohaTrepte.limit(item.lambda_total)", script)   # the same steps as for a live match

    def test_the_race_only_shows_what_was_read(self):
        script = read("assets/nou/cursa.js")
        for word in ("fetch(", "/api/", "WebSocket", ".click()"):
            self.assertNotIn(word, script)
        for name in set(re.findall(r'\$\("([^"]+)"\)', script)):
            self.assertIn(name, ids(self.new))
        # The same order as in entry_choice.py: lambda to a tenth, shots on target, the younger match, the exact lambda.
        places = [script.index(item) for item in ("tenth(b.lambda) - tenth(a.lambda)", "b.shots - a.shots", "a.minute === null", "|| b.lambda - a.lambda")]
        self.assertEqual(places, sorted(places))
        self.assertIn('data.next_choice', script)
        self.assertLess(self.new.index("cursa.js"), self.new.index("/assets/js/app.js"))

    def test_the_strands_rest_while_nothing_happens(self):
        drawing = read("assets/nou/fire.js")
        self.assertIn("if (plays.size && canvas.offsetParent) running = window.requestAnimationFrame(frame);", drawing)
        self.assertEqual(drawing.count("requestAnimationFrame("), 2)
        self.assertIn("if (!calm.matches && canvas.offsetParent)", drawing)

    def test_the_common_stake_is_gone_from_both_pages(self):
        for text in (self.old, self.new, read("assets/js/app.js"), read("assets/nou/nou.js")):
            self.assertNotIn("stakeSlider", text)
            self.assertNotIn("saveStakeButton", text)
        self.assertNotIn("stake", read("assets/js/app.js").lower())

    def test_no_page_expects_a_single_bet(self):
        shared, ring = read("assets/js/app.js"), read("assets/nou/sold-inel.js")
        self.assertNotRegex(shared, r"\bbet_match\b")
        self.assertIn("for (const displayed of shownPositions)", shared)
        self.assertIn("a câștigat", ring)
        self.assertIn("followed.get(bot.id)", ring)

    def test_the_history_names_the_bot(self):
        self.assertIn('item.bot || "înainte de cei trei boți"', read("assets/js/app.js"))
        self.assertIn("înainte de cei trei boți", read("assets/nou/pariuri.js"))
        # The script adds up a bet only if none of its operations fell off the end of the list.
        self.assertIn("LISTED = 60", read("assets/nou/pariuri.js"))
        self.assertIn("operations.length >= LISTED", read("assets/nou/pariuri.js"))
        self.assertIn("OPERATIONS_SHOWN = 60", (FRONTEND.parent / "backend/app/db.py").read_text(encoding="utf-8"))


    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_a_bet_stays_on_the_day_it_was_bought(self):
        script = read("assets/nou/pariuri.js")
        start = script.index("  function betsOf(")
        source = script[start:script.index("\n  }\n", start) + 4]
        def row(bet, name, kind, at, gain=None, amount=None, fee=None):
            return {"bet": bet, "match_name": name, "bot": "Bot A", "type": kind, "timestamp_utc": at, "net_profit": gain, "amount": amount, "fee": fee}
        rows = [  # newest first, as the server lists them; the same teams may meet twice
            row("1", "A vs B", "SELL", "2026-12-30T23:20:00Z", gain="2.10", fee="0.03"),
            row("2", "C vs D", "LOST", "2026-12-30T22:58:00Z", gain="-15.00", amount="0"),
            row("1", "A vs B", "BUY", "2026-12-30T22:51:00Z", amount="12", fee="0.05"),
            row("1", "A vs B", "BUY", "2026-12-30T22:50:00Z", amount="8"),
            row("3", "A vs B", "SELL", "2026-12-30T21:00:00Z", gain="1.00"),
            row("2", "C vs D", "BUY", "2026-12-30T20:30:00Z", amount="15"),
        ]
        code = source + "\nconsole.log(JSON.stringify(betsOf(" + json.dumps(rows) + ")));"
        bets = json.loads(subprocess.run(["node", "-e", code], capture_output=True, text=True, check=True).stdout)
        self.assertEqual([(bet["key"], bet["at"], bet["profit"]) for bet in bets],
                         [("1", "2026-12-30T22:50:00Z", 2.1), ("3", "2026-12-30T21:00:00Z", 1), ("2", "2026-12-30T20:30:00Z", -15)])
        self.assertEqual((bets[0]["cost"], round(bets[0]["fee"], 2), bets[0]["sales"], bets[2]["end"]), (20, 0.08, 1, "LOST"))
        # "Azi" on the first tab goes by the moment the money came back or was lost.
        self.assertEqual([bet["closedAt"] for bet in bets],
                         ["2026-12-30T23:20:00Z", "2026-12-30T21:00:00Z", "2026-12-30T22:58:00Z"])
        self.assertIn("window.AlohaBets.ended()", read("assets/nou/nou.js"))
        # An end on another day than the bet shows its date too.
        self.assertIn("dayOf(bet.at) !== dayOf(bet.closedAt)", script)

    def test_the_bets_page_only_shows_what_was_read(self):
        script = read("assets/nou/pariuri.js")
        for word in ("fetch(", "/api/", "WebSocket", ".click()"):
            self.assertNotIn(word, script)
        for name in set(re.findall(r'\$\("([^"]+)"\)', script)):
            self.assertIn(name, ids(self.new))
        order = [self.new.index(name) for name in ("pupitru.js", "cursa.js", "pariuri.js", "/assets/js/app.js", "nou.js")]
        self.assertEqual(order, sorted(order))

    def test_prices_and_money_are_written_in_one_way(self):
        shared, own = read("assets/js/app.js"), read("assets/nou/nou.js") + read("assets/nou/boti.js") + read("assets/nou/sold-inel.js")
        self.assertNotIn('" USDC"', shared + own)
        self.assertNotRegex(shared, r'toFixed\(\d\)[^\n]*¢')
        self.assertNotRegex(shared + self.new + self.old, r"\d[.,]00¢")
        self.assertIn('.replace(",", ".")', shared[shared.index("function parseCentsInput"):][:300])


if __name__ == "__main__":
    unittest.main()

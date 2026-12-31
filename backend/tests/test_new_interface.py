"""The new interface shares app.js with the main page, so it must keep every field that script uses."""
import re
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

    def test_ids_are_unique(self):
        self.assertEqual(len(ids(self.new)), len(set(ids(self.new))))

    def test_every_field_the_shared_script_needs_is_present(self):
        used = set(re.findall(r'"([A-Za-z][A-Za-z0-9]+)"', read("assets/js/app.js")))
        self.assertEqual((used & set(ids(self.old))) - set(ids(self.new)) - {
            "tradingSummaryBuy", "tradingSummarySell", "tradingSummaryStake", "tradingSummaryMinute"}, set())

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


if __name__ == "__main__":
    unittest.main()

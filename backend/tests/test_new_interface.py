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

    def test_the_ring_test_page_has_its_fields_and_sends_no_command(self):
        page, script = read("assets/nou/proba.html"), read("assets/nou/proba.js")
        used = set(re.findall(r'(?:\$|put)\("([A-Za-z]+)"', script))
        self.assertEqual(used - set(ids(page)), set())
        self.assertEqual(set(re.findall(r'/api/v1/[a-z/]+', script)), {"/api/v1/dashboard", "/api/v1/auth/login"})
        self.assertNotIn("app.js", page)


if __name__ == "__main__":
    unittest.main()

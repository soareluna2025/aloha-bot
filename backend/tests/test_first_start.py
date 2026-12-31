"""scripts/install.sh: the first installation with several bots needs a clean start."""
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class FirstStartTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = str(Path(self.tmp.name) / "old.sqlite3")
        script = (ROOT / "scripts" / "install.sh").read_text(encoding="utf-8")
        self.check = re.search(r"first_start_is_clean\(\) \{.*?<<'PY'[^\n]*\n(.*?)\nPY\n", script, re.S).group(1)
        # Before the tests, so that --check says it too, and once more right before the code changes.
        self.assertEqual([script.count("\nfirst_start_is_clean"), script.index("\nfirst_start_is_clean") < script.index("rulez testele"),
                          script.rindex("\nfirst_start_is_clean") < script.index("\ngit_app merge --ff-only")], [3, True, True])
        self.sql("""CREATE TABLE live_engine_control(state TEXT); INSERT INTO live_engine_control VALUES('stopped');
                    CREATE TABLE positions(match_name TEXT, status TEXT); INSERT INTO positions VALUES('A vs B','closed');
                    CREATE TABLE orders(id TEXT, side TEXT, status TEXT); INSERT INTO orders VALUES('o','BUY','filled');
                    CREATE TABLE live_order_metadata(order_id TEXT, reconcile_status TEXT);
                    INSERT INTO live_order_metadata VALUES('o','reconciled');""")

    def sql(self, script):
        with sqlite3.connect(self.path) as conn:
            conn.executescript(script)
        conn.close()

    def result(self):
        done = subprocess.run([sys.executable, "-", self.path], input=self.check, capture_output=True, text=True)
        return done.returncode, done.stdout

    def test_only_a_clean_database_passes(self):
        self.assertEqual(self.result(), (0, ""))
        for change, back, text in (
                ("UPDATE positions SET status='open'", "UPDATE positions SET status='closed'", "A vs B"),
                ("UPDATE orders SET status='submitted'", "UPDATE orders SET status='filled'", "ordin deschis: BUY"),
                ("UPDATE live_engine_control SET state='running'", "UPDATE live_engine_control SET state='stopped'", "STOP")):
            self.sql(change)
            code, said = self.result()
            self.assertEqual(code, 1)
            self.assertIn(text, said)
            self.sql(back)
        self.assertEqual(self.result()[0], 0)

    def test_later_installations_may_have_open_bets(self):
        self.sql("CREATE TABLE bots(id TEXT); UPDATE positions SET status='open'")
        self.assertEqual(self.result()[0], 0)


if __name__ == "__main__":
    unittest.main()

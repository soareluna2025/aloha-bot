"""The euro rate is display only: a dead or broken source must never give a wrong amount or an error."""
import unittest
from pathlib import Path

from backend.app import fx

APP = Path(fx.__file__).parent


def kraken(rate):
    return {"error": [], "result": {"USDCEUR": {"c": [rate, "1"]}}}


class EuroRateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now, self.answers, self.calls = 1_800_000_000.0, {}, []
        self.fx = fx.EuroRate(self.fetch, lambda: self.now)

    async def fetch(self, url):
        name = "kraken" if "kraken" in url else "coinbase"
        self.calls.append(name)
        if name not in self.answers:
            raise ConnectionError("offline")
        return self.answers[name]

    async def test_kraken_is_read_once_in_six_hours(self):
        self.answers = {"kraken": kraken("0.93480")}
        self.assertEqual((await self.fx.current())["rate"], 0.9348)
        self.now += fx.REFRESH_SECONDS - 1
        await self.fx.current()
        self.assertEqual(self.calls, ["kraken"])
        self.now += 1
        self.answers = {"kraken": kraken("0.94")}
        self.assertEqual((await self.fx.current())["rate"], 0.94)

    async def test_coinbase_answers_when_kraken_fails_or_is_implausible(self):
        coinbase = {"data": {"currency": "USDC", "rates": {"EUR": "0.9351"}}}
        for broken in (None, {"error": ["EService:Busy"]}, kraken("93.5")):
            self.setUp()
            self.answers = {"coinbase": coinbase, **({"kraken": broken} if broken else {})}
            self.assertEqual((await self.fx.current())["rate"], 0.9351)

    async def test_without_sources_the_last_rate_stays_a_day_then_nothing_is_shown(self):
        self.assertIsNone((await self.fx.current())["rate"])
        await self.fx.current()
        self.assertEqual(self.calls, ["kraken", "coinbase"])  # the next try waits ten minutes
        self.now += fx.RETRY_SECONDS
        self.answers = {"kraken": kraken("0.9348")}
        await self.fx.current()
        self.answers = {}
        self.now += fx.KEEP_SECONDS - 1
        self.assertEqual((await self.fx.current())["rate"], 0.9348)
        self.now += 1
        self.assertIsNone((await self.fx.current())["rate"])

    def test_only_the_dashboard_route_uses_it(self):
        users = [path.name for path in APP.glob("*.py") if "EuroRate" in path.read_text(encoding="utf-8")]
        self.assertEqual(sorted(users), ["fx.py", "main.py"])
        self.assertIn('@app.get("/api/v1/fx", dependencies=[Depends(require_api_token)])', (APP / "main.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

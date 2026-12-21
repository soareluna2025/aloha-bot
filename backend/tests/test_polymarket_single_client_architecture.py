from pathlib import Path
import unittest
ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "backend" / "app"
def sources():
    return {f.name: f.read_text(encoding="utf-8") for f in APP.glob("*.py")}
class SingleAuthenticatedPolymarketClientArchitectureTests(unittest.TestCase):
    def test_no_public_sdk_client(self):
        hits = [name for name, src in sources().items() if "AsyncPublicClient" in src]
        self.assertEqual(hits, [], f"Public SDK client remains: {hits}")
    def test_no_public_account_sync_component(self):
        forbidden = ("PolymarketPublicAccountSync", "PUBLIC_ACCOUNT_SYNC", "POLYMARKET_ACCOUNT_SYNC")
        hits = [f"{name}:{token}" for name, src in sources().items() for token in forbidden if token in src]
        self.assertEqual(hits, [], f"Public account sync remains: {hits}")
    def test_main_does_not_start_independent_public_services(self):
        src = (APP / "main.py").read_text(encoding="utf-8")
        forbidden = ("PolymarketService", "POLYMARKET.run(", "POLYMARKET_ACCOUNT_SYNC", "polymarket-public-account-sync", "polymarket-read-only")
        hits = [token for token in forbidden if token in src]
        self.assertEqual(hits, [], f"Independent public services remain in main.py: {hits}")
    def test_account_module_does_not_depend_on_public_account_reader(self):
        src = (APP / "polymarket_account.py").read_text(encoding="utf-8")
        forbidden = ("polymarket_public_account", "PolymarketPublicAccountSync", "PUBLIC_ACCOUNT_SYNC", "public_snapshot")
        hits = [token for token in forbidden if token in src]
        self.assertEqual(hits, [], f"Dashboard account still depends on public reader: {hits}")
if __name__ == "__main__":
    unittest.main()

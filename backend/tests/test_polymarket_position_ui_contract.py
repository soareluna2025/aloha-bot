from __future__ import annotations

import unittest
from pathlib import Path


class PolymarketPositionUiContractTests(unittest.TestCase):
    def test_public_api_fields_and_terminal_states_are_handled(self):
        source = (
            Path(__file__).resolve().parents[2]
            / "frontend"
            / "assets"
            / "js"
            / "app.js"
        ).read_text(encoding="utf-8")

        self.assertIn("item.current_size ?? item.size ?? 0", source)
        self.assertIn('displayed.redeemable === true', source)
        self.assertIn('"REDEEMABLE"', source)
        self.assertIn('"RĂSCUMPĂRABILĂ"', source)
        self.assertIn("displayed.total_cost_usdc", source)
        self.assertIn("displayed.current_value", source)
        self.assertIn("displayed.total_pnl", source)
        self.assertNotIn(
            "items.find(item => Number(item && item.size) > 0) || items[0] || null",
            source,
        )


if __name__ == "__main__":
    unittest.main()

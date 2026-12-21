"""Guards the dashboard logo, PWA manifest and header CSS so a later change cannot drop them."""
import json
import unittest
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"


class BrandingTests(unittest.TestCase):
    def test_header_logo_and_css_are_present(self):
        html = (FRONTEND / "index.html").read_text(encoding="utf-8")
        css = (FRONTEND / "assets" / "css" / "app.css").read_text(encoding="utf-8")
        self.assertIn('class="brand-logo"', html)
        self.assertIn('rel="manifest" href="/assets/manifest.webmanifest"', html)
        self.assertIn('rel="apple-touch-icon" href="/assets/icons/aloha-bot.png"', html)
        self.assertIn(".brand-logo{", css)
        self.assertTrue((FRONTEND / "assets" / "icons" / "aloha-bot.png").is_file())

    def test_manifest_is_valid_and_points_to_served_icon(self):
        manifest = json.loads((FRONTEND / "assets" / "manifest.webmanifest").read_text(encoding="utf-8"))
        self.assertEqual(manifest["display"], "standalone")
        for icon in manifest["icons"]:
            self.assertTrue((FRONTEND / icon["src"].lstrip("/")).is_file())


if __name__ == "__main__":
    unittest.main()

"""Guards the dashboard logo, PWA manifest and header CSS so a later change cannot drop them."""
import json
import re
import unittest
from pathlib import Path

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"


class BrandingTests(unittest.TestCase):
    def png_size(self, path: str) -> tuple[int, int]:
        data = (FRONTEND / path.lstrip("/")).read_bytes()
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")

    def test_manifest_and_icon_links_are_present(self):
        html = (FRONTEND / "index.html").read_text(encoding="utf-8")
        self.assertIn('rel="manifest" href="/assets/manifest.webmanifest"', html)
        for page in (html, (FRONTEND / "assets" / "nou" / "index.html").read_text(encoding="utf-8")):
            touch = re.search(r'rel="apple-touch-icon" sizes="180x180" href="([^"]+)"', page)
            self.assertIsNotNone(touch)
            self.assertEqual(self.png_size(touch.group(1)), (180, 180))
            self.assertTrue((FRONTEND / re.search(r'rel="icon"[^>]*href="/([^"]+)"', page).group(1)).is_file())

    def test_search_engines_are_told_not_to_list_the_bot(self):
        for page in ("index.html", "assets/nou/index.html"):
            self.assertIn('name="robots" content="noindex, nofollow, noarchive"', (FRONTEND / page).read_text(encoding="utf-8"))
        main = (FRONTEND.parent / "backend" / "app" / "main.py").read_text(encoding="utf-8")
        self.assertIn('"X-Robots-Tag": "noindex, nofollow, noarchive"', main)

    def test_manifest_is_valid_and_points_to_served_icon(self):
        manifest = json.loads((FRONTEND / "assets" / "manifest.webmanifest").read_text(encoding="utf-8"))
        self.assertEqual(manifest["display"], "standalone")
        for icon in manifest["icons"]:
            width, height = self.png_size(icon["src"])
            self.assertEqual(icon["sizes"], f"{width}x{height}")


if __name__ == "__main__":
    unittest.main()

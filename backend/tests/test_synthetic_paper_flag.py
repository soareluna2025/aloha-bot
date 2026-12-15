from __future__ import annotations

import os
import subprocess
import sys
import unittest


class SyntheticPaperFeatureFlagTests(unittest.TestCase):
    def _run_import_check(self, enabled: str) -> None:
        env = os.environ.copy()
        env["ALOHABOT_SYNTHETIC_PAPER_ENABLED"] = enabled
        script = """
import sys
from backend.app import main
assert main.SYNTHETIC_PAPER_ENABLED is EXPECTED
if EXPECTED:
    assert main.SYNTHETIC_PAPER is not None
    assert "backend.app.synthetic_paper" in sys.modules
    paths = {getattr(route, "path", "") for route in main.app.routes}
    assert {
        "/api/v1/synthetic-paper/status",
        "/api/v1/synthetic-paper/start",
        "/api/v1/synthetic-paper/stop",
    }.issubset(paths)
else:
    assert main.SYNTHETIC_PAPER is None
    assert "backend.app.synthetic_paper" not in sys.modules
    paths = {getattr(route, "path", "") for route in main.app.routes}
    assert not any(path.startswith("/api/v1/synthetic-paper") for path in paths)
""".replace("EXPECTED", "True" if enabled == "1" else "False")
        result = subprocess.run(
            [sys.executable, "-c", script],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_enabled_flag_loads_module_and_registers_routes(self):
        self._run_import_check("1")

    def test_disabled_flag_skips_module_monitor_and_api_routes(self):
        self._run_import_check("0")


if __name__ == "__main__":
    unittest.main()

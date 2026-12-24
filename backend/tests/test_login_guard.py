from __future__ import annotations

import asyncio
import threading
import time
import unittest
from types import SimpleNamespace

from backend.app import login_guard
from backend.app.login_guard import CLIENT_ATTEMPTS, TOTAL_ATTEMPTS, WINDOW_SECONDS, LoginGuard


def request(peer, server="100.64.0.1", **headers):
    return SimpleNamespace(
        client=SimpleNamespace(host=peer), scope={"server": (server, 8081)},
        headers={key.replace("_", "-"): value for key, value in headers.items()})


class LoginGuardTests(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.guard = LoginGuard(clock=lambda: self.now)

    def test_client_is_refused_after_its_attempts_and_admitted_after_the_window(self):
        self.assertEqual([self.guard.begin("a") for _ in range(CLIENT_ATTEMPTS)], [0] * CLIENT_ATTEMPTS)
        self.assertEqual(self.guard.begin("a"), WINDOW_SECONDS)
        self.assertEqual(self.guard.begin("b"), 0)
        self.now += WINDOW_SECONDS - 0.5
        self.assertEqual(self.guard.begin("a"), 1)
        self.now += 0.5
        self.assertEqual(self.guard.begin("a"), 0)

    def test_success_clears_only_that_client(self):
        for _ in range(CLIENT_ATTEMPTS):
            self.guard.begin("a")
            self.guard.begin("b")
        self.guard.succeeded("a")
        self.assertEqual(self.guard.begin("a"), 0)
        self.assertGreater(self.guard.begin("b"), 0)

    def test_many_addresses_share_one_total_limit(self):
        admitted = sum(self.guard.begin(f"client-{n}") == 0 for n in range(TOTAL_ATTEMPTS * 3))
        self.assertEqual(admitted, TOTAL_ATTEMPTS)
        self.assertLessEqual(len(self.guard._attempts), TOTAL_ATTEMPTS)

    def test_forwarded_address_counts_only_from_this_server(self):
        address = login_guard.client_address
        self.assertEqual(address(request("100.64.0.1", x_forwarded_for="1.1.1.1, 9.9.9.9")), "9.9.9.9")
        self.assertEqual(address(request("127.0.0.1", x_real_ip="9.9.9.9")), "9.9.9.9")
        self.assertEqual(address(request("100.64.0.1")), "100.64.0.1")
        self.assertEqual(address(request("8.8.8.8", x_forwarded_for="1.1.1.1")), "8.8.8.8")

    def test_password_check_does_not_block_the_loop_and_runs_one_at_a_time(self):
        active, peak, threads = 0, 0, set()

        def slow(_password):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            threads.add(threading.get_ident())
            time.sleep(0.05)
            active -= 1
            return False

        async def scenario():
            checks = asyncio.gather(*(login_guard.verify(slow, "x") for _ in range(5)))
            ticks = 0
            while not checks.done():
                await asyncio.sleep(0.005)
                ticks += 1
            return await checks, ticks

        results, ticks = asyncio.run(scenario())
        self.assertEqual(results, [False] * 5)
        self.assertEqual(peak, 1)
        self.assertNotIn(threading.get_ident(), threads)
        self.assertGreater(ticks, 10)

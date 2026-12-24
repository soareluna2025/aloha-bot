"""Limits dashboard password attempts and keeps the slow password hash off the event loop."""
from __future__ import annotations

import asyncio
import math
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

WINDOW_SECONDS = 15 * 60
CLIENT_ATTEMPTS = 5
# Backstop for guesses spread over many addresses (or a forged forwarding header).
TOTAL_ATTEMPTS = 50

# One hash at a time, on its own thread: guesses can use neither every core nor the
# default thread pool that the bot itself works with.
_HASH_THREAD = ThreadPoolExecutor(max_workers=1, thread_name_prefix="password-hash")


class LoginGuard:
    """Counts attempts in memory; a service restart clears them."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._attempts: deque[tuple[float, str]] = deque()

    def begin(self, client: str) -> int:
        """Record one attempt and return 0, or return the seconds to wait when it is refused.

        Attempts count from the start, so parallel guesses cannot slip past the limit.
        """
        now = self._clock()
        while self._attempts and now - self._attempts[0][0] >= WINDOW_SECONDS:
            self._attempts.popleft()
        own = [when for when, who in self._attempts if who == client]
        if len(own) >= CLIENT_ATTEMPTS:
            oldest = own[0]
        elif len(self._attempts) >= TOTAL_ATTEMPTS:
            oldest = self._attempts[0][0]
        else:
            self._attempts.append((now, client))
            return 0
        return max(1, math.ceil(oldest + WINDOW_SECONDS - now))

    def succeeded(self, client: str) -> None:
        self._attempts = deque(item for item in self._attempts if item[1] != client)


def client_address(request: Any) -> str:
    """The visitor's address; the forwarding header counts only when this server's Nginx sent it."""
    peer = str(request.client.host) if request.client else ""
    own = str((request.scope.get("server") or ("",))[0] or "")
    if peer in {"127.0.0.1", "::1"} or (peer and peer == own):
        # Nginx appends the address it saw, so only the last entry can be trusted.
        forwarded = request.headers.get("x-forwarded-for", "").rsplit(",", 1)[-1].strip()
        return (forwarded or request.headers.get("x-real-ip", "").strip() or peer)[:64]
    return peer


async def verify(check: Callable[[str], bool], password: str) -> bool:
    return await asyncio.get_running_loop().run_in_executor(_HASH_THREAD, check, password)

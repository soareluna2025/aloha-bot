"""Goals straight from Polymarket's public sports channel, for the matches being played.

Read-only, no key. The channel speaks only when something changes, so silence is not proof:

* the connection is asked every ``ASK_SECONDS`` whether it lives (a WebSocket ping); without an answer
  or a frame for ``ALIVE_SECONDS`` the channel counts as down;
* each match is also read once a minute from its public event, which covers what was missed.

Polymarket does not keep the score of every match. ``blocker`` therefore says:

* a goal or the final whistle seen here always stops a BUY, whatever AlohaScan says;
* while AlohaScan runs on its temporary live source (``live_source``), which reports about once a
  minute, a BUY also needs this channel alive. With the usual source (every 2 s) nothing changes.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any, Awaitable, Callable
from urllib.parse import quote

from .paper import TEMPORARY_LIVE_SOURCE, match_under_way

SCORE_SOCKET = "wss://sports-api.polymarket.com/ws"
EVENT_URL = "https://gamma-api.polymarket.com/events/slug/"
ALIVE_SECONDS = 12.0
# Quiet minutes are normal (up to 30 s seen on 31.12.2026), so the connection itself is asked whether it lives.
ASK_SECONDS = 5.0
EVENT_SECONDS = 60.0
STEP_SECONDS = 1.0
RECONNECT_DELAYS = (1.0, 2.0, 5.0, 10.0, 30.0)
_SCORE = re.compile(r"\s*(\d{1,2})\s*-\s*(\d{1,2})\s*")

LOGGER = logging.getLogger("uvicorn.error")


def total_goals(score: Any) -> int | None:
    found = _SCORE.fullmatch(score) if isinstance(score, str) else None
    return int(found[1]) + int(found[2]) if found else None


async def _read_event(slug: str) -> dict[str, Any]:
    import httpx

    async with httpx.AsyncClient(timeout=8.0) as client:
        response = await client.get(EVENT_URL + quote(slug, safe=""))
        response.raise_for_status()
        return response.json()


def _open_socket() -> Any:
    import websockets

    return websockets.connect(SCORE_SOCKET, ping_interval=None, open_timeout=10, close_timeout=2)


class ScoreFeed:
    def __init__(
        self, matches: Callable[[], list[dict[str, Any]]], *,
        connect: Callable[[], Any] = _open_socket,
        read_event: Callable[[str], Awaitable[dict[str, Any]]] = _read_event,
        clock: Callable[[], float] = time.monotonic,
        on_goal: Callable[[], None] | None = None,
    ) -> None:
        self.on_goal = on_goal  # called at once when a followed match is no longer 0-0 or has ended
        self._matches, self._connect, self._read_event, self._clock = matches, connect, read_event, clock
        self._slugs: set[str] = set()
        self._state: dict[str, dict[str, Any]] = {}
        self._changed: dict[str, float] = {}
        self._asked: dict[str, float] = {}
        self._heard: float | None = None

    # ------------------------------------------------------------------ what the worker asks
    def alive(self) -> bool:
        return self._heard is not None and self._clock() - self._heard <= ALIVE_SECONDS

    def blocker(self, match: dict[str, Any]) -> str | None:
        """Why this match cannot be bought now, as far as Polymarket's score is concerned."""
        state = self._state.get(str(match.get("polymarket_slug") or ""))
        if state is not None and (state["ended"] or (state["goals"] or 0) > 0):
            return "score_not_0_0"
        if match.get("live_source") == TEMPORARY_LIVE_SOURCE and not self.alive():
            return "score_channel_down"
        return None

    # ------------------------------------------------------------------ input
    def apply(self, slug: str, data: dict[str, Any], *, live: bool) -> None:
        if slug not in self._slugs:
            return
        state = self._state.setdefault(slug, {"goals": None, "ended": False})
        blocked = state["ended"] or (state["goals"] or 0) > 0
        goals = total_goals(data.get("score"))
        if goals is not None:
            if goals != state["goals"]:
                LOGGER.info("Polymarket score %s: %s", slug, data.get("score"))
            state["goals"] = goals
        if data.get("ended") is True:
            state["ended"] = True
        elif data.get("live") is True:
            state["ended"] = False
        if live:
            self._changed[slug] = self._clock()
        if not blocked and (state["ended"] or (state["goals"] or 0) > 0) and self.on_goal is not None:
            self.on_goal()

    def on_frame(self, frame: Any) -> str | None:
        """One text frame; returns what has to be sent back."""
        self._heard = self._clock()
        text = frame.decode("utf-8", "replace") if isinstance(frame, (bytes, bytearray)) else str(frame)
        if text.strip().lower() == "ping":
            return "pong"
        try:
            data = json.loads(text)
        except ValueError:
            return None
        if isinstance(data, dict) and isinstance(data.get("slug"), str):
            self.apply(data["slug"], data, live=True)
        return None

    def refresh_slugs(self) -> None:
        self._slugs = {str(item["polymarket_slug"]) for item in self._matches()
                       if item.get("polymarket_slug") and match_under_way(item)}
        for store in (self._state, self._changed, self._asked):
            for slug in [key for key in store if key not in self._slugs]:
                del store[slug]

    async def read_events(self) -> None:
        now = self._clock()
        due = [slug for slug in sorted(self._slugs)
               if now - self._asked.get(slug, float("-inf")) >= EVENT_SECONDS][:5]

        async def one(slug: str) -> None:
            self._asked[slug] = asked = self._clock()
            try:
                data = await self._read_event(slug)
            except Exception as exc:  # next minute again; the channel stays the first source
                LOGGER.debug("Polymarket event %s not read: %s", slug, type(exc).__name__)
                return
            # The channel spoke while this answer was on its way: what it said is newer.
            if isinstance(data, dict) and self._changed.get(slug, float("-inf")) <= asked:
                self.apply(slug, data, live=False)

        await asyncio.gather(*(one(slug) for slug in due))

    # ------------------------------------------------------------------ loops
    async def run(self) -> None:
        await asyncio.gather(self._listen(), self._follow())

    async def _follow(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self.refresh_slugs)
                await self.read_events()
            except Exception:
                LOGGER.exception("Polymarket score follow-up failed")
            await asyncio.sleep(STEP_SECONDS)

    async def _read(self, socket: Any) -> None:
        while self._slugs:
            answer = self.on_frame(await socket.recv())
            if answer is not None:
                await socket.send(answer)

    async def _ask(self, socket: Any) -> None:
        """Ask every few seconds whether the connection lives; TimeoutError once it stopped answering."""
        while self._slugs:
            answered = await socket.ping()
            try:
                await asyncio.wait_for(answered, timeout=ALIVE_SECONDS - ASK_SECONDS)
                self._heard = self._clock()
            except asyncio.TimeoutError:
                if not self.alive():
                    raise
            await asyncio.sleep(ASK_SECONDS)

    async def _listen(self) -> None:
        failures = 0
        while True:
            if not self._slugs:  # nobody is playing: no connection needed
                await asyncio.sleep(STEP_SECONDS)
                continue
            try:
                async with self._connect() as socket:
                    LOGGER.info("Polymarket score channel connected")
                    # The first of the two to end (or to fail) ends the connection.
                    tasks = [asyncio.create_task(self._read(socket)), asyncio.create_task(self._ask(socket))]
                    try:
                        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                        if self._heard is not None:
                            failures = 0
                        for task in done:
                            task.result()
                    finally:
                        for task in tasks:
                            task.cancel()
                        await asyncio.gather(*tasks, return_exceptions=True)
            except Exception as exc:
                LOGGER.warning("Polymarket score channel lost: %s", type(exc).__name__)
                await asyncio.sleep(RECONNECT_DELAYS[min(failures, len(RECONNECT_DELAYS) - 1)])
                failures += 1
            self._heard = None

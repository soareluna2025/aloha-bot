from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

from .db import LiveEngineStopped

STOP_MESSAGE = "STOP: botul este oprit imediat. Nicio operațiune nouă nu mai pornește până la START."
START_MESSAGE = "LIVE pornit după sincronizarea portofelului, reconciliere și verificările read-only."


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class LiveStartRefused(Exception):
    """START was refused before the engine was armed. The engine stays stopped."""

    def __init__(self, status_code: int, code: str, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.extra = extra


class LiveControl:
    """START / STOP for the LIVE engine.

    STOP is synchronous and takes no lock: it flips the in-memory halt signal, then performs
    one short DB write that advances the engine epoch. It never awaits the active cycle,
    SDK calls, signing, network requests or Polymarket orders.

    START is the only way back to running. It walks the required sequence and persists
    ``running`` with a conditional UPDATE keyed on the epoch it started from, so a START
    that is late (or that lost a race with STOP) cannot reactivate the engine.
    """

    def __init__(self, database: Any, engine: Any) -> None:
        self.database = database
        self.engine = engine
        self._starts_in_flight = 0

    @property
    def start_in_progress(self) -> bool:
        return self._starts_in_flight > 0

    # ------------------------------------------------------------------ STOP
    def stop(self) -> dict[str, Any]:
        start_cancelled = self.start_in_progress
        self.engine.request_stop()  # 1) in-memory, instant: no operation may begin after this
        result = self.database.request_live_stop(_iso_now(), STOP_MESSAGE)  # 2) one short write
        previous_state = str(result["previous_state"])
        return {
            "state": "stopped",
            "message": STOP_MESSAGE,
            "previous_state": previous_state,
            "epoch": int(result["epoch"]),
            "was_active": previous_state != "stopped" or start_cancelled,
            "start_cancelled": start_cancelled,
        }

    # ------------------------------------------------------------------ START
    async def start(
        self,
        *,
        wallet_sync: Callable[[], Awaitable[Any]],
        readiness: Callable[[], tuple[bool, list[str]]],
    ) -> dict[str, Any]:
        # 1) the engine must currently be stopped
        control = self.database.live_engine_control()
        if not control["initialized"]:
            raise LiveStartRefused(
                503, "live_engine_control_missing",
                "Starea de siguranță LIVE nu este inițializată.",
            )
        if control["state"] != "stopped":
            raise LiveStartRefused(409, "bot_not_stopped", "Botul nu este în starea stopped.")

        start_epoch = int(control["epoch"])
        start_generation = self.engine.stop_generation

        def guard() -> None:
            if self.engine.stop_generation != start_generation:
                raise LiveEngineStopped("START cancelled: STOP was requested while starting")

        self._starts_in_flight += 1
        try:
            guard()
            await wallet_sync()  # 2) wallet sync (public account snapshot)
            guard()
            account_ready, blockers = readiness()
            if not account_ready:
                raise LiveStartRefused(
                    409, "polymarket_account_not_ready",
                    "START refuzat: contul Polymarket nu este complet conectat și autorizat.",
                    blockers=blockers,
                )
            wallet_state = await self.engine.sync_wallet_state(guard)  # 3) positions + open orders
            reconciliation = await self.engine.reconcile_for_start(guard)  # 4) uncertain operations
            guard()
            preflight = await self.engine.preflight()  # 5) safety checks / preflight
            guard()  # 6) no STOP in the meantime

            # 7) + 8) have no await between them, so no STOP can interleave. The conditional
            # UPDATE inside commit_live_start is the authority: it fails if STOP (or another
            # START) advanced the epoch since this START began.
            detail = {"preflight": preflight, "wallet": wallet_state,
                      "reconciliation": reconciliation}
            new_epoch = self.database.commit_live_start(
                start_epoch, _iso_now(), START_MESSAGE, detail,
            )
            if new_epoch is None:
                raise LiveEngineStopped("START cancelled: engine state changed before running was persisted")
            self.engine.wake()
            return {
                "state": "running", "message": START_MESSAGE, "epoch": new_epoch,
                "preflight": preflight, "wallet": wallet_state,
                "reconciliation": reconciliation,
            }
        finally:
            self._starts_in_flight -= 1

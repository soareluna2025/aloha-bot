from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Callable

from .live_engine import reconcile_persisted_order, submit_persisted_order
from .live_trading import (
    build_fak_buy_arguments,
    build_fak_sell_arguments,
    collateral_usdc_from_base_units,
    plan_live_entry,
)
from .match_eligibility import within_selection_window
from .polymarket_deposit_wallet import (
    PolymarketDepositWalletSDK,
    fetch_geoblock_state,
)

LOGGER = logging.getLogger(__name__)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _field(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, dict):
        return value.get(name, default)
    return getattr(value, name, default)


def _balance_data(value: Any) -> dict[str, Any]:
    if hasattr(value, "model_dump"):
        data = value.model_dump(mode="json", by_alias=True)
        return data if isinstance(data, dict) else {}
    return value if isinstance(value, dict) else {}


def _order_id(value: Any) -> str:
    return str(_field(value, "id", "") or "")


def _match_name(match: dict[str, Any]) -> str:
    home = match.get("home_team") or match.get("home") or {}
    away = match.get("away_team") or match.get("away") or {}
    if not isinstance(home, dict):
        home = {"name": home}
    if not isinstance(away, dict):
        away = {"name": away}
    return f"{home.get('name') or 'Home'} vs {away.get('name') or 'Away'}"


class LiveTradingPreflightError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class LiveTradingEngine:
    """Single-position LIVE worker. All external writes pass through durable intents."""

    def __init__(
        self,
        database: Any,
        market_service: Any,
        telegram: Any,
        *,
        sdk_factory: Callable[[], Any] | None = None,
        geoblock_checker: Callable[[], Any] | None = None,
        sleep: Callable[[float], Any] = asyncio.sleep,
    ) -> None:
        self.database = database
        self.market_service = market_service
        self.telegram = telegram
        self.sdk_factory = sdk_factory or PolymarketDepositWalletSDK.connect_from_server_credentials
        self.geoblock_checker = geoblock_checker or fetch_geoblock_state
        self.sleep = sleep
        self._sdk: Any | None = None
        self._stop = asyncio.Event()
        self._last_geoblock_check: datetime | None = None
        self._resolution_checked_at: dict[str, datetime] = {}
        self._last_entry_scan_at: datetime | None = None
        self._last_queue_alert_check: datetime | None = None
        self._trading_allowed = False
        self._geoblock_allowed = False
        self._last_gate_blocker: str | None = None
        self._startup_recovery_done = False
        # Serialize the final BUY submission boundary against an explicit STOP request.
        self._entry_lock = asyncio.Lock()
        self._last_stop_cancel_at: datetime | None = None

    def _bot_state(self) -> str:
        with self.database.connection() as conn:
            row = conn.execute("SELECT state FROM live_engine_control WHERE id=1").fetchone()
        return str(row["state"]) if row else "stopped"

    def _set_bot_state(self, state: str, message: str, now_utc: str) -> None:
        with self.database.connection() as conn:
            conn.execute(
                "UPDATE live_engine_control SET state=?,message=?,updated_at_utc=? WHERE id=1",
                (state, message, now_utc),
            )

    async def request_stop(self, now_utc: str) -> dict[str, Any]:
        """Serialize STOP with final BUY submission so no BUY starts after STOP returns."""
        async with self._entry_lock:
            with self.database.connection() as conn:
                current = conn.execute("SELECT state FROM live_engine_control WHERE id=1").fetchone()
                current_state = str(current["state"]) if current else "stopped"
                if current_state not in {"running", "stopping"}:
                    return {"ok": False, "code": "bot_not_running", "state": current_state}
                open_position = conn.execute(
                    """SELECT 1 FROM positions p
                       JOIN live_position_metadata pm ON pm.position_id=p.id
                       WHERE p.status IN ('pending_entry','open','partially_filled','closing')
                       LIMIT 1"""
                ).fetchone()
                pending_order = conn.execute(
                    """SELECT 1 FROM orders o JOIN live_order_metadata m ON m.order_id=o.id
                       WHERE m.reconcile_status IN ('pending','reconciliation_required')
                          OR o.status IN ('pending_submit','submitting','submitted','submission_unknown','partially_filled')
                       LIMIT 1"""
                ).fetchone()
                next_state = "stopping" if open_position or pending_order else "stopped"
                if open_position:
                    message = "STOP solicitat: poziția LIVE existentă este gestionată până la închidere."
                elif pending_order:
                    message = "STOP solicitat: ordinele LIVE proprii sunt anulate/reconciliate înainte de oprire."
                else:
                    message = "Botul este oprit."
                conn.execute(
                    "UPDATE live_engine_control SET state=?,message=?,updated_at_utc=? WHERE id=1",
                    (next_state, message, now_utc),
                )
            return {"ok": True, "state": next_state, "message": message}

    async def _connect_sdk(self) -> Any:
        if self._sdk is None:
            self._sdk = await self.sdk_factory()
        return self._sdk

    async def _close_sdk(self) -> None:
        sdk, self._sdk = self._sdk, None
        if sdk is not None:
            try:
                await sdk.close()
            except Exception:
                LOGGER.exception("Could not close LIVE Deposit Wallet SDK")

    def _has_untracked_wallet_positions(self, wallet_positions: list[Any]) -> bool:
        expected: dict[tuple[str, str], Decimal] = {}
        for item in self.database.live_open_positions():
            try:
                shares = Decimal(str(item.get("filled_shares") or "0"))
            except Exception as exc:
                raise ValueError("Persisted LIVE position size is invalid.") from exc
            if not shares.is_finite() or shares < 0:
                raise ValueError("Persisted LIVE position size is invalid.")
            if shares > 0:
                identity = (
                    str(item.get("condition_id") or ""),
                    str(item.get("asset_id") or ""),
                )
                expected[identity] = expected.get(identity, Decimal("0")) + shares

        observed: dict[tuple[str, str], Decimal] = {}
        for item in wallet_positions:
            try:
                size = Decimal(str(_field(item, "current_size", "0") or "0"))
            except Exception as exc:
                raise ValueError("Deposit Wallet returned an invalid position size.") from exc
            if not size.is_finite() or size < 0:
                raise ValueError("Deposit Wallet returned an invalid position size.")
            if size > 0:
                identity = (
                    str(_field(item, "condition_id", "") or ""),
                    str(_field(item, "asset_id", "") or ""),
                )
                observed[identity] = observed.get(identity, Decimal("0")) + size

        tolerance = Decimal("0.000001")
        if set(observed) != set(expected):
            return True
        return any(abs(observed[key] - expected[key]) > tolerance for key in expected)

    async def _verify_read_only_preflight(self, sdk: Any) -> dict[str, Any]:
        geoblock = await self.geoblock_checker()
        if (
            not isinstance(geoblock, dict)
            or geoblock.get("blocked") is not False
            or not str(geoblock.get("ip") or "").strip()
        ):
            raise LiveTradingPreflightError(
                "polymarket_geoblock_unverified",
                "Polymarket server-IP geoblock check is blocked or unverified.",
            )
        closed_only = await sdk.get_closed_only_mode()
        if closed_only is not False:
            raise LiveTradingPreflightError(
                "polymarket_closed_only_mode_unverified",
                "Polymarket closed-only mode could not be confirmed disabled.",
            )
        approvals = await sdk.get_trading_approvals_state()
        fully_approved = (
            approvals.get("is_fully_approved") is True
            if isinstance(approvals, dict)
            else getattr(approvals, "is_fully_approved", False) is True
        )
        if not fully_approved:
            raise LiveTradingPreflightError(
                "polymarket_trading_approvals_missing",
                "Required Polymarket trading approvals are not confirmed. No approval was submitted.",
            )
        balance = _balance_data(await sdk.get_collateral_balance_allowance())
        available = collateral_usdc_from_base_units(balance.get("balance"))
        live_work_pending = bool(
            self.database.live_open_positions()
            or self.database.live_orders_requiring_reconciliation()
        )
        settings = self.database.get_bot_settings()
        if not live_work_pending and available <= 0:
            raise LiveTradingPreflightError(
                "polymarket_collateral_empty",
                "Deposit Wallet has no available USDC collateral for a new LIVE entry.",
            )
        if (
            not live_work_pending
            and settings.get("stake_mode") == "fixed"
            and available < Decimal(str(settings.get("stake_amount_usdc") or "0"))
        ):
            raise LiveTradingPreflightError(
                "polymarket_fixed_stake_unfunded",
                "Available collateral is below the saved fixed stake; the stake will not be reduced.",
            )
        open_orders = await sdk.list_wallet_open_orders_all()
        known = {
            str(item.get("exchange_order_id") or "")
            for item in self.database.live_orders_requiring_reconciliation()
            if str(item.get("exchange_order_id") or "").strip()
        }
        unknown_open = [
            item for item in open_orders
            if not _order_id(item).strip() or _order_id(item) not in known
        ]
        if unknown_open:
            raise LiveTradingPreflightError(
                "polymarket_untracked_open_orders",
                "Deposit Wallet has open orders not owned by the LIVE engine; reconcile them first.",
            )
        wallet_positions = await sdk.list_positions_all()
        try:
            untracked_positions = self._has_untracked_wallet_positions(wallet_positions)
        except ValueError as exc:
            raise LiveTradingPreflightError(
                "polymarket_position_state_invalid", str(exc),
            ) from exc
        if untracked_positions:
            raise LiveTradingPreflightError(
                "polymarket_untracked_positions",
                "Deposit Wallet has open positions not owned by the LIVE engine.",
            )
        return {
            "server_ip": geoblock.get("ip"),
            "country": geoblock.get("country"),
            "available_usdc": str(available),
            "live_work_pending": live_work_pending,
            "entry_budget_ready": (
                available > 0
                and (
                    settings.get("stake_mode") == "unlimited"
                    or available >= Decimal(str(settings.get("stake_amount_usdc") or "0"))
                )
            ),
            "open_orders": len(open_orders),
            "approvals_confirmed": True,
            "closed_only_mode": False,
        }

    async def preflight(self) -> dict[str, Any]:
        """Read-only readiness check. It never signs, posts, approves, or redeems."""
        sdk = await self.sdk_factory()
        try:
            return await self._verify_read_only_preflight(sdk)
        finally:
            await sdk.close()

    async def _refresh_execution_gate(
        self, sdk: Any, now: datetime, *, force: bool = False,
    ) -> bool:
        if (
            not force
            and self._last_geoblock_check is not None
            and (now - self._last_geoblock_check).total_seconds() < 60
        ):
            return self._trading_allowed
        self._last_geoblock_check = now
        try:
            geoblock = await self.geoblock_checker()
            closed_only = await sdk.get_closed_only_mode()
            approvals = await sdk.get_trading_approvals_state()
            fully_approved = (
                approvals.get("is_fully_approved") is True
                if isinstance(approvals, dict)
                else getattr(approvals, "is_fully_approved", False) is True
            )
            self._geoblock_allowed = (
                isinstance(geoblock, dict)
                and geoblock.get("blocked") is False
                and bool(str(geoblock.get("ip") or "").strip())
            )
            self._trading_allowed = (
                self._geoblock_allowed
                and closed_only is False
                and fully_approved
            )
            if not self._trading_allowed:
                if not self._geoblock_allowed:
                    blocker = "server_ip_geoblock"
                elif closed_only is not False:
                    blocker = "closed_only_mode"
                else:
                    blocker = "trading_approvals_missing"
                LOGGER.error(
                    "LIVE CLOB execution gate closed: geoblock=%s closed_only=%s approvals=%s",
                    geoblock.get("blocked") if isinstance(geoblock, dict) else "unknown",
                    closed_only, fully_approved,
                )
                if blocker != self._last_gate_blocker:
                    self._enqueue_error("execution-gate", blocker)
                self._last_gate_blocker = blocker
            else:
                self._last_gate_blocker = None
        except Exception as exc:
            self._trading_allowed = False
            self._geoblock_allowed = False
            blocker = "preflight_" + type(exc).__name__
            if blocker != self._last_gate_blocker:
                self._enqueue_error("execution-gate", blocker)
            self._last_gate_blocker = blocker
            LOGGER.exception("LIVE CLOB execution preflight failed: %s", type(exc).__name__)
        return self._trading_allowed

    async def run(self) -> None:
        """Background loop. It is inert while the persisted bot state is stopped."""
        while not self._stop.is_set():
            state = self._bot_state()
            if state not in {"running", "stopping"}:
                await self._close_sdk()
                await self.sleep(1)
                continue
            try:
                sdk = await self._connect_sdk()
                if not self._startup_recovery_done:
                    self.database.recover_live_redeem_submissions(_iso(_utc_now()))
                    self._startup_recovery_done = True
                await self.run_once(sdk=sdk)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                LOGGER.exception("LIVE trading worker cycle failed: %s", type(exc).__name__)
                self._enqueue_error("worker", type(exc).__name__)
            await self.sleep(1)
        await self._close_sdk()

    async def close(self) -> None:
        self._stop.set()
        await self._close_sdk()

    async def _cancel_owned_open_orders(self, sdk: Any) -> None:
        """Cancel only exchange orders whose IDs are tracked by the LIVE ledger."""
        tracked_ids = {
            str(item.get("exchange_order_id") or "").strip()
            for item in self.database.live_orders_requiring_reconciliation()
            if str(item.get("exchange_order_id") or "").strip()
        }
        if not tracked_ids:
            return
        open_orders = await sdk.list_wallet_open_orders_all()
        cancel_ids = sorted({
            _order_id(item) for item in open_orders
            if _order_id(item) and _order_id(item) in tracked_ids
        })
        if cancel_ids:
            await sdk.cancel_wallet_orders(cancel_ids)

    async def run_once(self, *, sdk: Any | None = None) -> None:
        sdk = sdk or await self._connect_sdk()
        now = _utc_now()
        now_text = _iso(now)
        await self._refresh_execution_gate(sdk, now)
        if (
            self._last_queue_alert_check is None
            or (now - self._last_queue_alert_check).total_seconds() >= 5
        ):
            self._last_queue_alert_check = now
            try:
                self.database.maybe_enqueue_live_queue_low_notification(now_text)
            except Exception:
                LOGGER.exception("Could not evaluate the LIVE low-match Telegram warning")

        # STOP cancels only open orders owned by this engine; manual orders are untouched.
        if self._bot_state() == "stopping" and (
            self._last_stop_cancel_at is None
            or (now - self._last_stop_cancel_at).total_seconds() >= 5
        ):
            self._last_stop_cancel_at = now
            try:
                await self._cancel_owned_open_orders(sdk)
            except Exception as exc:
                LOGGER.exception("Could not cancel tracked LIVE orders during STOP")
                self._enqueue_error("stop-cancel", type(exc).__name__)

        # Reconcile every durable intent before considering another BUY.
        for order in self.database.live_orders_requiring_reconciliation():
            try:
                await reconcile_persisted_order(
                    self.database, sdk, order, reconciled_at_utc=now_text,
                )
            except Exception as exc:
                LOGGER.exception("LIVE order reconciliation failed for %s", order.get("id"))
                self._enqueue_error(str(order.get("id") or "reconcile"), type(exc).__name__)

        pending = self.database.live_orders_requiring_reconciliation()
        pending_position_ids = {str(item.get("position_id") or "") for item in pending}

        positions = self.database.live_open_positions()
        for position in positions:
            try:
                await self._manage_position(
                    sdk, position, pending_position_ids=pending_position_ids,
                    now_utc=now_text,
                )
            except Exception as exc:
                LOGGER.exception("LIVE position management failed for %s", position.get("id"))
                self._enqueue_error(str(position.get("id") or "position"), type(exc).__name__)

        state = self._bot_state()
        positions = self.database.live_open_positions()
        pending = self.database.live_orders_requiring_reconciliation()
        if state == "stopping":
            if not positions and not pending:
                self._set_bot_state("stopped", "STOP finalizat: toate pozițiile sunt închise.", now_text)
                self.telegram.enqueue(
                    f"live-stop:v1:completed:{now_text[:16]}",
                    "ALOHA-BOT — STOP finalizat. Nu mai există poziții LIVE deschise.",
                )
            return
        if state != "running" or positions or pending or not self._trading_allowed:
            return
        await self._maybe_buy(sdk, now, now_text)

    async def _maybe_buy(self, sdk: Any, now: datetime, now_text: str) -> None:
        if (
            self._last_entry_scan_at is not None
            and (now - self._last_entry_scan_at).total_seconds() < 3
        ):
            return
        self._last_entry_scan_at = now
        matches = self.database.eligible_selected_matches()
        if not matches:
            return
        wallet_orders = await sdk.list_wallet_open_orders_all()
        if wallet_orders:
            self._enqueue_error("wallet", "untracked_open_orders")
            return
        try:
            wallet_positions = await sdk.list_positions_all()
            if self._has_untracked_wallet_positions(wallet_positions):
                self._enqueue_error("wallet", "untracked_positions_or_share_mismatch")
                return
        except Exception:
            LOGGER.exception("LIVE entry blocked because wallet positions could not be verified")
            return
        balance_data = _balance_data(await sdk.get_collateral_balance_allowance())
        available = collateral_usdc_from_base_units(balance_data.get("balance"))
        settings = self.database.get_bot_settings()
        for match in matches:
            if not within_selection_window(match, now):
                continue
            source_id = str(match.get("source_match_id") or "")
            market = self.market_service.get_match_state(source_id)
            if not market or market.get("status") != "matched":
                continue
            try:
                fee_info = await self.market_service.fetch_fee_info(market)
                plan = plan_live_entry(match, market, settings, available, fee_info, now)
            except Exception as exc:
                LOGGER.warning("LIVE entry planning rejected %s: %s", source_id, type(exc).__name__)
                self._enqueue_error(source_id, "entry_plan_" + type(exc).__name__)
                continue
            if not plan.decision.eligible:
                continue
            if not await self._refresh_execution_gate(sdk, now, force=True):
                return
            arguments = build_fak_buy_arguments(plan)
            market_id = str(market.get("market_id") or "")
            condition_id = str(market.get("condition_id") or "")
            asset_id = str(market.get("yes_asset_id") or "")
            if not market_id or not condition_id or not asset_id:
                continue
            # STOP and the final BUY sign+POST sequence are mutually exclusive.
            async with self._entry_lock:
                if self._bot_state() != "running":
                    return
                intent = self.database.prepare_live_buy_intent(
                    idempotency_key=f"live-buy:v1:{source_id}:{market_id}",
                    source_match_id=source_id,
                    match_name=_match_name(match),
                    market="Over 0.5 Goals YES",
                    market_id=market_id,
                    condition_id=condition_id,
                    asset_id=asset_id,
                    match_payload=match,
                    request=arguments,
                    now_utc=now_text,
                )
                if not intent.get("created"):
                    continue
                await submit_persisted_order(
                    self.database, sdk, order_id=intent["order_id"],
                    order_arguments=arguments, side="BUY", now_utc=now_text,
                )
            return

    async def _manage_position(
        self, sdk: Any, position: dict[str, Any], *,
        pending_position_ids: set[str], now_utc: str,
    ) -> None:
        position_id = str(position["id"])
        source_id = str(position["source_match_id"])
        if position_id in pending_position_ids:
            return
        try:
            position_shares = Decimal(str(position.get("filled_shares") or "0"))
        except Exception:
            self._enqueue_error(position_id, "persisted_position_shares_invalid")
            return
        if not position_shares.is_finite() or position_shares <= 0:
            return
        current_market = self.market_service.get_match_state(source_id)
        market = dict(current_market or {})
        persisted_market_id = str(position.get("market_id") or "")
        persisted_condition_id = str(position.get("condition_id") or "")
        association_matches = (
            current_market is not None
            and str(current_market.get("market_id") or "") == persisted_market_id
            and str(current_market.get("condition_id") or "") == persisted_condition_id
        )
        market["market_id"] = persisted_market_id
        market["condition_id"] = persisted_condition_id
        if not association_matches:
            # Resolve only the persisted market; never trade a newly associated market.
            market["status"] = "association_changed"
            market["quote_valid"] = False
        checked_at = self._resolution_checked_at.get(position_id)
        if checked_at is None or (_utc_now() - checked_at).total_seconds() >= 15:
            resolution = await self.market_service.fetch_resolution(market)
            self._resolution_checked_at[position_id] = _utc_now()
        else:
            resolution = {"resolved": False, "reason": "resolution_check_throttled"}
        if resolution.get("resolved") is True:
            redeem_state = str(position.get("redeem_status") or "not_started")
            if resolution.get("outcome") == "no":
                if redeem_state == "not_started":
                    self.database.mark_live_position_lost(position_id, now_utc)
                return
            if resolution.get("outcome") == "yes" and redeem_state == "not_started":
                try:
                    geoblock = await self.geoblock_checker()
                    self._geoblock_allowed = (
                        isinstance(geoblock, dict)
                        and geoblock.get("blocked") is False
                        and bool(str(geoblock.get("ip") or "").strip())
                    )
                    self._last_geoblock_check = _utc_now()
                except Exception:
                    self._geoblock_allowed = False
                if not self._geoblock_allowed:
                    self._enqueue_error(position_id, "server_ip_geoblock_unverified")
                    return
                if self._has_untracked_wallet_positions(await sdk.list_positions_all()):
                    self._enqueue_error(position_id, "wallet_position_size_mismatch")
                    return
                identity = self.database.mark_live_redeem_started(position_id, now_utc)
                try:
                    outcome = await sdk.redeem_positions(condition_id=identity["condition_id"])
                    tx_hash = _field(outcome, "transaction_hash")
                    if not tx_hash:
                        raise RuntimeError("relayer redemption completed without a transaction hash")
                    self.database.mark_live_redeem_completed(
                        position_id, str(tx_hash), now_utc,
                    )
                except Exception as exc:
                    self.database.mark_live_redeem_unknown(
                        position_id, now_utc, type(exc).__name__,
                    )
                    self._enqueue_error(position_id, "redeem_" + type(exc).__name__)
                return
            # An ambiguous relayer result is deliberately never retried automatically.
            return

        if str(position.get("redeem_status") or "") in {"submitting", "reconciliation_required"}:
            # Never sell or submit another relayer action while redemption outcome is ambiguous.
            return

        eligibility = next(
            (item for item in self.database.live_open_matches()
             if str(item.get("source_match_id")) == source_id),
            {},
        )
        if (
            self._trading_allowed
            and str(eligibility.get("eligibility_reason") or "") == "goal_confirmed_after_grace_period"
            and position_id not in pending_position_ids
            and market.get("status") == "matched"
            and market.get("quote_valid") is True
        ):
            book = market.get("book") if isinstance(market.get("book"), dict) else {}
            try:
                best_bid = Decimal(str(book.get("best_bid")))
                shares = Decimal(str(position.get("filled_shares") or "0"))
            except Exception:
                return
            if best_bid >= Decimal("0.99") and shares > 0:
                if self._has_untracked_wallet_positions(await sdk.list_positions_all()):
                    self._enqueue_error(position_id, "wallet_position_size_mismatch")
                    return
                if not await self._refresh_execution_gate(sdk, _utc_now(), force=True):
                    return
                arguments = build_fak_sell_arguments(str(position["asset_id"]), shares)
                intent = self.database.prepare_live_sell_intent(
                    idempotency_key=f"live-sell:{position_id}:{shares}:{now_utc}",
                    position_id=position_id, request=arguments, now_utc=now_utc,
                )
                if intent.get("created"):
                    await submit_persisted_order(
                        self.database, sdk, order_id=intent["order_id"],
                        order_arguments=arguments, side="SELL", now_utc=now_utc,
                    )

    def _enqueue_error(self, identity: str, reason: str) -> None:
        stamp = _iso(_utc_now())
        event_id = f"live-error:v1:{identity}:{reason}"
        message = f"ALOHA-BOT — eroare LIVE ({reason}). Verifică jurnalul și reconcilierea ordinelor."
        self.telegram.enqueue(event_id, message)

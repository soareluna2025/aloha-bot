from __future__ import annotations

import asyncio
import json
import logging
import time
import os
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from .telegram_texts import BALANCE_TOKEN, plain, with_balance

LOGGER = logging.getLogger(__name__)

# Messages written inside a trading transaction do not wake the sender; they are noticed this fast.
IDLE_SECONDS = 0.5
BALANCE_TIMEOUT_SECONDS = 4
LIMITS = httpx.Limits(max_keepalive_connections=5, keepalive_expiry=120)  # no new TLS handshake per message


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class TelegramRequestError(RuntimeError):
    def __init__(self, message: str, status_code: int | None = None, retry_after: int | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after


class TelegramService:
    """Optional Telegram Bot API delivery backed by the SQLite transactional outbox."""

    def __init__(self, database: Any) -> None:
        self.database = database
        self.client = httpx.AsyncClient(
            timeout=httpx.Timeout(12.0, connect=5.0), limits=LIMITS,
            headers={"User-Agent": "Aloha-Bot/1.0 Telegram notifications"},
        )
        self._stop = asyncio.Event()
        self.command_handler = None
        self._command_polling_healthy = False
        self._last_command_poll_monotonic: float | None = None
        self._update_callback = None
        # Optional buttons: which ones a message gets, and what a tap on one of them does.
        self.keyboard_reader = None
        self.button_handler = None
        # Optional async reader of the wallet total, used by the SELL message.
        self.balance_reader = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake = asyncio.Event()
        self._reachable = asyncio.Event()

    def set_update_callback(self, callback: Any) -> None:
        self._update_callback = callback

    def _emit_update(self) -> None:
        if self._update_callback is not None:
            try:
                asyncio.get_running_loop().create_task(self._update_callback())
            except RuntimeError:
                pass

    @property
    def authorized_user_id(self) -> str:
        value = os.getenv("TELEGRAM_AUTHORIZED_USER_ID", "").strip()
        return value if value.isdigit() else ""

    @property
    def command_control_ready(self) -> bool:
        return bool(
            self.configured and self.authorized_user_id and self._command_polling_healthy
            and self._last_command_poll_monotonic is not None
            and time.monotonic() - self._last_command_poll_monotonic < 15
        )

    @property
    def bot_token(self) -> str:
        return os.getenv("TELEGRAM_BOT_TOKEN", "").strip()

    @property
    def chat_id(self) -> str:
        return os.getenv("TELEGRAM_CHAT_ID", "").strip()

    @property
    def configured(self) -> bool:
        return bool(self.bot_token and self.chat_id)

    def initialize(self) -> None:
        if self.client.is_closed:
            self.client = httpx.AsyncClient(
                timeout=httpx.Timeout(12.0, connect=5.0), limits=LIMITS,
                headers={"User-Agent": "Aloha-Bot/1.0 Telegram notifications"},
            )
        self._stop = asyncio.Event()
        if self.database is not None:
            self.database.recover_telegram_outbox()

    async def close(self) -> None:
        self._stop.set()
        await self.client.aclose()

    def enqueue(self, event_id: str, message: str) -> bool:
        if self.database is None:
            return False
        queued = self.database.enqueue_telegram_notification(event_id, message, utc_now())
        if queued:
            self._wake_delivery()
            self._emit_update()
        return queued

    def _set_connectivity(self, status: str, detail: str) -> None:
        if self.database is None:
            return
        try:
            with self.database.connection() as conn:
                conn.execute(
                    """INSERT INTO service_checks(service,status,checked_at_utc,detail)
                       VALUES('telegram',?,?,?)
                       ON CONFLICT(service) DO UPDATE SET
                       status=excluded.status,checked_at_utc=excluded.checked_at_utc,
                       detail=excluded.detail""",
                    (status, utc_now(), detail[:240]),
                )
            self._emit_update()
        except Exception:
            LOGGER.exception("Could not update Telegram connectivity state")

    async def _request(self, method: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.bot_token:
            raise TelegramRequestError("TELEGRAM_BOT_TOKEN is not configured.")
        url = f"https://api.telegram.org/bot{self.bot_token}/{method}"
        try:
            if payload is None:
                response = await self.client.get(url)
            else:
                response = await self.client.post(url, json=payload)
        except httpx.TransportError as exc:
            raise TelegramRequestError(f"Telegram transport error: {type(exc).__name__}") from exc
        try:
            data = response.json()
        except ValueError as exc:
            raise TelegramRequestError(
                f"Telegram returned a non-JSON response (HTTP {response.status_code}).",
                response.status_code,
            ) from exc
        if response.status_code >= 400 or not isinstance(data, dict) or data.get("ok") is not True:
            parameters = data.get("parameters") if isinstance(data, dict) else {}
            retry_after = parameters.get("retry_after") if isinstance(parameters, dict) else None
            try:
                retry_after = int(retry_after) if retry_after is not None else None
            except (TypeError, ValueError):
                retry_after = None
            description = str(data.get("description") if isinstance(data, dict) else "Invalid Telegram response")
            raise TelegramRequestError(
                f"Telegram {method} failed (HTTP {response.status_code}): {description}",
                response.status_code,
                retry_after,
            )
        return data

    async def verify(self) -> None:
        if not self.configured:
            raise TelegramRequestError("TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID is not configured.")
        await self._request("getMe")
        await self._request("getChat", {"chat_id": self.chat_id})

    async def send_message(self, message: str, event_id: str | None = None,
                           keyboard: list[list[dict[str, str]]] | None = None) -> str | None:
        text = f"{message}\nRef: {event_id}" if event_id else message
        payload = {
            "chat_id": self.chat_id,
            "text": text[:4000],
            "disable_web_page_preview": True,
        }
        if keyboard:
            payload["reply_markup"] = {"inline_keyboard": keyboard}
        if "<b>" in text and "</b>" in text:
            payload["parse_mode"] = "HTML"
        try:
            result = await self._request("sendMessage", payload)
        except TelegramRequestError as exc:
            if exc.status_code != 400 or "parse_mode" not in payload:
                raise
            # Broken formatting must never cost an alert: send the same words without it.
            LOGGER.warning("Telegram refused the formatting; sending plain text: %s", exc)
            del payload["parse_mode"]
            payload["text"] = plain(text)[:4000]
            result = await self._request("sendMessage", payload)
        sent = result.get("result") if isinstance(result, dict) else None
        message_id = sent.get("message_id") if isinstance(sent, dict) else None
        return str(message_id) if message_id is not None else None

    async def _complete(self, message: str) -> str:
        """Add the current balance where the text asks for it. A failed read only drops that line."""
        if not BALANCE_TOKEN.search(message):
            return message
        balance = None
        if self.balance_reader is not None:
            try:
                balance = await asyncio.wait_for(self.balance_reader(), timeout=BALANCE_TIMEOUT_SECONDS)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                LOGGER.warning("Balance for the SELL message is unavailable: %s", type(exc).__name__)
        return with_balance(message, balance)

    def _keyboard(self, event_id: str) -> dict[str, Any]:
        """Extra arguments for send_message. A failed read only drops the buttons."""
        if self.keyboard_reader is None or not self.authorized_user_id:
            return {}
        try:
            keyboard = self.keyboard_reader(event_id)
        except Exception as exc:
            LOGGER.warning("Telegram buttons unavailable: %s", type(exc).__name__)
            return {}
        return {"keyboard": keyboard} if keyboard else {}

    async def _button(self, update_id: int, query: dict[str, Any]) -> None:
        """One tap on a button, accepted only from the authorized user in the configured chat."""
        message = query.get("message") if isinstance(query.get("message"), dict) else {}
        chat_id = str((message.get("chat") or {}).get("id") or "")
        sender_id = str((query.get("from") or {}).get("id") or "")
        data = str(query.get("data") or "")
        allowed = sender_id == self.authorized_user_id and chat_id == self.chat_id
        self._audit_command("telegram_button_received" if allowed else "telegram_button_refused",
                            {"update_id": update_id, "data": data[:64]})
        try:
            await self._request("answerCallbackQuery", {"callback_query_id": str(query.get("id") or "")})
        except TelegramRequestError as exc:
            LOGGER.warning("Telegram button answer failed: %s", exc)  # only the small clock on the button
        if not allowed or self.button_handler is None:
            return
        text, keyboard = await asyncio.to_thread(self.button_handler, data)
        try:
            await self._request("editMessageText", {
                "chat_id": self.chat_id, "message_id": message.get("message_id"), "text": text[:4000],
                "parse_mode": "HTML", "disable_web_page_preview": True,
                "reply_markup": {"inline_keyboard": keyboard or []},
            })
        except TelegramRequestError as exc:
            if "not modified" not in str(exc):  # the same button tapped twice
                await self.send_message(text, keyboard=keyboard)

    async def _wait(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self._stop.wait(), timeout=max(0.1, seconds))
        except asyncio.TimeoutError:
            pass


    def _audit_command(self, event_type: str, detail: dict[str, Any]) -> None:
        if self.database is None:
            return
        try:
            with self.database.connection() as conn:
                conn.execute(
                    "INSERT INTO audit_log(event_type,detail,created_at_utc) VALUES(?,?,?)",
                    (event_type, json.dumps(detail, sort_keys=True, separators=(",", ":")), utc_now()),
                )
        except Exception:
            LOGGER.exception("Could not audit Telegram command")

    async def poll_commands(self) -> int:
        """Poll commands only when a specific authorized Telegram user ID is configured."""
        if not self.configured or not self.authorized_user_id or self.command_handler is None:
            return 0
        offset = self.database.get_telegram_update_offset()
        data = await self._request("getUpdates", {
            "offset": offset, "timeout": 0, "allowed_updates": ["message", "callback_query"],
        })
        updates = data.get("result") if isinstance(data, dict) else None
        if not isinstance(updates, list):
            self._command_polling_healthy = False
            self._last_command_poll_monotonic = None
            raise TelegramRequestError("Telegram getUpdates returned an invalid result.")
        self._command_polling_healthy = True
        self._last_command_poll_monotonic = time.monotonic()
        processed = 0
        for update in updates:
            if not isinstance(update, dict):
                continue
            try:
                update_id = int(update["update_id"])
            except (KeyError, TypeError, ValueError):
                continue
            if isinstance(update.get("callback_query"), dict):
                # Counted first: a tap that fails is repeated by the user, never by a restart.
                self.database.set_telegram_update_offset(update_id + 1, utc_now())
                processed += 1
                try:
                    await self._button(update_id, update["callback_query"])
                except Exception as exc:
                    LOGGER.warning("Telegram button failed: %s", type(exc).__name__)
                continue
            message = update.get("message") if isinstance(update.get("message"), dict) else {}
            sender = message.get("from") if isinstance(message.get("from"), dict) else {}
            sender_id = str(sender.get("id") or "")
            command_text = str(message.get("text") or "").strip()
            chat = message.get("chat") if isinstance(message.get("chat"), dict) else {}
            chat_id = str(chat.get("id") or "")
            if command_text.startswith("/"):
                command = command_text.split(maxsplit=1)[0].split("@", 1)[0].casefold()
                if sender_id != self.authorized_user_id:
                    self._audit_command("telegram_command_refused", {
                        "update_id": update_id, "command": command, "reason": "unauthorized_user",
                    })
                else:
                    self._audit_command("telegram_command_received", {
                        "update_id": update_id, "command": command, "authorized": True,
                    })
                    try:
                        reply = await self.command_handler(command_text, sender_id, chat_id, update_id)
                    except Exception as exc:
                        self._audit_command("telegram_command_error", {
                            "update_id": update_id, "command": command, "error_type": type(exc).__name__,
                        })
                        reply = "Comanda nu a putut fi executată. Verifică logurile serverului."
                    self.database.set_telegram_update_offset(update_id + 1, utc_now())
                    processed += 1
                    if reply:
                        await self.send_message(str(reply), event_id=f"command:{update_id}")
                    continue
            self.database.set_telegram_update_offset(update_id + 1, utc_now())
            processed += 1
        return processed

    def _wake_delivery(self) -> None:
        """Send now instead of at the next look at the queue. Safe from any thread."""
        loop = self._loop
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(self._wake.set)

    async def _maintain(self) -> None:
        """Connection check and commands, beside delivery so that they never delay a message."""
        last_verified = 0.0
        loop = asyncio.get_running_loop()
        while not self._stop.is_set():
            if not self.configured:
                self._reachable.clear()
                self._set_connectivity("unknown", "Telegram credentials are not configured.")
                await self._wait(30)
                continue
            if last_verified == 0.0 or loop.time() - last_verified >= 60 or not self._reachable.is_set():
                try:
                    await self.verify()
                    self._set_connectivity("connected", "Telegram bot token and destination chat verified.")
                    last_verified = loop.time()
                    self._reachable.set()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    # Messages wait in the queue, without using up their attempts.
                    self._reachable.clear()
                    self._set_connectivity("degraded", str(exc))
                    await self._wait(15)
                    continue
            if self.authorized_user_id and self.command_handler:
                try:
                    await self.poll_commands()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self._command_polling_healthy = False
                    self._last_command_poll_monotonic = None
                    self._set_connectivity("degraded", f"Telegram command polling failed: {type(exc).__name__}")
                    LOGGER.warning("Telegram command polling failed: %s", exc)
            await self._wait(2)

    async def run(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._wake, self._reachable = asyncio.Event(), asyncio.Event()
        maintenance = asyncio.create_task(self._maintain(), name="telegram-maintenance")
        try:
            await self._deliver()
        finally:
            self._loop = None
            maintenance.cancel()
            try:
                await maintenance
            except asyncio.CancelledError:
                pass

    async def _deliver(self) -> None:
        while not self._stop.is_set():
            if not self._reachable.is_set():
                await self._wait(0.1)
                continue
            self._wake.clear()
            try:
                notifications = self.database.claim_telegram_notifications(utc_now(), limit=10)
            except Exception:
                LOGGER.exception("The Telegram queue could not be read")
                await self._wait(2)
                continue
            if not notifications:
                try:
                    await asyncio.wait_for(self._wake.wait(), timeout=IDLE_SECONDS)
                except asyncio.TimeoutError:
                    pass
                continue

            for notification in notifications:
                if self._stop.is_set():
                    break
                try:
                    message_id = await self.send_message(
                        await self._complete(notification["message"]), **self._keyboard(notification["event_id"]))
                    self.database.mark_telegram_notification_sent(
                        notification["id"], utc_now(), message_id
                    )
                    self._set_connectivity("connected", "Telegram notification delivered.")
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    attempts = int(notification["attempts"])
                    status_code = exc.status_code if isinstance(exc, TelegramRequestError) else None
                    retry_after = exc.retry_after if isinstance(exc, TelegramRequestError) else None
                    permanent = (
                        (status_code is not None and 400 <= status_code < 500 and status_code not in (408, 425, 429))
                        or attempts >= 12
                    )
                    delay = retry_after if retry_after is not None else min(300, 2 ** min(attempts, 8))
                    next_attempt = (datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat().replace("+00:00", "Z")
                    self.database.retry_telegram_notification(
                        notification["id"], next_attempt, str(exc), permanent=permanent
                    )
                    self._set_connectivity("degraded", str(exc))
                    LOGGER.warning("Telegram notification %s failed: %s", notification["event_id"], exc)
                    if not permanent and (status_code == 429 or status_code is None or status_code >= 500):
                        await self._wait(delay)
                        break

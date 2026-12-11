"""Telegram alerts and the two remote commands (ROADMAP 14).

- TelegramNotifier sends short alerts prefixed [PAPER] or [LIVE] to the one
  configured chat.
- TelegramCommands reads updates and answers only that chat, and only two
  commands:
    /status  a read-only summary (mode, kill switch, equity, positions)
    /kill    turns the kill switch on (it only reduces risk; it can never
             be turned off from Telegram: only `reset-kill-switch --confirm`)
  Everything else is ignored. Message text is untrusted data, never executed.
- HttpsTelegramTransport talks to api.telegram.org only (the host is fixed),
  over HTTPS with certificate checks, with a timeout on every request. The
  bot token is a SecretStr; it never appears in a log, error or message.

A failing transport never stops trading work: send errors are logged (without
the token) and swallowed by the caller's send_alert.
"""

from __future__ import annotations

import http.client
import json
import logging
import ssl
from collections.abc import Callable
from typing import Any, Literal, Protocol

from pydantic import SecretStr

from trading_bot.risk.engine import RiskEngine

TELEGRAM_HOST = "api.telegram.org"
MAX_MESSAGE_LENGTH = 4096
DEFAULT_TIMEOUT_SECONDS = 10.0
COMMANDS = ("/status", "/kill")

_log = logging.getLogger("trading_bot.alerts")

Mode = Literal["paper", "live"]


class TelegramError(RuntimeError):
    """A Telegram request failed. The message never contains the token."""


class TelegramTransport(Protocol):
    def send_message(self, chat_id: str, text: str) -> None: ...

    def get_updates(self, offset: int | None) -> list[dict[str, Any]]: ...


class HttpsTelegramTransport:
    """The Telegram Bot API over HTTPS to the fixed host, with a timeout."""

    def __init__(self, token: SecretStr, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> None:
        if not token.get_secret_value().strip():
            raise ValueError("a Telegram bot token is required")
        if not 0 < timeout <= 60:
            raise ValueError("timeout must be between 0 and 60 seconds")
        self._token = token
        self.timeout = timeout
        self._context = ssl.create_default_context()  # verifies certificates and host names

    def _call(self, method: str, payload: dict[str, Any]) -> Any:
        body = json.dumps(payload).encode("utf-8")
        path = f"/bot{self._token.get_secret_value()}/{method}"
        connection = http.client.HTTPSConnection(
            TELEGRAM_HOST, timeout=self.timeout, context=self._context
        )
        try:
            connection.request(
                "POST", path, body=body, headers={"Content-Type": "application/json"}
            )
            response = connection.getresponse()
            raw = response.read(1_000_000)
            status = response.status
        except (OSError, http.client.HTTPException) as error:
            raise TelegramError(f"Telegram {method} failed ({type(error).__name__})") from None
        finally:
            connection.close()
        try:
            data = json.loads(raw)
        except ValueError:
            raise TelegramError(
                f"Telegram {method} returned invalid JSON (HTTP {status})"
            ) from None
        if status != 200 or not isinstance(data, dict) or data.get("ok") is not True:
            raise TelegramError(f"Telegram {method} was refused (HTTP {status})")
        return data.get("result")

    def send_message(self, chat_id: str, text: str) -> None:
        self._call("sendMessage", {"chat_id": chat_id, "text": text})

    def get_updates(self, offset: int | None) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {"timeout": 0, "allowed_updates": ["message"]}
        if offset is not None:
            payload["offset"] = offset
        result = self._call("getUpdates", payload)
        if not isinstance(result, list):
            raise TelegramError("Telegram getUpdates returned an unexpected shape")
        return [item for item in result if isinstance(item, dict)]


def prefixed(mode: Mode, text: str) -> str:
    """[PAPER] or [LIVE] plus the text, cut to Telegram's limit."""
    if mode not in ("paper", "live"):
        raise ValueError(f"unknown mode {mode!r}")
    message = f"[{mode.upper()}] {text}"
    if len(message) > MAX_MESSAGE_LENGTH:
        message = message[: MAX_MESSAGE_LENGTH - 1] + "…"
    return message


class TelegramNotifier:
    """Sends alerts to the configured chat. Use `send` as the executor's and
    the paper loop's `alert` callable."""

    def __init__(self, transport: TelegramTransport, chat_id: SecretStr, mode: Mode) -> None:
        if not chat_id.get_secret_value().strip():
            raise ValueError("a Telegram chat id is required")
        self.transport = transport
        self._chat_id = chat_id
        self.mode = mode
        prefixed(mode, "")  # validate the mode now

    def send(self, message: str) -> None:
        self.transport.send_message(self._chat_id.get_secret_value(), prefixed(self.mode, message))


class TelegramCommands:
    """Answers /status and /kill from the configured chat only."""

    def __init__(
        self,
        transport: TelegramTransport,
        chat_id: SecretStr,
        mode: Mode,
        risk: RiskEngine,
        status: Callable[[], str],
    ) -> None:
        self.notifier = TelegramNotifier(transport, chat_id, mode)
        self.transport = transport
        self._chat_id = chat_id.get_secret_value().strip()
        self.risk = risk
        self.status = status
        self.offset: int | None = None

    def poll(self) -> list[str]:
        """Handle new updates once. Returns the commands that were acted on.
        A transport error is logged and nothing happens (fail closed)."""
        try:
            updates = self.transport.get_updates(self.offset)
        except Exception as error:  # noqa: BLE001 - never let Telegram stop the loop
            _log.error("Telegram poll failed (%s)", type(error).__name__)
            return []
        handled = []
        for update in updates:
            update_id = update.get("update_id")
            if isinstance(update_id, int) and not isinstance(update_id, bool):
                self.offset = max(self.offset or 0, update_id + 1)
            command = self._command(update)
            if command is None:
                continue
            handled.append(command)
            self._run(command)
        return handled

    def _command(self, update: dict[str, Any]) -> str | None:
        message = update.get("message")
        if not isinstance(message, dict):
            return None
        chat = message.get("chat")
        chat_id = chat.get("id") if isinstance(chat, dict) else None
        if str(chat_id) != self._chat_id:
            _log.warning("Ignored a Telegram message from an unknown chat")
            return None
        text = message.get("text")
        if not isinstance(text, str) or not text.strip():
            return None
        word = text.strip().split(maxsplit=1)[0].lower()
        word = word.split("@", 1)[0]  # "/status@MyBot" in group chats
        return word if word in COMMANDS else "unknown"

    def _run(self, command: str) -> None:
        try:
            if command == "/kill":
                self.risk.trip_kill_switch("kill switch set from Telegram")
                reply = "Kill switch is ON. No new entries; exits still run."
            elif command == "/status":
                reply = self.status()
            else:
                reply = "Only /status and /kill are available."
            self.notifier.send(reply)
        except Exception as error:  # noqa: BLE001 - logged; /kill is already on in memory
            _log.error("Telegram command %s failed (%s)", command, type(error).__name__)


def status_text(mode: Mode, risk: RiskEngine, equity: float, positions: dict[str, float]) -> str:
    """The /status reply: short, read-only, net of fees, no account ids."""
    switch = "ON (" + risk.state.kill_switch_reason + ")" if risk.kill_switch else "off"
    held = ", ".join(f"{symbol} {quantity:g}" for symbol, quantity in sorted(positions.items()))
    return "\n".join(
        [
            f"Mode: {mode}",
            f"Kill switch: {switch}",
            f"Equity: ${equity:,.2f} (net of fees)",
            f"Trades today: {risk.state.trades_today}",
            f"Open positions: {held or 'none'}",
        ]
    )


def telegram_from_settings(
    token: SecretStr | None,
    chat_id: SecretStr | None,
    mode: Mode,
    risk: RiskEngine,
    status: Callable[[], str],
    transport: TelegramTransport | None = None,
) -> tuple[TelegramNotifier, TelegramCommands] | None:
    """The notifier and command handler, or None when Telegram is not
    configured (both TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID are needed)."""
    if token is None or chat_id is None:
        return None
    link = transport or HttpsTelegramTransport(token)
    return (
        TelegramNotifier(link, chat_id, mode),
        TelegramCommands(link, chat_id, mode, risk, status),
    )

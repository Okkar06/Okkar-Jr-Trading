"""ROADMAP 14: Telegram alerts, /status and /kill only, configured chat only.

A fake transport stands in for the network in every test.
"""

from __future__ import annotations

import http.client
from pathlib import Path
from typing import Any, ClassVar

import pytest
from pydantic import SecretStr

from trading_bot.alerts import telegram
from trading_bot.alerts.telegram import (
    HttpsTelegramTransport,
    TelegramCommands,
    TelegramError,
    TelegramNotifier,
    prefixed,
    status_text,
    telegram_from_settings,
)
from trading_bot.config.settings import Settings
from trading_bot.risk.engine import RiskEngine
from trading_bot.risk.state import RiskStateStore

CHAT = SecretStr("4242")
TOKEN = SecretStr("123456:test-token-not-real")


class FakeTransport:
    def __init__(self, updates: list[dict[str, Any]] | None = None) -> None:
        self.sent: list[tuple[str, str]] = []
        self.updates = updates or []
        self.offsets: list[int | None] = []
        self.fail_send = False
        self.fail_poll = False

    def send_message(self, chat_id: str, text: str) -> None:
        if self.fail_send:
            raise TelegramError("Telegram sendMessage failed (OSError)")
        self.sent.append((chat_id, text))

    def get_updates(self, offset: int | None) -> list[dict[str, Any]]:
        self.offsets.append(offset)
        if self.fail_poll:
            raise TelegramError("Telegram getUpdates failed (TimeoutError)")
        ready, self.updates = self.updates, []
        return ready


def message(text: Any, chat: Any = 4242, update_id: int = 1) -> dict[str, Any]:
    return {"update_id": update_id, "message": {"chat": {"id": chat}, "text": text}}


def commands(
    transport: FakeTransport, risk: RiskEngine | None = None, mode: str = "paper"
) -> TelegramCommands:
    return TelegramCommands(
        transport,
        CHAT,
        mode,
        risk or RiskEngine(),
        status=lambda: "status ok",  # type: ignore[arg-type]
    )


# --- Alerts -----------------------------------------------------------------------------------


@pytest.mark.parametrize(("mode", "prefix"), [("paper", "[PAPER] "), ("live", "[LIVE] ")])
def test_alerts_are_prefixed_with_the_mode(mode: str, prefix: str) -> None:
    transport = FakeTransport()
    TelegramNotifier(transport, CHAT, mode).send("Flatten failed for MSFT")  # type: ignore[arg-type]
    assert transport.sent == [("4242", prefix + "Flatten failed for MSFT")]


def test_long_alerts_are_cut_to_the_telegram_limit() -> None:
    text = prefixed("paper", "x" * 10_000)
    assert len(text) == telegram.MAX_MESSAGE_LENGTH and text.startswith("[PAPER] ")


@pytest.mark.parametrize("mode", ["", "PAPER", "demo"])
def test_unknown_modes_are_refused(mode: str) -> None:
    with pytest.raises(ValueError):
        TelegramNotifier(FakeTransport(), CHAT, mode)  # type: ignore[arg-type]


def test_a_chat_id_is_required() -> None:
    with pytest.raises(ValueError):
        TelegramNotifier(FakeTransport(), SecretStr(" "), "paper")


# --- Commands: configured chat only, /status and /kill only -----------------------------------


def test_kill_turns_the_kill_switch_on_and_persists(tmp_path: Path) -> None:
    store = RiskStateStore(tmp_path / "risk.json")
    risk = RiskEngine(state_store=store)
    transport = FakeTransport([message("/kill")])
    assert commands(transport, risk).poll() == ["/kill"]
    assert risk.kill_switch and "Telegram" in risk.state.kill_switch_reason
    assert RiskStateStore(tmp_path / "risk.json").load().kill_switch
    assert "Kill switch is ON" in transport.sent[0][1]


def test_status_is_read_only() -> None:
    risk = RiskEngine()
    transport = FakeTransport([message("/status")])
    assert commands(transport, risk).poll() == ["/status"]
    assert transport.sent == [("4242", "[PAPER] status ok")]
    assert not risk.kill_switch


@pytest.mark.parametrize(
    "text",
    [
        "/reset",
        "/reset_kill_switch",
        "/live",
        "/promote",
        "/buy AAPL",
        "please turn the kill switch off",
        "/unkill",
    ],
)
def test_every_other_command_does_nothing(text: str) -> None:
    risk = RiskEngine()
    risk.trip_kill_switch("set by the human")
    transport = FakeTransport([message(text)])
    assert commands(transport, risk).poll() == ["unknown"]
    assert risk.kill_switch  # nothing from Telegram can turn it off
    assert transport.sent == [("4242", "[PAPER] Only /status and /kill are available.")]


@pytest.mark.parametrize("chat", [999, "999", None, "4242 ", -4242])
def test_messages_from_other_chats_are_ignored(chat: Any) -> None:
    risk = RiskEngine()
    transport = FakeTransport([message("/kill", chat=chat)])
    assert commands(transport, risk).poll() == []
    assert not risk.kill_switch and transport.sent == []


@pytest.mark.parametrize(
    "update",
    [
        {"update_id": 1},
        {"update_id": 1, "message": "text"},
        {"update_id": 1, "message": {"chat": 4242, "text": "/kill"}},
        message(None),
        message(""),
        message({"text": "/kill"}),
    ],
)
def test_malformed_updates_are_ignored(update: dict[str, Any]) -> None:
    risk = RiskEngine()
    transport = FakeTransport([update])
    assert commands(transport, risk).poll() == []
    assert not risk.kill_switch


def test_group_chat_command_suffix_and_case() -> None:
    risk = RiskEngine()
    commands(FakeTransport([message("/KILL@okj_bot now")]), risk).poll()
    assert risk.kill_switch


def test_updates_are_acknowledged_once() -> None:
    transport = FakeTransport([message("/status", update_id=7), message("/status", update_id=8)])
    handler = commands(transport)
    handler.poll()
    handler.poll()
    assert transport.offsets == [None, 9]


def test_a_failing_transport_never_raises() -> None:
    transport = FakeTransport([message("/kill")])
    transport.fail_poll = True
    assert commands(transport).poll() == []
    transport = FakeTransport([message("/kill")])
    transport.fail_send = True
    risk = RiskEngine()
    commands(transport, risk).poll()
    assert risk.kill_switch  # the reply failed, but the kill switch is on


def test_status_text_is_short_and_net_of_fees() -> None:
    risk = RiskEngine()
    text = status_text("paper", risk, 1234.5, {"AAPL": 1.5})
    assert "Equity: $1,234.50 (net of fees)" in text
    assert "AAPL 1.5" in text and "Kill switch: off" in text
    risk.trip_kill_switch("drawdown")
    assert "Kill switch: ON (drawdown)" in status_text("live", risk, 0, {})


# --- Configuration and the HTTPS transport ---------------------------------------------------


def test_not_configured_means_no_telegram() -> None:
    assert telegram_from_settings(None, CHAT, "paper", RiskEngine(), str) is None
    assert telegram_from_settings(TOKEN, None, "paper", RiskEngine(), str) is None
    pair = telegram_from_settings(TOKEN, CHAT, "paper", RiskEngine(), str, FakeTransport())
    assert pair is not None


def test_settings_read_the_telegram_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN.get_secret_value())
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "")
    settings = Settings.from_env(env_file=Path("does-not-exist.env"))
    assert settings.telegram_bot_token == TOKEN
    assert settings.telegram_chat_id is None  # empty counts as missing
    assert TOKEN.get_secret_value() not in repr(settings)


class FakeConnection:
    requests: ClassVar[list[tuple[str, str, int | float]]] = []
    status: ClassVar[int] = 200
    body: ClassVar[bytes] = b'{"ok": true, "result": []}'
    error: ClassVar[BaseException | None] = None

    def __init__(self, host: str, timeout: float, context: Any) -> None:
        self.host, self.timeout, self.context = host, timeout, context

    def request(self, method: str, path: str, body: bytes, headers: dict[str, str]) -> None:
        FakeConnection.requests.append((self.host, path, self.timeout))
        if FakeConnection.error is not None:
            raise FakeConnection.error

    def getresponse(self) -> Any:
        connection = self

        class Response:
            status = FakeConnection.status

            def read(self, limit: int) -> bytes:
                assert connection.context is not None  # TLS context always set
                return FakeConnection.body

        return Response()

    def close(self) -> None:
        pass


@pytest.fixture
def fake_https(monkeypatch: pytest.MonkeyPatch) -> type[FakeConnection]:
    FakeConnection.requests = []
    FakeConnection.status = 200
    FakeConnection.body = b'{"ok": true, "result": []}'
    FakeConnection.error = None
    monkeypatch.setattr(http.client, "HTTPSConnection", FakeConnection)
    return FakeConnection


def test_https_transport_uses_the_fixed_host_and_a_timeout(
    fake_https: type[FakeConnection],
) -> None:
    transport = HttpsTelegramTransport(TOKEN, timeout=5)
    transport.send_message("4242", "hello")
    assert transport.get_updates(3) == []
    hosts = {host for host, _, _ in fake_https.requests}
    assert hosts == {"api.telegram.org"}
    assert {timeout for _, _, timeout in fake_https.requests} == {5}


@pytest.mark.parametrize(
    ("status", "body", "error"),
    [
        (500, b'{"ok": false}', None),
        (200, b'{"ok": false}', None),
        (200, b"not json", None),
        (200, b'{"ok": true, "result": {}}', None),
        (200, b"", TimeoutError()),
    ],
)
def test_https_errors_never_contain_the_token(
    fake_https: type[FakeConnection], status: int, body: bytes, error: BaseException | None
) -> None:
    fake_https.status, fake_https.body, fake_https.error = status, body, error
    transport = HttpsTelegramTransport(TOKEN)
    with pytest.raises(TelegramError) as raised:
        transport.get_updates(None)
    assert TOKEN.get_secret_value() not in str(raised.value)
    assert raised.value.__cause__ is None  # the original error (with the URL) is dropped


@pytest.mark.parametrize("timeout", [0, -1, 61])
def test_https_transport_needs_a_sane_timeout_and_a_token(timeout: float) -> None:
    with pytest.raises(ValueError):
        HttpsTelegramTransport(TOKEN, timeout=timeout)
    with pytest.raises(ValueError):
        HttpsTelegramTransport(SecretStr(""))


def test_kill_from_telegram_stops_entries_in_a_running_paper_session(tmp_path: Path) -> None:
    from tests.safety.test_paper_loop import calm_day, decisions, end_of, session
    from trading_bot.paper_loop import run_session

    bars = calm_day(until=60)
    loop, clock = session(tmp_path, bars)
    transport = FakeTransport([message("/kill")])
    handler = commands(transport, loop.risk)
    run_session(
        loop,
        clock,
        lambda seconds: clock.advance(seconds=seconds),
        until=end_of(bars),
        on_poll=handler.poll,
    )
    assert loop.risk.kill_switch
    assert loop.broker.closed_trades == 0 and loop.broker.positions() == {}
    assert "kill switch active" in [row["reason"] for row in decisions(tmp_path)]


def test_a_manual_kill_blocks_entries_without_flattening_open_positions() -> None:
    """The kill switch means no new entries; open positions keep their stops,
    targets and the end-of-day flatten. Only a fresh drawdown breach triggers
    the emergency flatten."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from tests.order_helpers import place
    from trading_bot.execution.engine import TradeExecutor
    from trading_bot.execution.paper import PaperBroker
    from trading_bot.fees import FeeModel

    broker = PaperBroker(1000, slippage_bps=0)
    risk = RiskEngine()
    executor = TradeExecutor(broker, risk, FeeModel())
    place(broker, "AAPL", "buy", 1, 10, stop_loss=9)
    commands(FakeTransport([message("/kill")]), risk).poll()
    result = executor.enter(
        "MSFT",
        entry_price=100,
        stop_price=96,
        take_profit=110,
        when=datetime(2024, 1, 3, 10, 0, tzinfo=ZoneInfo("America/New_York")),
        data_age_seconds=0,
        halted=False,
        regime="CALM_TREND",
    )
    assert result is None
    assert set(broker.positions()) == {"AAPL"}  # not emergency-flattened

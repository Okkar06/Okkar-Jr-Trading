"""ROADMAP 19: read-only Tiger access and the account-type check.

The SDK clients are fakes here: no network, no credentials. Only the SDK's own
pure helpers (AccountUtil, enums) run for real.
"""

from __future__ import annotations

import ast
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pandas as pd
import pytest
from pydantic import SecretStr

from tests.order_helpers import approved
from trading_bot import main
from trading_bot.config.settings import ROOT, Settings
from trading_bot.data.tiger_source import TigerDataError, TigerDataSource
from trading_bot.execution.tiger import (
    TigerAccountError,
    TigerBroker,
    TigerConfigError,
    account_is_paper,
    client_config,
)

PAPER = "2" * 17  # the SDK's paper rule: all digits, at least 17 long
LIVE = "U1234567"
SECRET_ID = "tiger-id-not-real"


def settings(tmp_path: Path, **override: Any) -> Settings:
    values: dict[str, Any] = {
        "tiger_id": SecretStr(SECRET_ID),
        "tiger_paper_account": SecretStr(PAPER),
        "tiger_live_account": SecretStr(LIVE),
        "tiger_private_key_path": str(tmp_path / "outside" / "key.pem"),
    }
    values.update(override)
    return Settings(**values)


class FakeTrade:
    def __init__(self, profiles: Any = None, assets: Any = None, positions: Any = None) -> None:
        self.profiles = profiles
        self.assets = assets
        self.rows = positions
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def _answer(self, name: str, value: Any, kwargs: dict[str, Any]) -> Any:
        self.calls.append((name, kwargs))
        if isinstance(value, Exception):
            raise value
        return value

    def get_managed_accounts(self, **kwargs: Any) -> Any:
        return self._answer("get_managed_accounts", self.profiles, kwargs)

    def get_assets(self, **kwargs: Any) -> Any:
        return self._answer("get_assets", self.assets, kwargs)

    def get_positions(self, **kwargs: Any) -> Any:
        return self._answer("get_positions", self.rows, kwargs)


def profile(account: str, status: str | None = "Funded") -> SimpleNamespace:
    return SimpleNamespace(account=account, capability="CASH", status=status)


def broker(fake: FakeTrade, mode: str = "paper", account: str = PAPER) -> TigerBroker:
    return TigerBroker(trade_client=fake, account=account, mode=mode)  # type: ignore[arg-type]


# --- The account-type check -------------------------------------------------------------------


def test_the_sdk_paper_rule_is_used() -> None:
    assert account_is_paper(PAPER)
    assert not account_is_paper("2" * 16) and not account_is_paper(LIVE)


@pytest.mark.parametrize(
    ("mode", "account", "message"),
    [("paper", LIVE, "needs a Tiger paper account"), ("live", PAPER, "needs a Tiger live account")],
)
def test_the_account_type_must_match_the_mode(mode: str, account: str, message: str) -> None:
    fake = FakeTrade([profile(account)])
    with pytest.raises(TigerAccountError, match=message):
        broker(fake, mode, account).check_account()
    assert fake.calls == []  # refused before any request


@pytest.mark.parametrize("status", ["Closed", "Pending", "Rejected", "Unknown", None, "New"])
def test_inactive_accounts_are_refused(status: str | None) -> None:
    with pytest.raises(TigerAccountError, match="not active"):
        broker(FakeTrade([profile(PAPER, status)])).check_account()


@pytest.mark.parametrize("profiles", [[], None, [profile("3" * 17)]])
def test_an_account_these_credentials_dont_manage_is_refused(profiles: Any) -> None:
    with pytest.raises(TigerAccountError, match="not managed"):
        broker(FakeTrade(profiles)).check_account()


def test_sdk_errors_fail_closed_without_details() -> None:
    error = RuntimeError(f"boom {SECRET_ID} {PAPER}")
    with pytest.raises(TigerAccountError) as raised:
        broker(FakeTrade(error)).check_account()
    assert SECRET_ID not in str(raised.value) and PAPER not in str(raised.value)
    assert raised.value.__cause__ is None


def test_a_matching_active_account_passes() -> None:
    fake = FakeTrade([profile("9" * 17), profile(PAPER, "Open")])
    broker(fake).check_account()
    assert fake.calls == [("get_managed_accounts", {"account": PAPER})]


def test_connect_checks_the_account_and_live_needs_both_guards(tmp_path: Path) -> None:
    ok = TigerBroker.connect(settings(tmp_path), "paper", trade_client=FakeTrade([profile(PAPER)]))
    assert ok.mode == "paper" and ok.account_id == PAPER
    with pytest.raises(TigerAccountError):
        TigerBroker.connect(settings(tmp_path), "paper", trade_client=FakeTrade([]))
    with pytest.raises(RuntimeError, match="LIVE_TRADING"):
        TigerBroker.connect(settings(tmp_path), "live", trade_client=FakeTrade([profile(LIVE)]))
    read_only = TigerBroker.connect(
        settings(tmp_path), "live", read_only=True, trade_client=FakeTrade([profile(LIVE)])
    )
    with pytest.raises(RuntimeError, match="LIVE_TRADING"):
        read_only.require_live_guards()  # a read-only connection can never trade


# --- Credentials ------------------------------------------------------------------------------


def stub_config(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    module = ModuleType("tigeropen.tiger_open_config")
    module.get_client_config = lambda **kwargs: calls.append(kwargs) or "config"  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "tigeropen.tiger_open_config", module)
    return calls


@pytest.mark.parametrize(
    "change",
    [{"tiger_id": None}, {"tiger_private_key_path": None}, {"tiger_paper_account": None}],
)
def test_missing_credentials_are_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: dict[str, Any]
) -> None:
    calls = stub_config(monkeypatch)
    with pytest.raises(TigerConfigError) as raised:
        client_config(settings(tmp_path, **change), "paper")
    assert calls == [] and SECRET_ID not in str(raised.value)


def test_a_private_key_inside_the_repo_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = stub_config(monkeypatch)
    inside = settings(tmp_path, tiger_private_key_path=str(ROOT / "keys" / "key.pem"))
    with pytest.raises(TigerConfigError, match="outside the repository"):
        client_config(inside, "paper")
    assert calls == []


def test_the_config_uses_the_mode_account_and_a_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = stub_config(monkeypatch)
    assert client_config(settings(tmp_path), "paper") == "config"
    assert client_config(settings(tmp_path), "live") == "config"
    assert [call["account"] for call in calls] == [PAPER, LIVE]
    assert all(call["timeout"] == 15 and call["tiger_id"] == SECRET_ID for call in calls)


# --- Read-only account data -------------------------------------------------------------------


def portfolio(account: str = PAPER, **summary: Any) -> SimpleNamespace:
    values = {"net_liquidation": 1000.0, "cash": 900.0, "buying_power": 900.0, "currency": "USD"}
    values.update(summary)
    return SimpleNamespace(account=account, summary=SimpleNamespace(**values))


def test_account_summary_is_validated() -> None:
    summary = broker(FakeTrade(assets=[portfolio()])).account_summary()
    assert (summary.net_liquidation, summary.cash, summary.currency) == (1000.0, 900.0, "USD")
    for bad in ({"cash": float("inf")}, {"net_liquidation": None}, {"buying_power": True}):
        with pytest.raises(TigerAccountError, match="no usable"):
            broker(FakeTrade(assets=[portfolio(**bad)])).account_summary()
    with pytest.raises(TigerAccountError, match="no assets"):
        broker(FakeTrade(assets=[portfolio("3" * 17)])).account_summary()


def position(symbol: Any, quantity: Any) -> SimpleNamespace:
    return SimpleNamespace(contract=SimpleNamespace(symbol=symbol), quantity=quantity)


def test_positions_are_us_stocks_and_validated() -> None:
    fake = FakeTrade(positions=[position("AAPL", 2), position("MSFT", 0), position("AAPL", 1)])
    assert broker(fake).positions() == {"AAPL": 3.0}
    from tigeropen.common.consts import Market, SecurityType

    [(_, kwargs)] = fake.calls
    assert kwargs == {"account": PAPER, "sec_type": SecurityType.STK, "market": Market.US}
    for rows in ([position(None, 1)], [position("AAPL", float("nan"))]):
        with pytest.raises(TigerAccountError):
            broker(FakeTrade(positions=rows)).positions()


def test_orders_stay_disabled() -> None:
    connected = broker(FakeTrade([profile(PAPER)]))
    with pytest.raises(RuntimeError, match="disabled"):
        connected.execute(approved("AAPL", "buy", 1), 100)
    with pytest.raises(PermissionError):
        connected.execute(("AAPL", "buy", 1), 100)


def test_only_the_tiger_modules_import_tigeropen() -> None:
    # The broker-tigeropen skill: only data/tiger_*.py and the Tiger broker module.
    allowed = {
        "trading_bot/execution/tiger.py",
        "trading_bot/data/tiger_source.py",
        "trading_bot/data/tiger_news.py",
    }
    found = set()
    for path in (ROOT / "trading_bot").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            if any(name.split(".")[0] == "tigeropen" for name in names):
                found.add(path.relative_to(ROOT).as_posix())
    assert found <= allowed
    assert all(
        name == "trading_bot/execution/tiger.py" or name.startswith("trading_bot/data/tiger_")
        for name in found
    )


# --- Market data ------------------------------------------------------------------------------


class FakeQuote:
    def __init__(self, frame: Any = None, briefs: Any = None) -> None:
        self.frame, self.briefs = frame, briefs
        self.calls: list[dict[str, Any]] = []

    def get_bars(self, symbols: list[str], **kwargs: Any) -> Any:
        self.calls.append({"symbols": symbols, **kwargs})
        if isinstance(self.frame, Exception):
            raise self.frame
        return self.frame

    def get_stock_briefs(self, symbols: list[str]) -> Any:
        if isinstance(self.briefs, Exception):
            raise self.briefs
        return self.briefs


START = datetime(2024, 1, 3, 14, 30, tzinfo=UTC)  # 09:30 ET


def frame(*minutes: int, symbol: str = "AAPL", **override: Any) -> pd.DataFrame:
    rows = []
    for minute in minutes:
        stamp = START + timedelta(minutes=minute)
        row = {
            "symbol": symbol,
            "time": int(stamp.timestamp() * 1000),
            "open": 10.0,
            "high": 10.5,
            "low": 9.5,
            "close": 10.2,
            "volume": 100,
        }
        row.update(override)
        rows.append(row)
    return pd.DataFrame(rows)


def test_bars_stay_disabled_until_the_bar_time_is_verified() -> None:
    with pytest.raises(NotImplementedError, match="verified"):
        TigerDataSource(FakeQuote(frame(0))).bars(
            "AAPL", "1min", START, START + timedelta(minutes=5)
        )


def test_bars_request_unadjusted_prices_in_milliseconds() -> None:
    quote = FakeQuote(frame(0, 1, 2))
    source = TigerDataSource(quote, bar_time="open")
    bars = source.bars("AAPL", "1min", START, START + timedelta(minutes=3))
    from tigeropen.common.consts import QuoteRight

    [call] = quote.calls
    assert call["symbols"] == ["AAPL"] and call["period"] == "1min"
    assert call["right"] is QuoteRight.NR
    assert call["begin_time"] == int(START.timestamp() * 1000)
    assert [bar["timestamp"] for bar in bars] == [START + timedelta(minutes=m) for m in range(3)]
    assert all(bar["timestamp"].tzinfo is UTC for bar in bars)


def test_close_stamped_bars_are_shifted_to_their_open() -> None:
    source = TigerDataSource(FakeQuote(frame(1, 2)), bar_time="close")
    bars = source.bars("AAPL", "1min", START, START + timedelta(minutes=5))
    assert [bar["timestamp"] for bar in bars] == [START, START + timedelta(minutes=1)]


def test_bars_outside_the_window_are_dropped() -> None:
    source = TigerDataSource(FakeQuote(frame(-1, 0, 5)), bar_time="open")
    bars = source.bars("AAPL", "1min", START, START + timedelta(minutes=5))
    assert [bar["timestamp"] for bar in bars] == [START]


@pytest.mark.parametrize(
    "bad",
    [
        frame(0, low=11),  # low above close
        frame(0, close=float("nan")),
        frame(0, time="yesterday"),
        frame(0, symbol="MSFT"),
        frame(0, 0),  # duplicate time
        pd.DataFrame([{"symbol": "AAPL", "time": 1}]),  # missing prices
        RuntimeError("network"),
        "not a frame",
    ],
)
def test_bad_tiger_bars_fail_closed(bad: Any) -> None:
    source = TigerDataSource(FakeQuote(bad), bar_time="open")
    with pytest.raises((TigerDataError, ValueError)):
        source.bars("AAPL", "1min", START, START + timedelta(minutes=5))


@pytest.mark.parametrize(
    ("start", "end", "timeframe"),
    [
        (START, START, "1min"),
        (START.replace(tzinfo=None), START + timedelta(minutes=1), "1min"),
        (START, START + timedelta(days=2), "1min"),
        (START, START + timedelta(minutes=5), "2min"),
    ],
)
def test_bad_bar_requests_are_refused(start: datetime, end: datetime, timeframe: str) -> None:
    with pytest.raises(ValueError):
        TigerDataSource(FakeQuote(frame(0)), bar_time="open").bars("AAPL", timeframe, start, end)


@pytest.mark.parametrize(
    ("status", "expected"),
    [("NORMAL", False), ("HALTED", True), ("DELIST", True), ("UNKNOWN", None), ("NEW", None)],
)
def test_halt_status_maps_known_values_and_is_unknown_otherwise(
    status: str, expected: bool | None
) -> None:
    briefs = pd.DataFrame([{"symbol": "AAPL", "status": status}])
    assert TigerDataSource(FakeQuote(briefs=briefs)).halted("AAPL") is expected


def test_halt_status_is_unknown_on_errors_or_no_data() -> None:
    assert TigerDataSource(FakeQuote(briefs=RuntimeError("x"))).halted("AAPL") is None
    assert TigerDataSource(FakeQuote(briefs=pd.DataFrame())).halted("AAPL") is None
    assert TigerDataSource().halted("AAPL") is None


# --- CLI ------------------------------------------------------------------------------------


def test_cli_check_account_shows_a_masked_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeTrade([profile(PAPER)], assets=[portfolio()], positions=[position("AAPL", 1)])
    real_connect = TigerBroker.connect.__func__  # type: ignore[attr-defined]

    def connect(cls: type[TigerBroker], s: Settings, mode: str, **kwargs: Any) -> TigerBroker:
        return real_connect(cls, settings(tmp_path), mode, trade_client=fake, **kwargs)  # type: ignore[no-any-return]

    monkeypatch.setattr(TigerBroker, "connect", classmethod(connect))
    assert main.main(["check-account", "--mode", "paper"]) == 0
    out = capsys.readouterr().out
    assert PAPER not in out and "****2222" in out and '"AAPL": 1.0' in out
    fake.profiles = []
    assert main.main(["check-account"]) == 2
    assert "Refused" in capsys.readouterr().err

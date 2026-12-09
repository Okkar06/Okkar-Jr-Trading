"""Red line: fail closed on clock issues. ROADMAP 3: logic reads time only from
an injected Clock; the library-backed calendar refuses dates it doesn't cover;
time windows come from Settings. Runs on a FakeClock across a holiday and an
early close.
"""

import ast
import inspect
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from trading_bot import market
from trading_bot.clock import FakeClock, SystemClock
from trading_bot.config.settings import Settings
from trading_bot.execution.engine import TradeExecutor
from trading_bot.market import (
    CALENDAR_END,
    CALENDAR_START,
    ET,
    entry_time_allowed,
    flatten_due,
    is_trading_day,
    market_is_open,
    session_open,
)
from trading_bot.premarket.job import check_watchlist

PACKAGE = Path(__file__).parents[2] / "trading_bot"
WALL_CLOCK = {("datetime", "now"), ("datetime", "utcnow"), ("date", "today"), ("time", "time")}


# --- No wall clock in logic ---------------------------------------------------------------


def test_only_the_clock_module_reads_the_wall_clock() -> None:
    offenders = []
    for path in PACKAGE.rglob("*.py"):
        name = path.relative_to(PACKAGE).as_posix()
        if name == "clock.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and (node.func.value.id, node.func.attr) in WALL_CLOCK
            ):
                offenders.append(f"{name}:{node.lineno}")
    assert offenders == []


def test_clocks_are_timezone_aware_and_never_go_backwards() -> None:
    assert SystemClock().now().utcoffset() == timedelta(0)
    with pytest.raises(ValueError, match="timezone-aware"):
        FakeClock(datetime(2024, 1, 3, 10, 0))
    clock = FakeClock(datetime(2024, 1, 3, 10, 0, tzinfo=ET))
    with pytest.raises(ValueError, match="timezone-aware"):
        clock.set(datetime(2024, 1, 3, 11, 0))
    with pytest.raises(ValueError, match="backwards"):
        clock.advance(minutes=-1)
    assert clock.advance(minutes=5) == datetime(2024, 1, 3, 10, 5, tzinfo=ET)


# --- The calendar refuses to guess outside its range ---------------------------------------


@pytest.mark.parametrize(
    "day", [CALENDAR_START - timedelta(days=1), CALENDAR_END + timedelta(days=1)]
)
def test_dates_outside_the_calendar_range_fail_closed(day: date) -> None:
    when = datetime.combine(day, time(11), ET)
    for check in (
        lambda: is_trading_day(day),
        lambda: market_is_open(when),
        lambda: entry_time_allowed(when),
        lambda: flatten_due(when),
    ):
        with pytest.raises(ValueError, match="outside the supported market calendar"):
            check()


def test_session_open_on_a_closed_day_is_an_error() -> None:
    assert session_open(date(2024, 1, 3)) == time(9, 30)
    with pytest.raises(ValueError, match="not a trading day"):
        session_open(date(2024, 12, 25))


# --- Fake clock across a holiday and an early close -----------------------------------------


def test_fake_clock_through_thanksgiving_and_the_early_close() -> None:
    clock = FakeClock(datetime(2024, 11, 28, 10, 0, tzinfo=ET))  # Thanksgiving: closed
    while clock.now().date() == date(2024, 11, 28):
        assert not market_is_open(clock.now())
        assert not entry_time_allowed(clock.now())
        assert not flatten_due(clock.now())
        clock.advance(hours=1)

    clock.set(datetime(2024, 11, 29, 9, 30, tzinfo=ET))  # early close 13:00
    assert market_is_open(clock.now()) and not entry_time_allowed(clock.now())
    clock.advance(minutes=5)
    assert entry_time_allowed(clock.now())
    clock.set(datetime(2024, 11, 29, 12, 29, tzinfo=ET))
    assert entry_time_allowed(clock.now())
    clock.advance(minutes=1)  # 12:30: 30 minutes before the 13:00 close
    assert not entry_time_allowed(clock.now()) and not flatten_due(clock.now())
    clock.set(datetime(2024, 11, 29, 12, 49, tzinfo=ET))
    assert not flatten_due(clock.now())
    clock.advance(minutes=1)  # 12:50: 10 minutes before the early close
    assert flatten_due(clock.now())
    clock.advance(minutes=10)
    assert not market_is_open(clock.now())


def test_premarket_runs_once_per_new_york_day_on_the_fake_clock() -> None:
    calls: list[str] = []

    class FakeLLM:
        def news_check(self, symbol: str, headlines: list[str]) -> Any:
            calls.append(symbol)
            return "OK"

    cache: dict[Any, Any] = {}
    # 23:30 ET on Nov 27 is already Nov 28 in UTC; the key must be the ET date.
    clock = FakeClock(datetime(2024, 11, 28, 4, 30, tzinfo=UTC))
    check_watchlist(["AAPL"], lambda s: [], FakeLLM(), cache, clock=clock)
    check_watchlist(["AAPL"], lambda s: [], FakeLLM(), cache, clock=clock)
    assert calls == ["AAPL"]
    assert list(cache) == [(date(2024, 11, 27), "AAPL")]
    clock.advance(hours=1)  # 00:30 ET Nov 28: a new day
    check_watchlist(["AAPL"], lambda s: [], FakeLLM(), cache, clock=clock)
    assert calls == ["AAPL", "AAPL"]


# --- Time windows come from Settings --------------------------------------------------------


def test_time_window_defaults_come_from_settings() -> None:
    settings = Settings()
    entry = inspect.signature(entry_time_allowed).parameters
    assert entry["minutes_after_open"].default == settings.no_entry_minutes_after_open
    assert entry["minutes_before_close"].default == settings.no_entry_minutes_before_close
    flatten = inspect.signature(flatten_due).parameters
    assert flatten["flatten_at"].default == settings.flatten_time
    assert flatten["minutes_before_close"].default == settings.flatten_minutes_before_close
    executor_flatten = inspect.signature(TradeExecutor.flatten).parameters
    assert executor_flatten["flatten_at"].default == settings.flatten_time
    assert market.DEFAULT_FLATTEN_MINUTES_BEFORE_CLOSE == settings.flatten_minutes_before_close


@pytest.mark.parametrize("value", ["09:00", "09:30", "16:30", "not a time"])
def test_flatten_time_outside_the_session_is_rejected(value: str) -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate({"flatten_time": value})


def test_flatten_time_parses_from_the_environment_format() -> None:
    assert Settings.model_validate({"flatten_time": "15:45"}).flatten_time == time(15, 45)

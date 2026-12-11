"""ROADMAP 11: the backtester trades through the paper execution path.

Every entry goes through TradeExecutor.enter, so through the risk engine and a
signed ApprovedOrder. The regime rules, the trades-per-day limit, exact money
and the exit rule are the paper ones, not a copy.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from trading_bot.backtest import engine as backtest_engine
from trading_bot.backtest.engine import run_backtest
from trading_bot.execution.engine import TradeExecutor
from trading_bot.fees import FeeModel
from trading_bot.regime.classifier import Regime, classify, session_closes
from trading_bot.risk import approval
from trading_bot.strategies.spec_engine import StrategySpec

ET = ZoneInfo("America/New_York")


def make_spec(regimes: list[str], stop: float = 0.1, side: str = "long") -> StrategySpec:
    return StrategySpec.model_validate(
        {
            "name": "paper-path",
            "version": "1",
            "description": "test",
            "source": {"tool": "manual"},
            "timeframe": "1min",
            "universe": "default",
            "allowed_regimes": regimes,
            "indicators": [{"id": "ma", "type": "SMA", "params": {"period": 2}}],
            "entry": [{"left": "close", "operator": ">", "right": "ma"}],
            "exit": {
                "stop_loss": {"type": "percent", "value": stop},
                "take_profit": {"type": "percent", "value": 0.5},
            },
            "side": side,
        }
    )


def bar(minute: int, close: float, day: int = 3, low: float | None = None) -> dict[str, Any]:
    stamp = datetime(2024, 1, day, 9, 30, tzinfo=ET) + timedelta(minutes=minute)
    return {
        "timestamp": stamp,
        "open": close,
        "high": close + 0.05,
        "low": close - 0.05 if low is None else low,
        "close": close,
        "volume": 1000,
    }


def session(closes: list[float], day: int = 3, flat_until: int = 381) -> list[dict[str, Any]]:
    """The given closes from 09:30, then flat at the last close until 15:50."""
    bars = [bar(minute, close, day) for minute, close in enumerate(closes)]
    bars.extend(bar(minute, closes[-1], day) for minute in range(len(closes), flat_until))
    return bars


CALM = [10, 10, 10, 10, 10, 10.2]  # signal at 09:35 after a calm 2% rise
JUMPY = [10, 10.45, 10, 10, 10, 10.2]  # same signal; an earlier 4.5% jump
CRASH = [10, 9.8, 9.6, 9.45, 9.3, 9.35]  # session down 6.5%, then a tick up


def test_every_backtest_entry_goes_through_the_executor_and_an_approved_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entries: list[str] = []
    verified: list[str] = []
    real_enter = TradeExecutor.enter
    real_verify = approval.verify

    def enter(self: TradeExecutor, symbol: str, **kwargs: Any) -> Any:
        entries.append(symbol)
        return real_enter(self, symbol, **kwargs)

    def verify(order: object) -> Any:
        checked = real_verify(order)
        verified.append(checked.kind)
        return checked

    monkeypatch.setattr(TradeExecutor, "enter", enter)
    monkeypatch.setattr("trading_bot.execution.paper.verify", verify)
    report = run_backtest(make_spec(["CALM_TREND"]), session(CALM), starting_equity=1000)
    assert report.trades == 1
    assert entries == ["BACKTEST"]
    assert verified == ["entry", "exit"]


def test_backtest_module_has_no_broker_order_path_of_its_own() -> None:
    source = backtest_engine.__file__
    with open(source, encoding="utf-8") as file:
        text = file.read()
    # Orders reach the broker only through ApprovedOrders from the risk engine.
    assert "_fill(" not in text and "_sign(" not in text


def test_a_regime_the_strategy_does_not_allow_is_refused() -> None:
    report = run_backtest(make_spec(["SIDEWAYS"]), session(CALM), starting_equity=1000)
    assert report.trades == 0
    assert report.skipped_by_reason == {"CALM_TREND regime is not allowed by the strategy": 1}


def test_crash_blocks_entries_even_when_allowed_regimes_are_broad() -> None:
    spec = make_spec(["CALM_TREND", "SIDEWAYS", "JUMPY"])
    bars = session(CRASH)
    assert classify(session_closes(bars, 5)) is Regime.CRASH
    report = run_backtest(spec, bars, starting_equity=1000)
    assert report.trades == 0
    # The executor's CRASH size factor is 0, so the entry is refused before the
    # risk engine's own CRASH check (both refuse; the logged reason differs).
    assert sum(report.skipped_by_reason.values()) == 1


def test_jumpy_halves_the_position_size_as_in_paper() -> None:
    spec = make_spec(["CALM_TREND", "JUMPY"])
    calm = run_backtest(spec, session(CALM), starting_equity=1000, slippage_bps=0)
    jumpy = run_backtest(spec, session(JUMPY), starting_equity=1000, slippage_bps=0)
    calm_trade, jumpy_trade = calm.trades_detail[0], jumpy.trades_detail[0]
    assert calm_trade["regime"] == "CALM_TREND" and jumpy_trade["regime"] == "JUMPY"
    assert calm_trade["entry_price"] == jumpy_trade["entry_price"]
    assert jumpy_trade["quantity"] == pytest.approx(calm_trade["quantity"] * 0.5, abs=1e-3)


def test_trades_per_day_limit_applies() -> None:
    # A stop tight enough to be hit on the entry bar, then a new signal: many
    # chances to re-enter in one day.
    bars = []
    for minute in range(5, 300, 4):
        bars += [
            bar(minute, 10),
            bar(minute + 1, 10.1),
            bar(minute + 2, 10.1, low=9.0),
            bar(minute + 3, 10),
        ]
    report = run_backtest(
        make_spec(["CALM_TREND", "SIDEWAYS"], stop=0.01),
        bars,
        starting_equity=1000,
        max_trades_per_day=2,
    )
    assert report.trades == 2
    assert report.skipped_by_reason.get("maximum trades per day reached", 0) > 0


def test_money_is_exact_and_net_of_fees() -> None:
    spec = make_spec(["CALM_TREND", "SIDEWAYS"], stop=0.01)
    bars = []
    for day in (3, 4, 5):
        for minute in range(5, 200, 4):
            bars += [
                bar(minute, 10, day),
                bar(minute + 1, 10.1, day),
                bar(minute + 2, 10.1, day, low=9.0),
                bar(minute + 3, 10, day),
            ]
    fees = FeeModel(minimum_per_order_usd=1)
    report = run_backtest(spec, bars, starting_equity=1000, fees=fees)
    assert report.trades > 3
    assert report.final_equity == pytest.approx(
        1000 + sum(trade["net_pnl"] for trade in report.trades_detail), abs=1e-9
    )
    assert report.total_fees == pytest.approx(2 * report.trades)


def test_exit_on_the_entry_bar_uses_the_shared_rule() -> None:
    bars = session(CALM)
    bars[6] = bar(6, 10.2, low=9.0)  # entry bar trades through the 10% stop
    report = run_backtest(make_spec(["CALM_TREND"]), bars, starting_equity=1000, slippage_bps=0)
    trade = report.trades_detail[0]
    assert trade["exit_reason"] == "stop"
    assert trade["exit_time"] == trade["entry_time"]
    assert trade["exit_price"] == pytest.approx(10.2 * 0.9)


def test_a_position_left_open_at_the_end_of_a_day_closes_at_that_days_last_close() -> None:
    first = session(CALM, flat_until=120)  # data stops at 11:29, before the flatten time
    second = [bar(minute, 11, day=4) for minute in range(10)]
    report = run_backtest(
        make_spec(["CALM_TREND"]), first + second, starting_equity=1000, slippage_bps=0
    )
    trade = report.trades_detail[0]
    assert trade["exit_reason"] == "session end"
    assert trade["exit_price"] == pytest.approx(10.2)
    assert trade["exit_time"] == first[-1]["timestamp"].isoformat()


def test_short_specs_are_refused_while_the_backtester_is_long_only() -> None:
    with pytest.raises(ValueError, match="long-only"):
        run_backtest(make_spec(["CALM_TREND"], side="short"), session(CALM))


def test_a_backtest_writes_no_state_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The backtest broker and risk engine live in memory: no paper or risk
    # state file is created or touched.
    monkeypatch.chdir(tmp_path)
    run_backtest(make_spec(["CALM_TREND"]), session(CALM), starting_equity=1000)
    assert list(tmp_path.iterdir()) == []

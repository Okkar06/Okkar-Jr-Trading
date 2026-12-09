"""ROADMAP 10: look-ahead tests for every example strategy, and for the
backtester's entry decisions.

A decision at bar i may depend only on bars 0..i. Each test rewrites every bar
after a cut point with unrelated prices and checks that no decision at or
before the cut changes. The tests also require each strategy to signal at
least once, so they cannot pass vacuously.
"""

from __future__ import annotations

import random
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
import yaml

from trading_bot.backtest.engine import run_backtest
from trading_bot.strategies.base import Strategy
from trading_bot.strategies.custom.example_stub import ExampleStrategy
from trading_bot.strategies.spec_engine import SpecStrategy, StrategySpec, signals

ET = ZoneInfo("America/New_York")
SPECS = sorted((Path(__file__).parents[2] / "trading_bot/strategies/specs").glob("*.yaml"))
CUTS = (40, 97, 150, 230)


def load_example(path: Path) -> StrategySpec:
    return StrategySpec.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def market_bars(
    seed: int, days: Sequence[date] = (date(2024, 1, 2), date(2024, 1, 3))
) -> list[dict[str, Any]]:
    """5-minute bars from 08:00 to 17:55 ET (pre-market, session, after-hours),
    stored in UTC, with a gentle up-drift so the examples do signal."""
    rng = random.Random(seed)
    bars = []
    price = 100.0
    for day in days:
        for minutes in range(8 * 60, 18 * 60, 5):
            price = max(1.0, price + rng.uniform(-0.6, 0.7))
            spread = rng.uniform(0.05, 0.8)
            local = datetime(day.year, day.month, day.day, minutes // 60, minutes % 60, tzinfo=ET)
            bars.append(
                {
                    "timestamp": local.astimezone(UTC),
                    "open": price + rng.uniform(-spread, spread) / 2,
                    "high": price + spread,
                    "low": price - spread,
                    "close": price,
                    "volume": rng.randint(1, 1000),
                }
            )
    return bars


def rewrite_future(bars: list[dict[str, Any]], cut: int, seed: int) -> list[dict[str, Any]]:
    """Same timestamps; every bar after `cut` gets unrelated prices and volume."""
    rng = random.Random(seed)
    changed = [dict(bar) for bar in bars]
    for bar in changed[cut + 1 :]:
        price = rng.uniform(1, 1000)
        bar.update(
            open=price,
            high=price * 1.05,
            low=price * 0.95,
            close=price * rng.uniform(0.96, 1.04),
            volume=rng.randint(0, 10**6),
        )
    return changed


def decisions(strategy: Strategy, bars: Sequence[Mapping[str, Any]]) -> list[bool]:
    """The strategy's decision at every bar, each call given history through
    that bar only (as the loop and backtester call it)."""
    return [strategy.signal("AAPL", bars[: index + 1]) for index in range(len(bars))]


@pytest.mark.parametrize("path", SPECS, ids=lambda path: path.stem)
def test_example_spec_decisions_ignore_future_bars(path: Path) -> None:
    spec = load_example(path)
    bars = market_bars(seed=11)
    baseline = signals(spec, bars)
    assert any(baseline), f"{spec.name} never signals on the test data"
    for cut in CUTS:
        for seed in range(3):
            rewritten = signals(spec, rewrite_future(bars, cut, seed))
            assert rewritten[: cut + 1] == baseline[: cut + 1], (cut, seed)


@pytest.mark.parametrize("path", SPECS, ids=lambda path: path.stem)
def test_example_spec_as_a_strategy_matches_the_one_pass_signals(path: Path) -> None:
    spec = load_example(path)
    strategy = SpecStrategy(spec)
    assert isinstance(strategy, Strategy) and strategy.name == spec.name
    bars = market_bars(seed=5)[:150]
    assert decisions(strategy, bars) == signals(spec, bars)


def test_python_example_strategy_is_a_strategy_and_ignores_future_bars() -> None:
    strategy = ExampleStrategy()
    assert isinstance(strategy, Strategy)
    bars = market_bars(seed=3)
    baseline = decisions(strategy, bars)
    for cut in CUTS:
        assert decisions(strategy, rewrite_future(bars, cut, 0))[: cut + 1] == baseline[: cut + 1]


def test_both_example_specs_are_covered() -> None:
    assert {path.stem for path in SPECS} >= {"opening_range_breakout", "vwap_pullback"}


@pytest.mark.parametrize("path", SPECS, ids=lambda path: path.stem)
def test_backtest_enters_only_after_a_signal_on_the_previous_bar(path: Path) -> None:
    """The backtester decides at bar i and fills at bar i + 1's open, so every
    entry bar must follow a bar whose one-pass signal was True."""
    spec = load_example(path)
    bars = market_bars(seed=11, days=(date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4)))
    decided = signals(spec, bars)
    index_of = {bar["timestamp"].isoformat(): index for index, bar in enumerate(bars)}
    trades = run_backtest(spec, bars, starting_equity=10_000, slippage_bps=0).trades_detail
    assert trades, f"{spec.name} makes no backtest trade on the test data"
    for trade in trades:
        entry_index = index_of[trade["entry_time"]]
        assert decided[entry_index - 1], trade["entry_time"]
        assert trade["entry_price"] == bars[entry_index]["open"]


@pytest.mark.parametrize("path", SPECS, ids=lambda path: path.stem)
def test_backtest_entries_ignore_the_entry_bar_and_later_bars(path: Path) -> None:
    """Rewrite every bar after the cut except the next bar's open (the fill
    price). Entries up to and including the next bar may not change."""
    spec = load_example(path)
    bars = market_bars(seed=11, days=(date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4)))
    baseline = run_backtest(spec, bars, starting_equity=10_000, slippage_bps=0).trades_detail
    checked = 0
    for cut in range(60, len(bars) - 2, 7):
        changed = rewrite_future(bars, cut, cut)
        entry_bar = changed[cut + 1]
        entry_bar["open"] = bars[cut + 1]["open"]
        entry_bar["high"] = max(entry_bar["high"], entry_bar["open"])
        entry_bar["low"] = min(entry_bar["low"], entry_bar["open"])
        limit = bars[cut + 1]["timestamp"].isoformat()
        rewritten = run_backtest(
            spec, changed, starting_equity=10_000, slippage_bps=0
        ).trades_detail
        before = [(t["entry_time"], t["entry_price"]) for t in baseline if t["entry_time"] <= limit]
        after = [(t["entry_time"], t["entry_price"]) for t in rewritten if t["entry_time"] <= limit]
        assert after == before, cut
        checked += len(before)
    assert checked

"""ROADMAP 9: regime classifier, thresholds from config, session closes."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from trading_bot.config.loaders import RegimeConfig, load_regime
from trading_bot.market import ET
from trading_bot.regime.classifier import Regime, classify, session_closes

CONFIG = load_regime()


def test_config_values_are_the_original_thresholds() -> None:
    assert CONFIG == RegimeConfig(
        min_bars=2, crash_change=-0.05, jump_return=0.03, sideways_band=0.01
    )


@pytest.mark.parametrize(
    ("closes", "expected"),
    [
        ([100, 101, 102, 103, 104], Regime.CALM_TREND),  # +4%, steps ~1%
        ([100, 98, 97, 96, 96.5], Regime.CALM_TREND),  # -3.5%: falling, not a crash
        ([100, 100.4, 99.8, 100.3], Regime.SIDEWAYS),
        ([100, 103.5, 101], Regime.JUMPY),  # one 3.5% bar
        ([100, 97, 100.2], Regime.JUMPY),  # a 3% drop and back
        ([100, 98, 96, 94], Regime.CRASH),  # -6%
        ([100, 96, 90], Regime.CRASH),  # crash wins over a jumpy bar
    ],
)
def test_each_regime(closes: list[float], expected: Regime) -> None:
    assert classify(closes) is expected


def test_boundaries() -> None:
    assert classify([100, 98, 96.5, 95]) is Regime.CRASH  # exactly -5%
    assert classify([100, 98, 96.5, 95.01]) is Regime.CALM_TREND
    assert classify([100, 103]) is Regime.JUMPY  # exactly 3% in one bar
    assert classify([100, 102.99]) is Regime.CALM_TREND
    assert classify([100, 101]) is Regime.CALM_TREND  # exactly 1% is not sideways
    assert classify([100, 100.99]) is Regime.SIDEWAYS


@pytest.mark.parametrize(
    "closes",
    [
        [],
        [100],
        [100, float("nan")],
        [100, float("inf")],
        [100, 0, 100],
        [100, -1],
        [100, True],
        [100, "101"],
    ],
)
def test_unknown_when_data_is_short_or_bad(closes: list[Any]) -> None:
    assert classify(closes) is None


def test_thresholds_come_from_the_config() -> None:
    loose = RegimeConfig(min_bars=3, crash_change=-0.2, jump_return=0.5, sideways_band=0.1)
    assert classify([100, 104], loose) is None  # below min_bars
    assert classify([100, 104, 105], loose) is Regime.SIDEWAYS
    assert classify([100, 90, 85], loose) is Regime.CALM_TREND


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "regime.yaml"
    path.write_text(text, encoding="utf-8")
    return path


GOOD = "min_bars: 2\ncrash_change: -0.05\njump_return: 0.03\nsideways_band: 0.01\n"


@pytest.mark.parametrize(
    "text",
    [
        GOOD + "extra: 1\n",
        GOOD.replace("min_bars: 2\n", ""),
        GOOD.replace("min_bars: 2", "min_bars: 1"),
        GOOD.replace("-0.05", "0.05"),
        GOOD.replace("-0.05", "-1.5"),
        GOOD.replace("0.03", "0"),
        GOOD.replace("0.03", '"0.03"'),
        GOOD.replace("0.03", ".nan"),
        GOOD.replace("0.01", "-0.01"),
        GOOD.replace("0.01", "0.05"),  # sideways band as wide as a crash
    ],
)
def test_bad_config_is_rejected(tmp_path: Path, text: str) -> None:
    with pytest.raises(ValidationError):
        load_regime(write(tmp_path, text))


def bar(when: datetime, close: float) -> dict[str, Any]:
    return {"timestamp": when, "close": close}


def test_session_closes_use_the_new_york_date() -> None:
    day1 = datetime(2024, 1, 2, 15, 59, tzinfo=ET)
    day2 = datetime(2024, 1, 3, 9, 30, tzinfo=ET)
    # 19:00 New York on Jan 3 is 00:00 UTC on Jan 4: still the same session day.
    evening = datetime(2024, 1, 4, 0, 0, tzinfo=UTC)
    bars = [bar(day1, 1), bar(day2, 2), bar(day2 + timedelta(minutes=1), 3), bar(evening, 4)]
    assert session_closes(bars, 0) == [1]
    assert session_closes(bars, 1) == [2]
    assert session_closes(bars, 3) == [2, 3, 4]


def test_session_closes_fail_closed() -> None:
    with pytest.raises(IndexError):
        session_closes([], 0)
    with pytest.raises(ValueError, match="timezone-aware"):
        session_closes([bar(datetime(2024, 1, 3, 10, 0), 1)], 0)

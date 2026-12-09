"""ROADMAP 10: incremental spec indicators, New York session dates, and the
regular-session opening range."""

from __future__ import annotations

import random
import time as clock
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from trading_bot.market import market_is_open
from trading_bot.strategies.indicators import build
from trading_bot.strategies.spec_engine import (
    Indicator,
    SignalEvaluator,
    StrategySpec,
    evaluate,
    signal,
    signals,
)

ET = ZoneInfo("America/New_York")

ALL_INDICATORS = [
    {"id": "sma", "type": "SMA", "params": {"period": 5}},
    {"id": "ema", "type": "EMA", "params": {"period": 4}},
    {"id": "rsi", "type": "RSI", "params": {"period": 6}},
    {"id": "atr", "type": "ATR", "params": {"period": 7}},
    {"id": "vwap", "type": "VWAP", "params": {}},
    {"id": "vol", "type": "VOLUME_SMA", "params": {"period": 3}},
    {"id": "orh", "type": "OPENING_RANGE_HIGH", "params": {"bars": 3}},
    {"id": "orl", "type": "OPENING_RANGE_LOW", "params": {"bars": 3}},
    {"id": "pdh", "type": "PRIOR_DAY_HIGH", "params": {}},
    {"id": "pdl", "type": "PRIOR_DAY_LOW", "params": {}},
]


def spec_with(indicators: list[dict[str, Any]], entry: list[dict[str, Any]]) -> StrategySpec:
    return StrategySpec.model_validate(
        {
            "name": "test-spec",
            "version": "1",
            "description": "test",
            "source": {"tool": "manual"},
            "timeframe": "5min",
            "universe": "default",
            "allowed_regimes": ["CALM_TREND"],
            "indicators": indicators,
            "entry": entry,
            "exit": {
                "stop_loss": {"type": "percent", "value": 0.01},
                "take_profit": {"type": "r_multiple", "value": 2},
            },
            "side": "long",
        }
    )


def et_bar(day: date, hour: int, minute: int, price: float, volume: int = 100) -> dict[str, Any]:
    """A bar stamped in UTC, as the data layer stores it."""
    local = datetime(day.year, day.month, day.day, hour, minute, tzinfo=ET)
    return {
        "timestamp": local.astimezone(UTC),
        "open": price,
        "high": price + 0.5,
        "low": price - 0.5,
        "close": price,
        "volume": volume,
    }


def extended_hours_bars(seed: int = 7) -> list[dict[str, Any]]:
    """Four trading days of 5-minute bars from 07:00 to 20:55 ET: pre-market,
    the regular session and after-hours that cross UTC midnight."""
    rng = random.Random(seed)
    bars = []
    price = 100.0
    for day in (date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4), date(2024, 1, 5)):
        for minutes in range(7 * 60, 21 * 60, 5):
            price = max(1.0, price + rng.uniform(-1, 1))
            spread = rng.uniform(0.01, 1.0)
            local = datetime(day.year, day.month, day.day, minutes // 60, minutes % 60, tzinfo=ET)
            bars.append(
                {
                    "timestamp": local.astimezone(UTC),
                    "open": price + rng.uniform(-spread, spread),
                    "high": price + spread,
                    "low": price - spread,
                    "close": price,
                    "volume": rng.randint(0, 500),
                }
            )
    return bars


# --- A plain reference implementation: recomputes from the first bar at every
# step, with New York dates and a regular-session opening range. -------------


def et_day(bar: dict[str, Any]) -> date:
    stamp: datetime = bar["timestamp"]
    return stamp.astimezone(ET).date()


def reference_value(kind: str, params: dict[str, int], bars: list[dict[str, Any]]) -> float | None:
    period = params.get("period", 14)
    closes = [float(bar["close"]) for bar in bars]
    today = et_day(bars[-1])
    if kind == "SMA":
        return sum(closes[-period:]) / period if len(closes) >= period else None
    if kind == "EMA":
        if len(closes) < period:
            return None
        alpha = 2 / (period + 1)
        value = closes[0]
        for close in closes[1:]:
            value = alpha * close + (1 - alpha) * value
        return value
    if kind == "RSI":
        if len(closes) <= period:
            return None
        changes = [b - a for a, b in pairwise(closes[-period - 1 :])]
        gains = sum(max(change, 0) for change in changes) / period
        losses = sum(max(-change, 0) for change in changes) / period
        return 100.0 if losses == 0 else 100 - 100 / (1 + gains / losses)
    if kind == "ATR":
        if len(bars) < period:
            return None
        window = bars[-period:]
        ranges = []
        for index, bar in enumerate(window):
            prior = window[index - 1]["close"] if index else bar["close"]
            ranges.append(
                max(bar["high"] - bar["low"], abs(bar["high"] - prior), abs(bar["low"] - prior))
            )
        return sum(ranges) / len(ranges)
    if kind == "VOLUME_SMA":
        return (
            sum(bar["volume"] for bar in bars[-period:]) / period if len(bars) >= period else None
        )
    if kind == "VWAP":
        session = [bar for bar in bars if et_day(bar) == today]
        volume = sum(bar["volume"] for bar in session)
        weighted = sum(
            (bar["high"] + bar["low"] + bar["close"]) / 3 * bar["volume"] for bar in session
        )
        return weighted / volume if volume else None
    if kind in {"OPENING_RANGE_HIGH", "OPENING_RANGE_LOW"}:
        regular = [bar for bar in bars if et_day(bar) == today and market_is_open(bar["timestamp"])]
        opening = regular[: params.get("bars", 5)]
        if len(opening) < params.get("bars", 5):
            return None
        if kind.endswith("HIGH"):
            return max(bar["high"] for bar in opening)
        return min(bar["low"] for bar in opening)
    if kind in {"PRIOR_DAY_HIGH", "PRIOR_DAY_LOW"}:
        earlier = [bar for bar in bars if et_day(bar) < today]
        if not earlier:
            return None
        last_day = et_day(earlier[-1])
        daily = [bar for bar in earlier if et_day(bar) == last_day]
        if kind.endswith("HIGH"):
            return max(bar["high"] for bar in daily)
        return min(bar["low"] for bar in daily)
    raise AssertionError(kind)


@pytest.mark.parametrize("item", ALL_INDICATORS, ids=lambda item: item["type"])
def test_incremental_values_match_the_reference(item: dict[str, Any]) -> None:
    bars = extended_hours_bars()
    indicator = Indicator.model_validate(item)
    incremental = build(indicator)
    for index, bar in enumerate(bars):
        got = incremental.update(bar, et_day(bar))
        expected = reference_value(item["type"], item["params"], bars[: index + 1])
        if expected is None:
            assert got is None, (index, got)
        else:
            assert got == pytest.approx(expected, rel=1e-12, abs=1e-12), index


def test_signals_match_a_fresh_evaluation_at_every_bar() -> None:
    spec = spec_with(
        ALL_INDICATORS,
        [
            {"left": "close", "operator": "crosses_above", "right": "ema"},
            {"left": "rsi", "operator": "<", "right": 80},
        ],
    )
    bars = extended_hours_bars()[:500]  # two days; each step re-evaluates
    in_one_pass = signals(spec, bars)
    assert any(in_one_pass) and not all(in_one_pass)
    for index in range(len(bars)):
        assert signal(spec, bars[: index + 1]) is in_one_pass[index], index


def test_session_indicators_do_not_reset_at_utc_midnight() -> None:
    # 18:30 and 19:30 ET on Jan 2 are 23:30 and 00:30 UTC: one New York day.
    day = date(2024, 1, 2)
    bars = [
        et_bar(day, 9, 30, 10.0, 100),
        et_bar(day, 18, 30, 20.0, 100),
        et_bar(day, 19, 30, 30.0, 100),
    ]
    assert bars[1]["timestamp"].date() != bars[2]["timestamp"].date()  # UTC dates differ
    spec = spec_with(
        [
            {"id": "vwap", "type": "VWAP", "params": {}},
            {"id": "pdh", "type": "PRIOR_DAY_HIGH", "params": {}},
        ],
        [{"left": "close", "operator": ">", "right": 0}],
    )
    last = evaluate(spec, bars)[-1].values
    assert last["vwap"] == pytest.approx(20.0)  # all three bars, not just the last
    assert last["pdh"] is None  # still the first day


def test_prior_day_uses_the_previous_new_york_date() -> None:
    bars = [
        et_bar(date(2024, 1, 2), 9, 30, 10.0),
        et_bar(date(2024, 1, 2), 19, 30, 14.0),  # after hours, past UTC midnight
        et_bar(date(2024, 1, 3), 9, 30, 12.0),
    ]
    spec = spec_with(
        [
            {"id": "pdh", "type": "PRIOR_DAY_HIGH", "params": {}},
            {"id": "pdl", "type": "PRIOR_DAY_LOW", "params": {}},
        ],
        [{"left": "close", "operator": ">", "right": 0}],
    )
    values = [item.values for item in evaluate(spec, bars)]
    assert values[1] == {"pdh": None, "pdl": None}
    assert values[2] == {"pdh": 14.5, "pdl": 9.5}


def test_opening_range_ignores_pre_market_bars() -> None:
    day = date(2024, 1, 3)
    bars = [
        et_bar(day, 8, 0, 50.0),  # pre-market spike: not part of the range
        et_bar(day, 9, 25, 5.0),
        et_bar(day, 9, 30, 10.0),
        et_bar(day, 9, 31, 11.0),
        et_bar(day, 9, 32, 12.0),
    ]
    spec = spec_with(
        [
            {"id": "orh", "type": "OPENING_RANGE_HIGH", "params": {"bars": 2}},
            {"id": "orl", "type": "OPENING_RANGE_LOW", "params": {"bars": 2}},
        ],
        [{"left": "close", "operator": ">", "right": "orh"}],
    )
    results = evaluate(spec, bars)
    assert [item.values["orh"] for item in results] == [None, None, None, 11.5, 11.5]
    assert results[-1].values["orl"] == 9.5
    assert [item.signal for item in results] == [False, False, False, False, True]


def test_opening_range_on_an_early_close_day_and_a_closed_day() -> None:
    # 2024-11-29 closes at 13:00 ET: a 13:05 bar is not regular session.
    early = date(2024, 11, 29)
    spec = spec_with(
        [{"id": "orh", "type": "OPENING_RANGE_HIGH", "params": {"bars": 2}}],
        [{"left": "close", "operator": ">", "right": 0}],
    )
    bars = [et_bar(early, 12, 59, 10.0), et_bar(early, 13, 5, 20.0)]
    assert evaluate(spec, bars)[-1].values["orh"] is None
    # A holiday has no regular session, so no opening range forms.
    holiday = [et_bar(date(2024, 12, 25), 9, 30, 10.0), et_bar(date(2024, 12, 25), 9, 35, 11.0)]
    assert evaluate(spec, holiday)[-1].values["orh"] is None


def test_opening_range_resets_each_new_york_day() -> None:
    spec = spec_with(
        [{"id": "orh", "type": "OPENING_RANGE_HIGH", "params": {"bars": 1}}],
        [{"left": "close", "operator": ">", "right": 0}],
    )
    bars = [
        et_bar(date(2024, 1, 2), 9, 30, 10.0),
        et_bar(date(2024, 1, 3), 8, 0, 30.0),
        et_bar(date(2024, 1, 3), 9, 30, 20.0),
    ]
    assert [item.values["orh"] for item in evaluate(spec, bars)] == [10.5, None, 20.5]


def bad_bars(case: str) -> list[dict[str, Any]]:
    good = [et_bar(date(2024, 1, 2), 9, 30, 10.0), et_bar(date(2024, 1, 2), 9, 31, 11.0)]
    if case == "naive":
        good[1]["timestamp"] = good[1]["timestamp"].replace(tzinfo=None)
    elif case == "string time":
        good[1]["timestamp"] = good[1]["timestamp"].isoformat()
    elif case == "backwards":
        good.reverse()
    elif case == "duplicate":
        good[1]["timestamp"] = good[0]["timestamp"]
    elif case == "missing close":
        del good[1]["close"]
    elif case == "text price":
        good[1]["close"] = "11"
    elif case == "bool volume":
        good[1]["volume"] = True
    return good


@pytest.mark.parametrize(
    "case",
    [
        "naive",
        "string time",
        "backwards",
        "duplicate",
        "missing close",
        "text price",
        "bool volume",
    ],
)
def test_bad_bars_fail_closed(case: str) -> None:
    spec = spec_with(ALL_INDICATORS, [{"left": "close", "operator": ">", "right": "sma"}])
    with pytest.raises((ValueError, TypeError, KeyError)):
        evaluate(spec, bad_bars(case))


@pytest.mark.parametrize("value", [True, 5.0, "5", 0, -1])
def test_indicator_params_must_be_positive_integers(value: object) -> None:
    with pytest.raises(ValueError):
        Indicator.model_validate({"id": "sma", "type": "SMA", "params": {"period": value}})


def test_evaluator_takes_bars_one_at_a_time() -> None:
    spec = spec_with(
        [{"id": "sma", "type": "SMA", "params": {"period": 2}}],
        [{"left": "close", "operator": ">", "right": "sma"}],
    )
    evaluator = SignalEvaluator(spec)
    day = date(2024, 1, 2)
    assert evaluator.update(et_bar(day, 9, 30, 10.0)).signal is False
    assert evaluator.update(et_bar(day, 9, 31, 10.0)).signal is False
    assert evaluator.update(et_bar(day, 9, 32, 12.0)).signal is True


def test_a_long_series_is_evaluated_in_one_linear_pass() -> None:
    """60,000 bars with every indicator. Recomputing from the first bar at each
    step (the old engine) would take hours; one pass takes about a second."""
    spec = spec_with(ALL_INDICATORS, [{"left": "close", "operator": ">", "right": "vwap"}])
    start = datetime(2024, 1, 2, 14, 30, tzinfo=UTC)
    bars = [
        {
            "timestamp": start + timedelta(minutes=index),
            "open": 100.0,
            "high": 101.0,
            "low": 99.0,
            "close": 100.0 + (index % 7) - 3,
            "volume": 100,
        }
        for index in range(60_000)
    ]
    began = clock.perf_counter()
    result = signals(spec, bars)
    assert len(result) == len(bars)
    assert clock.perf_counter() - began < 30

"""Entry levels for a spec signal (ROADMAP 11/13).

One function, used by the backtester and the paper loop, turns a signal on
bar i into the order for bar i + 1: the stop, target and trailing distance
(from the expected fill, the next open plus slippage) and the session regime.
Sharing it keeps backtest and paper entries identical.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from trading_bot.regime.classifier import Regime, classify, session_closes
from trading_bot.strategies.spec_engine import ExitRule, StrategySpec

ATR_FALLBACK_PERIOD = 14


@dataclass(frozen=True)
class EntryPlan:
    expected_fill: float
    stop: float
    target: float
    trailing_distance: float | None
    regime: Regime | None


def atr_at(
    spec: StrategySpec,
    bars: Sequence[Mapping[str, Any]],
    index: int,
    values: Mapping[str, float | None],
) -> float:
    """ATR at bars[index]: the spec's first ATR indicator if it has a value,
    else a 14-bar average true range ending at that bar."""
    indicator = next((item for item in spec.indicators if item.type == "ATR"), None)
    if indicator is not None:
        value = values.get(indicator.id)
        if value is not None:
            return float(value)
    recent = bars[max(0, index + 1 - ATR_FALLBACK_PERIOD) : index + 1]
    ranges = []
    for position, bar in enumerate(recent):
        previous = recent[position - 1]["close"] if position else bar["close"]
        ranges.append(
            max(bar["high"] - bar["low"], abs(bar["high"] - previous), abs(bar["low"] - previous))
        )
    return float(sum(ranges) / len(ranges)) if ranges else 0.0


def distance(rule: ExitRule, entry: float, risk: float, atr: float) -> float:
    value = float(rule.value)
    if rule.type == "percent":
        return entry * value
    if rule.type == "atr":
        return atr * value
    if rule.type == "r_multiple":
        return risk * value
    raise ValueError(f"Unknown exit type: {rule.type}")


def plan_entry(
    spec: StrategySpec,
    bars: Sequence[Mapping[str, Any]],
    signal_index: int,
    values: Mapping[str, float | None],
    next_open: float,
    slippage_bps: float,
) -> EntryPlan:
    """Levels for entering at `next_open` after a signal on bars[signal_index].
    The regime is None (unknown, so refused) if it cannot be classified."""
    entry = float(next_open) * (1 + slippage_bps / 10_000)
    atr = atr_at(spec, bars, signal_index, values)
    risk = distance(spec.exit.stop_loss, entry, entry * 0.01, atr)
    target = distance(spec.exit.take_profit, entry, risk, atr)
    trailing = (
        distance(spec.exit.trailing_stop, entry, risk, atr) if spec.exit.trailing_stop else None
    )
    try:
        regime = classify(session_closes(bars, signal_index))
    except (ValueError, IndexError, KeyError, TypeError):
        regime = None
    # The broker sets the trailing stop from the actual fill; the position's
    # active stop is the tighter of the two.
    return EntryPlan(entry, entry - risk, entry + target, trailing, regime)

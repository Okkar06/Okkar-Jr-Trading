"""One exit rule for the backtester and the paper broker (ROADMAP 8).

Both used to close trades differently (the paper broker checked the target
first and exited at the next bar's open; the backtester checked the stop first
but filled at the stop even when the price gapped past it). Now both call
`exit_trigger` and `ratchet_trailing_stop`, so a strategy's paper results
follow the same rule as its backtest. The rule is conservative:

1. A bar that OPENS past the stop fills at the open (a gap through the stop
   gives a worse price than the stop, never the stop itself).
2. A bar that opens past the target fills at the open (a resting limit order
   fills at the first price that reaches it).
3. Otherwise, if the bar touches both the stop and the target, the stop wins:
   one bar cannot tell which came first, so assume the worse one.
4. A stop or target touched inside the bar fills at its trigger price.
5. The trailing stop moves only AFTER the bar's exit check, using that bar's
   high (long) or low (short). Moving it first would assume the high came
   before the low.

Prices returned here are before slippage; the caller applies slippage in the
direction that hurts (sells lower, buys higher).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from math import isfinite
from typing import Any, Literal

Direction = Literal["long", "short"]
ExitReason = Literal["stop", "target"]


@dataclass(frozen=True)
class ExitTrigger:
    reason: ExitReason
    price: float  # before slippage
    gapped: bool  # True when the bar opened past the level (filled at the open)


def bar_prices(bar: Mapping[str, Any]) -> tuple[float, float, float, float]:
    """(open, high, low, close) of a bar, validated. Fail closed: a missing,
    non-finite, non-positive or inconsistent price raises ValueError."""
    try:
        prices = tuple(float(bar[key]) for key in ("open", "high", "low", "close"))
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError(f"bar needs numeric open, high, low and close ({error!r})") from error
    opened, high, low, close = prices
    if not all(isfinite(price) and price > 0 for price in prices):
        raise ValueError("bar prices must be finite and positive")
    if low > min(opened, close) or high < max(opened, close):
        raise ValueError("bar prices are inconsistent (low/high do not bound open and close)")
    return opened, high, low, close


def _level(value: float | None, name: str) -> float | None:
    if value is None:
        return None
    if not isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be finite and positive")
    return value


def exit_trigger(
    direction: Direction,
    bar: Mapping[str, Any],
    *,
    stop: float | None,
    target: float | None,
) -> ExitTrigger | None:
    """The exit this bar triggers for an open position, or None."""
    opened, high, low, _ = bar_prices(bar)
    stop = _level(stop, "stop")
    target = _level(target, "target")
    if direction == "long":
        if stop is not None and opened <= stop:
            return ExitTrigger("stop", opened, gapped=True)
        if target is not None and opened >= target:
            return ExitTrigger("target", opened, gapped=True)
        if stop is not None and low <= stop:
            return ExitTrigger("stop", stop, gapped=False)
        if target is not None and high >= target:
            return ExitTrigger("target", target, gapped=False)
        return None
    if direction == "short":
        if stop is not None and opened >= stop:
            return ExitTrigger("stop", opened, gapped=True)
        if target is not None and opened <= target:
            return ExitTrigger("target", opened, gapped=True)
        if stop is not None and high >= stop:
            return ExitTrigger("stop", stop, gapped=False)
        if target is not None and low <= target:
            return ExitTrigger("target", target, gapped=False)
        return None
    raise ValueError(f"unknown direction {direction!r}")


def initial_trailing_stop(direction: Direction, entry_price: float, distance: float) -> float:
    """The trailing stop right after entry: `distance` away from the fill."""
    _check_distance(distance)
    return entry_price - distance if direction == "long" else entry_price + distance


def ratchet_trailing_stop(
    direction: Direction, current: float | None, bar: Mapping[str, Any], distance: float
) -> float:
    """Move the trailing stop after a bar closed without exiting. It only ever
    moves toward profit (up for a long, down for a short)."""
    _check_distance(distance)
    _, high, low, _ = bar_prices(bar)
    if direction == "long":
        candidate = high - distance
        return candidate if current is None else max(current, candidate)
    if direction == "short":
        candidate = low + distance
        return candidate if current is None else min(current, candidate)
    raise ValueError(f"unknown direction {direction!r}")


def _check_distance(distance: float) -> None:
    if not isfinite(distance) or distance <= 0:
        raise ValueError("trailing distance must be finite and positive")

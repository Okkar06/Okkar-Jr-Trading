"""Incremental indicators for the spec engine (ROADMAP 10).

Each indicator sees one bar at a time, in time order, and keeps only the state
it needs, so a whole series costs O(n) (O(n * period) for the windowed ones)
instead of recomputing from the first bar at every step. The formulas are the
ones the spec engine always used; only the day boundaries changed:

- A "day" is the New York (ET) calendar date of the bar's timestamp, never the
  timestamp's own date. UTC timestamps no longer split a session at midnight.
- The opening range uses regular-session bars only (09:30 ET to the close,
  early closes included); pre-market and after-hours bars are ignored.
- VWAP resets on each ET date and includes every bar of that date.
- The prior day's high and low cover every bar of the previous ET date that
  has bars.

Fail closed: naive timestamps, timestamps that do not move forward, and bars
with a missing or non-numeric field raise (ValueError, TypeError or
KeyError). Nothing is guessed.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping
from datetime import date, datetime
from itertools import pairwise
from typing import Any, Protocol

from trading_bot.market import ET, market_is_open

Bar = Mapping[str, Any]


class IndicatorSpec(Protocol):
    @property
    def type(self) -> str: ...

    @property
    def params(self) -> Mapping[str, int]: ...


def et_date(when: datetime) -> date:
    """The New York calendar date of an aware timestamp."""
    if not isinstance(when, datetime) or when.tzinfo is None or when.utcoffset() is None:
        raise ValueError("bar timestamps must be timezone-aware datetimes")
    return when.astimezone(ET).date()


def _price(bar: Bar, name: str) -> float:
    value = bar[name]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"bar {name} must be a number")
    return float(value)


class Indicator:
    """One indicator's state; `update` takes the next bar and returns the value
    for that bar (None while there is not enough data)."""

    def update(self, bar: Bar, day: date) -> float | None:
        raise NotImplementedError


class SMA(Indicator):
    def __init__(self, period: int, field: str = "close") -> None:
        self.period = period
        self.field = field
        self.window: deque[float] = deque(maxlen=period)

    def update(self, bar: Bar, day: date) -> float | None:
        self.window.append(_price(bar, self.field))
        if len(self.window) < self.period:
            return None
        return sum(self.window) / self.period


class EMA(Indicator):
    """Seeded with the first close, as before; None until `period` closes."""

    def __init__(self, period: int) -> None:
        self.period = period
        self.alpha = 2 / (period + 1)
        self.value: float | None = None
        self.count = 0

    def update(self, bar: Bar, day: date) -> float | None:
        close = _price(bar, "close")
        self.count += 1
        if self.value is None:
            self.value = close
        else:
            self.value = self.alpha * close + (1 - self.alpha) * self.value
        return self.value if self.count >= self.period else None


class RSI(Indicator):
    """Simple-average RSI over the last `period` changes."""

    def __init__(self, period: int) -> None:
        self.period = period
        self.closes: deque[float] = deque(maxlen=period + 1)

    def update(self, bar: Bar, day: date) -> float | None:
        self.closes.append(_price(bar, "close"))
        if len(self.closes) <= self.period:
            return None
        changes = [b - a for a, b in pairwise(self.closes)]
        gains = sum(max(change, 0) for change in changes) / self.period
        losses = sum(max(-change, 0) for change in changes) / self.period
        return 100.0 if losses == 0 else 100 - 100 / (1 + gains / losses)


class ATR(Indicator):
    """Average true range of the last `period` bars. The oldest bar in the
    window uses its own close as the prior close (the original formula)."""

    def __init__(self, period: int) -> None:
        self.period = period
        self.window: deque[tuple[float, float, float]] = deque(maxlen=period)

    def update(self, bar: Bar, day: date) -> float | None:
        self.window.append((_price(bar, "high"), _price(bar, "low"), _price(bar, "close")))
        if len(self.window) < self.period:
            return None
        ranges = []
        for index, (high, low, close) in enumerate(self.window):
            prior_close = self.window[index - 1][2] if index else close
            ranges.append(max(high - low, abs(high - prior_close), abs(low - prior_close)))
        return sum(ranges) / len(ranges)


class VWAP(Indicator):
    """Typical-price VWAP of the current ET date. None until there is volume."""

    def __init__(self) -> None:
        self.day: date | None = None
        self.weighted = 0.0
        self.volume = 0.0

    def update(self, bar: Bar, day: date) -> float | None:
        if day != self.day:
            self.day, self.weighted, self.volume = day, 0.0, 0.0
        volume = _price(bar, "volume")
        typical = (_price(bar, "high") + _price(bar, "low") + _price(bar, "close")) / 3
        self.weighted += typical * volume
        self.volume += volume
        return self.weighted / self.volume if self.volume else None


class OpeningRange(Indicator):
    """High (or low) of the first `bars` regular-session bars of the ET date.
    None until that many regular-session bars have been seen."""

    def __init__(self, bars: int, *, high: bool) -> None:
        self.bars = bars
        self.high = high
        self.day: date | None = None
        self.seen = 0
        self.value: float | None = None

    def update(self, bar: Bar, day: date) -> float | None:
        if day != self.day:
            self.day, self.seen, self.value = day, 0, None
        if self.seen < self.bars and market_is_open(bar["timestamp"]):
            price = _price(bar, "high" if self.high else "low")
            if self.value is None:
                self.value = price
            else:
                self.value = max(self.value, price) if self.high else min(self.value, price)
            self.seen += 1
        return self.value if self.seen >= self.bars else None


class PriorDay(Indicator):
    """High (or low) of the most recent earlier ET date that has bars."""

    def __init__(self, *, high: bool) -> None:
        self.high = high
        self.day: date | None = None
        self.today: float | None = None
        self.prior: float | None = None

    def update(self, bar: Bar, day: date) -> float | None:
        if day != self.day:
            if self.day is not None:
                self.prior = self.today
            self.day, self.today = day, None
        price = _price(bar, "high" if self.high else "low")
        if self.today is None:
            self.today = price
        else:
            self.today = max(self.today, price) if self.high else min(self.today, price)
        return self.prior


def build(indicator: IndicatorSpec) -> Indicator:
    """A fresh incremental indicator for a validated spec indicator."""
    params = indicator.params
    period = int(params.get("period", 14))
    kind = indicator.type
    if kind == "SMA":
        return SMA(period)
    if kind == "EMA":
        return EMA(period)
    if kind == "RSI":
        return RSI(period)
    if kind == "ATR":
        return ATR(period)
    if kind == "VOLUME_SMA":
        return SMA(period, field="volume")
    if kind == "VWAP":
        return VWAP()
    if kind in {"OPENING_RANGE_HIGH", "OPENING_RANGE_LOW"}:
        return OpeningRange(int(params.get("bars", 5)), high=kind.endswith("HIGH"))
    if kind in {"PRIOR_DAY_HIGH", "PRIOR_DAY_LOW"}:
        return PriorDay(high=kind.endswith("HIGH"))
    raise ValueError(f"Unsupported indicator: {kind}")

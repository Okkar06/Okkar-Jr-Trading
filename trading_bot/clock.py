"""Injected clock (ROADMAP 3).

Logic never reads the wall clock directly: it takes a Clock, so tests run on a
FakeClock across holidays and early closes. SystemClock is the only place in
trading_bot that calls datetime.now (a source-scan test enforces this).
Every clock returns timezone-aware datetimes; a naive time fails closed.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Protocol


class Clock(Protocol):
    def now(self) -> datetime: ...


def _aware(when: datetime) -> datetime:
    if when.tzinfo is None or when.utcoffset() is None:
        raise ValueError("clock times must be timezone-aware")
    return when


class SystemClock:
    """The real wall clock, in UTC."""

    def now(self) -> datetime:
        return datetime.now(UTC)


class FakeClock:
    """A settable clock for tests and replays."""

    def __init__(self, start: datetime) -> None:
        self._now = _aware(start)

    def now(self) -> datetime:
        return self._now

    def set(self, when: datetime) -> None:
        self._now = _aware(when)

    def advance(self, **delta: float) -> datetime:
        step = timedelta(**delta)
        if step < timedelta(0):
            raise ValueError("a clock never moves backwards")
        self._now += step
        return self._now

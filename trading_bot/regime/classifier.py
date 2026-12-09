"""Market regime from a symbol's closes (ROADMAP 9).

Thresholds come from config/regime.yaml (RegimeConfig). The input is the
symbol's closes from today's session up to the decision bar (`session_closes`),
the same in the backtester and the paper loop.

Fail closed: too few closes, or any close that is not finite and positive,
gives None ("unknown"), and the risk engine refuses entries with an unknown
regime. Order of checks: CRASH, then JUMPY, then SIDEWAYS, else CALM_TREND.

What each regime does to entries:
  - CRASH: no new entries (risk engine).
  - JUMPY: size reduced by risk_limits.jumpy_size_factor.
  - any regime a strategy does not list in `allowed_regimes`: no entry.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from enum import StrEnum
from itertools import pairwise
from math import isfinite
from typing import Any
from zoneinfo import ZoneInfo

from trading_bot.config.loaders import RegimeConfig, load_regime

ET = ZoneInfo("America/New_York")
_CONFIG = load_regime()


class Regime(StrEnum):
    CALM_TREND = "CALM_TREND"
    SIDEWAYS = "SIDEWAYS"
    JUMPY = "JUMPY"
    CRASH = "CRASH"


def classify(closes: Sequence[float], config: RegimeConfig = _CONFIG) -> Regime | None:
    """The regime of a run of closes, or None if it cannot be known."""
    if len(closes) < config.min_bars:
        return None
    if not all(_valid_close(close) for close in closes):
        return None
    change = closes[-1] / closes[0] - 1
    if change <= config.crash_change:
        return Regime.CRASH
    if max(abs(b / a - 1) for a, b in pairwise(closes)) >= config.jump_return:
        return Regime.JUMPY
    if abs(change) < config.sideways_band:
        return Regime.SIDEWAYS
    return Regime.CALM_TREND


def _valid_close(close: object) -> bool:
    return (
        isinstance(close, (int, float))
        and not isinstance(close, bool)
        and isfinite(close)
        and close > 0
    )


def session_closes(bars: Sequence[Mapping[str, Any]], index: int) -> list[float]:
    """Closes of the bars on the same New York date as bars[index], up to and
    including it. Bars must be in time order with aware timestamps."""
    if not 0 <= index < len(bars):
        raise IndexError("bar index out of range")
    day = _et_date(bars[index]["timestamp"])
    start = index
    while start > 0 and _et_date(bars[start - 1]["timestamp"]) == day:
        start -= 1
    return [float(bar["close"]) for bar in bars[start : index + 1]]


def _et_date(when: datetime) -> Any:
    if when.tzinfo is None or when.utcoffset() is None:
        raise ValueError("bar timestamps must be timezone-aware")
    return when.astimezone(ET).date()

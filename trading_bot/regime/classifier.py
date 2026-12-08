from enum import StrEnum
from itertools import pairwise


class Regime(StrEnum):
    CALM_TREND = "CALM_TREND"
    SIDEWAYS = "SIDEWAYS"
    JUMPY = "JUMPY"
    CRASH = "CRASH"


def classify(
    closes: list[float], jump_threshold: float = 0.03, crash_threshold: float = -0.05
) -> Regime:
    if len(closes) < 2:
        return Regime.SIDEWAYS
    change = closes[-1] / closes[0] - 1
    returns = [b / a - 1 for a, b in pairwise(closes) if a]
    if change <= crash_threshold:
        return Regime.CRASH
    if max((abs(value) for value in returns), default=0) >= jump_threshold:
        return Regime.JUMPY
    if abs(change) < 0.01:
        return Regime.SIDEWAYS
    return Regime.CALM_TREND

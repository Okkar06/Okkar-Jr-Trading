from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

# Strategy names become file names (specs/<name>.yaml), so only a safe slug is
# allowed: lowercase letters, digits and hyphens, starting with a letter or digit.
STRATEGY_NAME_PATTERN = r"^[a-z0-9][a-z0-9-]{0,63}$"
STRATEGY_NAME_RE = re.compile(STRATEGY_NAME_PATTERN)

INDICATOR_TYPES = {
    "SMA",
    "EMA",
    "RSI",
    "ATR",
    "VWAP",
    "OPENING_RANGE_HIGH",
    "OPENING_RANGE_LOW",
    "VOLUME_SMA",
    "PRIOR_DAY_HIGH",
    "PRIOR_DAY_LOW",
}
OPERATORS = {">", "<", ">=", "<=", "crosses_above", "crosses_below"}


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Source(StrictModel):
    tool: str
    reference: str = ""
    external_results: str = ""


class Indicator(StrictModel):
    id: str
    type: str
    params: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def valid_indicator(self):
        if self.type not in INDICATOR_TYPES:
            raise ValueError(f"Unsupported indicator: {self.type}")
        allowed_params = {
            "SMA": {"period"},
            "EMA": {"period"},
            "RSI": {"period"},
            "ATR": {"period"},
            "VOLUME_SMA": {"period"},
            "OPENING_RANGE_HIGH": {"bars"},
            "OPENING_RANGE_LOW": {"bars"},
            "VWAP": set(),
            "PRIOR_DAY_HIGH": set(),
            "PRIOR_DAY_LOW": set(),
        }[self.type]
        if set(self.params) - allowed_params:
            raise ValueError(
                f"Unsupported {self.type} parameters: {set(self.params) - allowed_params}"
            )
        for key, value in self.params.items():
            if not isinstance(value, int) or value <= 0:
                raise ValueError(f"{self.type}.{key} must be a positive integer")
        return self


class Condition(StrictModel):
    left: str | float
    operator: str
    right: str | float

    @model_validator(mode="after")
    def valid_operator(self):
        if self.operator not in OPERATORS:
            raise ValueError(f"Unsupported operator: {self.operator}")
        return self


class ExitRule(StrictModel):
    type: Literal["atr", "percent", "r_multiple"]
    value: float = Field(gt=0)


class Exit(StrictModel):
    stop_loss: ExitRule
    take_profit: ExitRule
    trailing_stop: ExitRule | None = None


class StrategySpec(StrictModel):
    name: str = Field(pattern=STRATEGY_NAME_PATTERN)
    version: str
    description: str
    source: Source
    timeframe: Literal["1min", "5min", "15min"]
    universe: str | list[str]
    allowed_regimes: list[str]
    indicators: list[Indicator]
    entry: list[Condition]
    exit: Exit
    side: Literal["long", "short"]
    params_ranges: dict | None = None

    @model_validator(mode="after")
    def validate_content(self):
        if not self.entry:
            raise ValueError("At least one entry condition is required")
        indicator_ids = [item.id for item in self.indicators]
        if len(indicator_ids) != len(set(indicator_ids)):
            raise ValueError("Indicator ids must be unique")
        valid_operands = set(indicator_ids) | {"close", "open", "high", "low", "volume"}
        for condition in self.entry:
            for operand in (condition.left, condition.right):
                if isinstance(operand, str) and operand not in valid_operands:
                    raise ValueError(f"Unknown condition operand: {operand}")
        for regime in self.allowed_regimes:
            if regime not in {"CALM_TREND", "SIDEWAYS", "JUMPY"}:
                raise ValueError(f"Unsupported regime: {regime}")
        return self


def spec_fingerprint(spec: StrategySpec) -> str:
    """SHA-256 of the validated spec. Comments and formatting do not change it;
    any change to the rules does. Approvals are tied to this value."""
    canonical = json.dumps(spec.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def load_spec(path: str | Path, universe: set[str], allow_shorts: bool = False) -> StrategySpec:
    with Path(path).open(encoding="utf-8") as file:
        data = yaml.safe_load(file)
    spec = StrategySpec.model_validate(data)
    symbols = universe if spec.universe == "default" else set(spec.universe)
    if not symbols or not symbols <= universe:
        raise ValueError("Strategy universe must be a non-empty subset of the configured universe")
    if spec.side == "short" and not allow_shorts:
        raise ValueError("Short strategy rejected while ALLOW_SHORTS=false")
    return spec


def _indicator_value(indicator: Indicator, history: list[dict], index: int) -> float | None:
    bars = history[: index + 1]
    kind = indicator.type
    params = indicator.params
    period = int(params.get("period", 14))
    closes = [float(bar["close"]) for bar in bars]
    if kind in {"SMA", "EMA"}:
        if len(closes) < period:
            return None
        if kind == "SMA":
            return sum(closes[-period:]) / period
        alpha = 2 / (period + 1)
        value = closes[0]
        for close in closes[1:]:
            value = alpha * close + (1 - alpha) * value
        return value
    if kind == "RSI":
        if len(closes) <= period:
            return None
        changes = [b - a for a, b in zip(closes[-period - 1 :], closes[-period:])]
        gains = sum(max(change, 0) for change in changes) / period
        losses = sum(max(-change, 0) for change in changes) / period
        return 100.0 if losses == 0 else 100 - 100 / (1 + gains / losses)
    if kind == "ATR":
        if len(bars) < period:
            return None
        true_ranges = []
        for i, bar in enumerate(bars[-period:]):
            prior_close = bars[-period + i - 1]["close"] if i else bar["close"]
            true_ranges.append(
                max(
                    bar["high"] - bar["low"],
                    abs(bar["high"] - prior_close),
                    abs(bar["low"] - prior_close),
                )
            )
        return sum(true_ranges) / len(true_ranges)
    if kind == "VWAP":
        today = bars[-1]["timestamp"].date()
        session_bars = [bar for bar in bars if bar["timestamp"].date() == today]
        volume = sum(bar["volume"] for bar in session_bars)
        return (
            sum(
                ((bar["high"] + bar["low"] + bar["close"]) / 3) * bar["volume"]
                for bar in session_bars
            )
            / volume
            if volume
            else None
        )
    if kind == "VOLUME_SMA":
        if len(bars) < period:
            return None
        return sum(bar["volume"] for bar in bars[-period:]) / period
    if kind in {"OPENING_RANGE_HIGH", "OPENING_RANGE_LOW"}:
        same_day = [bar for bar in bars if bar["timestamp"].date() == bars[-1]["timestamp"].date()]
        opening = same_day[: int(params.get("bars", 5))]
        if len(opening) < int(params.get("bars", 5)):
            return None
        return (
            max(bar["high"] for bar in opening)
            if kind.endswith("HIGH")
            else min(bar["low"] for bar in opening)
        )
    if kind in {"PRIOR_DAY_HIGH", "PRIOR_DAY_LOW"}:
        today = bars[-1]["timestamp"].date()
        prior = [bar for bar in bars if bar["timestamp"].date() < today]
        if not prior:
            return None
        prior_day = prior[-1]["timestamp"].date()
        daily = [bar for bar in prior if bar["timestamp"].date() == prior_day]
        return (
            max(bar["high"] for bar in daily)
            if kind.endswith("HIGH")
            else min(bar["low"] for bar in daily)
        )
    return None


def _operand(value: str | float, bar: dict, indicators: dict[str, float | None]) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    if value in bar and isinstance(bar[value], (int, float)):
        return float(bar[value])
    return indicators.get(value)


def signal(spec: StrategySpec, history: list[dict]) -> bool:
    """Evaluate only the supplied history; callers pass data through the decision bar."""
    if not history:
        return False
    current_index = len(history) - 1
    current = history[-1]
    values = {item.id: _indicator_value(item, history, current_index) for item in spec.indicators}
    previous_values = (
        {item.id: _indicator_value(item, history, current_index - 1) for item in spec.indicators}
        if current_index
        else {}
    )
    for condition in spec.entry:
        left, right = (
            _operand(condition.left, current, values),
            _operand(condition.right, current, values),
        )
        if left is None or right is None:
            return False
        op = condition.operator
        passed = {
            ">": left > right,
            "<": left < right,
            ">=": left >= right,
            "<=": left <= right,
        }.get(op)
        if op in {"crosses_above", "crosses_below"}:
            prev_left = (
                _operand(condition.left, history[current_index - 1], previous_values)
                if current_index
                else None
            )
            prev_right = (
                _operand(condition.right, history[current_index - 1], previous_values)
                if current_index
                else None
            )
            if prev_left is None or prev_right is None:
                return False
            passed = (
                prev_left <= prev_right and left > right
                if op == "crosses_above"
                else prev_left >= prev_right and left < right
            )
        if not passed:
            return False
    return True

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

from trading_bot.strategies.indicators import build, et_date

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
    params: dict[str, StrictInt] = Field(default_factory=dict)

    @model_validator(mode="after")
    def valid_indicator(self) -> Indicator:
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
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{self.type}.{key} must be a positive integer")
        return self


class Condition(StrictModel):
    left: str | float
    operator: str
    right: str | float

    @model_validator(mode="after")
    def valid_operator(self) -> Condition:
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
    params_ranges: dict[str, Any] | None = None

    @model_validator(mode="after")
    def validate_content(self) -> StrategySpec:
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


# Fields that describe a spec but do not change what it trades.
_NON_RULE_FIELDS = frozenset({"version", "description", "source"})


def rules_fingerprint(spec: StrategySpec) -> str:
    """SHA-256 of the trading rules only: the spec without its version,
    description and source. Bumping the version or rewording the description
    does not change it, so the locked holdout stays spent (ROADMAP 11)."""
    rules = {
        key: value
        for key, value in spec.model_dump(mode="json").items()
        if key not in _NON_RULE_FIELDS
    }
    canonical = json.dumps(rules, sort_keys=True, separators=(",", ":"))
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


@dataclass(frozen=True)
class Evaluation:
    """The spec's decision at one bar and the indicator values it used."""

    signal: bool
    values: dict[str, float | None]


class SignalEvaluator:
    """Evaluates a spec one bar at a time (ROADMAP 10).

    `update(bar)` takes the next bar in time order and returns the decision for
    that bar, using only that bar and earlier ones: nothing later can reach it,
    because later bars have not been given yet. Each bar is processed once, so a
    whole series costs O(n). Days are New York dates (see indicators.py).
    Fail closed: a naive or non-increasing timestamp, or a missing or
    non-numeric field, raises.
    """

    def __init__(self, spec: StrategySpec) -> None:
        self.spec = spec
        self._indicators = [(item.id, build(item)) for item in spec.indicators]
        self._previous_bar: Mapping[str, Any] | None = None
        self._previous_values: dict[str, float | None] = {}
        self._last_timestamp: datetime | None = None

    def update(self, bar: Mapping[str, Any]) -> Evaluation:
        timestamp = bar["timestamp"]
        day = et_date(timestamp)
        if self._last_timestamp is not None and timestamp <= self._last_timestamp:
            raise ValueError("bars must be in strictly increasing time order")
        values = {name: indicator.update(bar, day) for name, indicator in self._indicators}
        decision = self._entry(bar, values)
        self._previous_bar, self._previous_values = bar, values
        self._last_timestamp = timestamp
        return Evaluation(decision, values)

    def _entry(self, bar: Mapping[str, Any], values: dict[str, float | None]) -> bool:
        for condition in self.spec.entry:
            left = _operand(condition.left, bar, values)
            right = _operand(condition.right, bar, values)
            if left is None or right is None:
                return False
            op = condition.operator
            if op in {"crosses_above", "crosses_below"}:
                if self._previous_bar is None:
                    return False
                prev_left = _operand(condition.left, self._previous_bar, self._previous_values)
                prev_right = _operand(condition.right, self._previous_bar, self._previous_values)
                if prev_left is None or prev_right is None:
                    return False
                passed = (
                    prev_left <= prev_right and left > right
                    if op == "crosses_above"
                    else prev_left >= prev_right and left < right
                )
            else:
                passed = {
                    ">": left > right,
                    "<": left < right,
                    ">=": left >= right,
                    "<=": left <= right,
                }[op]
            if not passed:
                return False
        return True


def _operand(
    value: str | float, bar: Mapping[str, Any], indicators: Mapping[str, float | None]
) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    if value in bar:
        field = bar[value]
        if isinstance(field, bool) or not isinstance(field, (int, float)):
            return None
        return float(field)
    return indicators.get(value)


def evaluate(spec: StrategySpec, bars: Sequence[Mapping[str, Any]]) -> list[Evaluation]:
    """The spec's decision and indicator values at every bar, in one pass.
    Entry i depends only on bars[: i + 1]."""
    evaluator = SignalEvaluator(spec)
    return [evaluator.update(bar) for bar in bars]


def signals(spec: StrategySpec, bars: Sequence[Mapping[str, Any]]) -> list[bool]:
    """The entry decision at every bar, in one pass."""
    return [item.signal for item in evaluate(spec, bars)]


def signal(spec: StrategySpec, history: Sequence[Mapping[str, Any]]) -> bool:
    """The entry decision at the last bar of `history`. Callers pass data
    through the decision bar only."""
    if not history:
        return False
    return evaluate(spec, history)[-1].signal


class SpecStrategy:
    """A YAML spec as a `Strategy` (trading_bot/strategies/base.py)."""

    def __init__(self, spec: StrategySpec) -> None:
        self.spec = spec
        self.name = spec.name

    def signal(self, symbol: str, history: Sequence[Mapping[str, Any]]) -> bool:
        return signal(self.spec, history)

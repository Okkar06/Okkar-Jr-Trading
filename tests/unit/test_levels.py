"""ROADMAP 13: the shared entry levels (backtest and paper loop)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from trading_bot.regime.classifier import Regime
from trading_bot.strategies.levels import atr_at, distance, plan_entry
from trading_bot.strategies.spec_engine import ExitRule, StrategySpec

ET = ZoneInfo("America/New_York")


def spec(
    exit_rules: dict[str, Any], indicators: list[dict[str, Any]] | None = None
) -> StrategySpec:
    return StrategySpec.model_validate(
        {
            "name": "levels",
            "version": "1",
            "description": "test",
            "source": {"tool": "manual"},
            "timeframe": "1min",
            "universe": "default",
            "allowed_regimes": ["CALM_TREND"],
            "indicators": indicators or [{"id": "ma", "type": "SMA", "params": {"period": 2}}],
            "entry": [{"left": "close", "operator": ">", "right": "ma"}],
            "exit": exit_rules,
            "side": "long",
        }
    )


def bars(count: int = 20, naive: bool = False) -> list[dict[str, Any]]:
    start = datetime(2024, 1, 3, 9, 30, tzinfo=None if naive else ET)
    return [
        {
            "timestamp": start + timedelta(minutes=index),
            "open": 10.0,
            "high": 10.5,
            "low": 9.5,
            "close": 10.0,
            "volume": 100,
        }
        for index in range(count)
    ]


PERCENT = {
    "stop_loss": {"type": "percent", "value": 0.01},
    "take_profit": {"type": "r_multiple", "value": 2},
    "trailing_stop": {"type": "atr", "value": 1},
}


def test_plan_uses_the_expected_fill_and_every_rule_kind() -> None:
    plan = plan_entry(spec(PERCENT), bars(), 19, {}, next_open=10.0, slippage_bps=10)
    assert plan.expected_fill == pytest.approx(10.01)
    assert plan.stop == pytest.approx(10.01 - 0.1001)
    assert plan.target == pytest.approx(10.01 + 2 * 0.1001)
    assert plan.trailing_distance == pytest.approx(1.0)  # 14-bar fallback ATR
    assert plan.regime is Regime.SIDEWAYS


def test_the_specs_atr_indicator_is_used_when_it_has_a_value() -> None:
    with_atr = spec(
        PERCENT,
        [
            {"id": "ma", "type": "SMA", "params": {"period": 2}},
            {"id": "atr", "type": "ATR", "params": {"period": 3}},
        ],
    )
    assert atr_at(with_atr, bars(), 19, {"atr": 0.42}) == 0.42
    assert atr_at(with_atr, bars(), 19, {"atr": None}) == pytest.approx(1.0)
    assert atr_at(with_atr, [], 0, {}) == 0.0


def test_an_unknown_exit_kind_is_refused() -> None:
    rule = ExitRule.model_construct(type="magic", value=1.0)
    with pytest.raises(ValueError, match="Unknown exit type"):
        distance(rule, 10.0, 0.1, 0.5)


def test_an_unclassifiable_session_gives_an_unknown_regime() -> None:
    plan = plan_entry(spec(PERCENT), bars(naive=True), 19, {}, next_open=10.0, slippage_bps=0)
    assert plan.regime is None  # the risk engine refuses an unknown regime

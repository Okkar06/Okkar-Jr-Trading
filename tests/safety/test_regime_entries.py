"""ROADMAP 9 (entries): CRASH blocks, JUMPY reduces size, unknown blocks, and a
strategy's allowed_regimes are enforced by the risk engine."""

from __future__ import annotations

from typing import Any

import pytest

from tests.safety.test_risk_fail_closed import assess, enter
from trading_bot.execution.engine import TradeExecutor
from trading_bot.execution.paper import PaperBroker
from trading_bot.fees import FeeModel
from trading_bot.risk.engine import RiskEngine


def executor() -> tuple[PaperBroker, TradeExecutor]:
    broker = PaperBroker(10_000, slippage_bps=0)
    return broker, TradeExecutor(broker, RiskEngine(), FeeModel())


@pytest.mark.parametrize(
    ("regime", "allowed", "accepted", "reason"),
    [
        ("CRASH", None, False, "CRASH regime blocks new entries"),
        ("CRASH", ["CRASH"], False, "CRASH regime blocks new entries"),
        (None, None, False, "market regime unknown"),
        ("PANIC", None, False, "unrecognized market regime"),
        ("JUMPY", ["CALM_TREND"], False, "JUMPY regime is not allowed by the strategy"),
        ("SIDEWAYS", [], False, "SIDEWAYS regime is not allowed by the strategy"),
        ("CALM_TREND", ["CALM_TREND"], True, "approved"),
        ("JUMPY", ["CALM_TREND", "JUMPY"], True, "approved"),
        ("SIDEWAYS", None, True, "approved"),
    ],
)
def test_risk_engine_regime_rules(
    regime: str | None, allowed: list[str] | None, accepted: bool, reason: str
) -> None:
    assert assess(regime=regime, allowed_regimes=allowed) == (accepted, reason)


@pytest.mark.parametrize(
    ("regime", "allowed"),
    [("CRASH", None), (None, None), ("JUMPY", frozenset({"CALM_TREND"}))],
)
def test_executor_places_no_order(regime: str | None, allowed: Any) -> None:
    broker, trader = executor()
    assert enter(trader, regime=regime, allowed_regimes=allowed) is None
    assert broker.positions() == {}
    assert trader.trades_today == 0


def test_jumpy_halves_the_size_of_an_allowed_entry() -> None:
    _, trader = executor()
    calm = enter(trader, regime="CALM_TREND", allowed_regimes={"CALM_TREND", "JUMPY"})
    assert calm is not None
    _, trader2 = executor()
    jumpy = enter(trader2, regime="JUMPY", allowed_regimes={"CALM_TREND", "JUMPY"})
    assert jumpy is not None
    assert jumpy["quantity"] == pytest.approx(calm["quantity"] * trader2.jumpy_size_factor)
    assert jumpy["quantity"] < calm["quantity"]

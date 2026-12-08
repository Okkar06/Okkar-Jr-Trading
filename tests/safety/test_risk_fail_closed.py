"""Red line: fail closed. Data freshness, halt status, the fee check and the
market regime must be stated explicitly by every caller; anything unknown
means no trade.

See docs/handoff/004-risk-fail-closed.md (ROADMAP 0.4).
"""

import inspect
from datetime import datetime
from typing import Any

import pytest

from trading_bot.execution.engine import TradeExecutor
from trading_bot.execution.paper import PaperBroker
from trading_bot.fees import FeeModel
from trading_bot.market import ET
from trading_bot.risk.engine import RiskEngine

OPEN = datetime(2024, 1, 3, 10, 0, tzinfo=ET)


def assess(**overrides: Any) -> tuple[bool, str]:
    values: dict[str, Any] = {
        "symbol": "AAPL",
        "side": "long",
        "quantity": 1,
        "price": 10,
        "equity": 100,
        "daily_pnl": 0,
        "open_positions": {},
        "when": OPEN,
        "data_age_seconds": 0.0,
        "halted": False,
        "fees_ok": True,
        "regime": "CALM_TREND",
    }
    values.update(overrides)
    return RiskEngine().assess_entry(**values)


def enter(executor: TradeExecutor, **overrides: Any) -> dict[str, Any] | None:
    values: dict[str, Any] = {
        "entry_price": 100,
        "stop_price": 96,
        "take_profit": 110,
        "when": OPEN,
        "daily_pnl": 0,
        "exposures": {},
        "data_age_seconds": 0.0,
        "halted": False,
        "regime": "CALM_TREND",
    }
    values.update(overrides)
    return executor.enter("AAPL", **values)


def new_executor() -> tuple[PaperBroker, TradeExecutor]:
    broker = PaperBroker(1000, slippage_bps=0)
    return broker, TradeExecutor(broker, RiskEngine(), FeeModel())


# --- No safe-sounding defaults --------------------------------------------------


@pytest.mark.parametrize("name", ["data_age_seconds", "halted", "fees_ok", "regime"])
def test_assess_entry_has_no_default_for_fail_closed_inputs(name: str) -> None:
    parameter = inspect.signature(RiskEngine.assess_entry).parameters[name]
    assert parameter.default is inspect.Parameter.empty
    assert parameter.kind is inspect.Parameter.KEYWORD_ONLY


@pytest.mark.parametrize("name", ["data_age_seconds", "halted", "regime"])
def test_executor_enter_has_no_default_for_fail_closed_inputs(name: str) -> None:
    parameter = inspect.signature(TradeExecutor.enter).parameters[name]
    assert parameter.default is inspect.Parameter.empty


def test_omitting_data_age_cannot_approve() -> None:
    with pytest.raises(TypeError):
        RiskEngine().assess_entry(  # type: ignore[call-arg]
            symbol="AAPL",
            side="long",
            quantity=1,
            price=10,
            equity=100,
            daily_pnl=0,
            open_positions={},
            when=OPEN,
            halted=False,
            fees_ok=True,
            regime="CALM_TREND",
        )


# --- Unknown means no trade -------------------------------------------------------


def test_control_case_is_approved() -> None:
    assert assess() == (True, "approved")


def test_unknown_data_age_is_rejected() -> None:
    assert assess(data_age_seconds=None) == (False, "market data age unknown")


def test_unknown_halt_status_is_rejected() -> None:
    assert assess(halted=None) == (False, "halt status unknown")


def test_unknown_regime_is_rejected() -> None:
    assert assess(regime=None) == (False, "market regime unknown")


@pytest.mark.parametrize("regime", ["CRAHS", "crash", "", "BULL"])
def test_unrecognized_regime_is_rejected(regime: str) -> None:
    assert assess(regime=regime) == (False, "unrecognized market regime")


def test_crash_regime_is_rejected() -> None:
    assert assess(regime="CRASH") == (False, "CRASH regime blocks new entries")


@pytest.mark.parametrize("regime", ["CALM_TREND", "SIDEWAYS", "JUMPY"])
def test_known_non_crash_regimes_are_approved(regime: str) -> None:
    assert assess(regime=regime) == (True, "approved")


def test_failed_fee_check_is_rejected() -> None:
    assert assess(fees_ok=False) == (False, "fees too high")


def test_halted_symbol_is_rejected() -> None:
    assert assess(halted=True) == (False, "symbol is halted")


def test_staleness_boundary_is_unchanged() -> None:
    assert assess(data_age_seconds=60.0)[0] is True
    assert assess(data_age_seconds=60.1) == (False, "market data is stale")


# --- Executor: unknown inputs never reach the broker ------------------------------


def test_executor_control_case_places_an_order() -> None:
    broker, executor = new_executor()
    assert enter(executor) is not None
    assert "AAPL" in broker.positions()


@pytest.mark.parametrize(
    "overrides",
    [
        {"data_age_seconds": None},
        {"halted": None},
        {"halted": True},
        {"regime": None},
        {"regime": "CRAHS"},
    ],
)
def test_executor_places_no_order_when_inputs_unknown_or_halted(
    overrides: dict[str, Any],
) -> None:
    broker, executor = new_executor()
    assert enter(executor, **overrides) is None
    assert broker.positions() == {}
    assert executor.trades_today == 0

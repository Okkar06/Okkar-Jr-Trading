"""Red lines: the risk engine has the final say and sizing never exceeds risk
limits; rounding never increases risk; all P&L net of fees. ROADMAP 6:
fee-aware fractional sizing shared by backtest and paper.

See docs/handoff/012-fee-aware-sizing.md.
"""

from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from tests.order_helpers import place
from trading_bot.backtest.engine import run_backtest
from trading_bot.config.settings import Settings
from trading_bot.execution.engine import TradeExecutor
from trading_bot.execution.paper import PaperBroker
from trading_bot.fees import FeeModel, TigerFeeModel
from trading_bot.risk.engine import RiskEngine
from trading_bot.sizing import DEFAULT_QUANTITY_STEP, apply_size_factor, size_order
from trading_bot.strategies.spec_engine import StrategySpec
from trading_bot.universe import fractional_allowed, load_fractional_live_symbols

ROOT = Path(__file__).parents[2]
TIGER = TigerFeeModel.from_yaml(ROOT / "trading_bot/config/fees.yaml")
ET = ZoneInfo("America/New_York")
OPEN = datetime(2024, 1, 3, 10, 0, tzinfo=ET)


def size(**overrides: Any) -> Any:
    values: dict[str, Any] = {
        "equity": 1000.0,
        "cash": 1000.0,
        "entry_price": 500.0,
        "stop_price": 495.0,
        "risk_fraction": 0.01,
        "max_position_fraction": 0.5,
        "fees": TIGER,
        "fractional_allowed": True,
        "target_price": None,
    }
    values.update(overrides)
    return size_order(**values)


# --- Worked cases ------------------------------------------------------------------------


def test_big_stock_prefers_just_under_one_share_when_fees_win() -> None:
    # equity 1500: risk 15/5 = 3 sh, cap 750/500 = 1.5 sh -> max 1.5 sh.
    # target +3: 1.5 sh nets 4.50 - 4.36 = 0.14; 0.99999 sh nets ~3.00 - 2.18 = 0.82.
    result = size(equity=1500.0, cash=1500.0, target_price=503.0)
    assert result.quantity == pytest.approx(0.99999)
    assert result.fractional is True


def test_big_stock_takes_the_larger_size_when_the_target_pays_for_it() -> None:
    # target +10: 1.5 sh nets 15 - ~4.4 = ~10.6; 0.99999 sh nets ~10 - 2.18 = ~7.8.
    result = size(equity=1500.0, cash=1500.0, target_price=510.0)
    assert result.quantity == pytest.approx(1.5)


def test_cheap_stock_uses_whole_shares() -> None:
    # $20 stock: risk 10/0.5 = 20 sh, cap 500/20 = 25 sh -> 20 sh.
    result = size(entry_price=20.0, stop_price=19.5, target_price=21.0)
    assert result.quantity == 20
    assert result.fractional is False


def test_no_fractional_falls_back_to_whole_shares_or_no_trade() -> None:
    # $600 stock at $1,000 equity: cap 500/600 = 0.83 sh, so no whole share fits.
    result = size(entry_price=600.0, stop_price=594.0, fractional_allowed=False)
    assert result.quantity == 0
    assert "fractional not allowed" in result.reason
    ok = size(entry_price=600.0, stop_price=594.0, fractional_allowed=True)
    assert ok.quantity == pytest.approx(0.83333)


def test_minimum_order_value_is_enforced() -> None:
    result = size(equity=10.0, cash=10.0, entry_price=500.0, stop_price=100.0)
    # risk 0.1/400 = 0.00025 sh = $0.125 < $1 minimum
    assert result.quantity == 0
    assert "minimum order value" in result.reason


def test_cash_pays_for_the_buy_fee_too() -> None:
    # $20 stock, only $50 cash: 2.5 sh would cost 50.00 + fee; must fit with the fee.
    result = size(cash=50.0, entry_price=20.0, stop_price=19.0)
    cost = result.quantity * 20.0 + TIGER.order_fee(result.quantity, price=20.0, side="buy")
    assert 0 < result.quantity < 2.5
    assert cost <= 50.0


def test_quantity_uses_five_decimals_and_rounds_down() -> None:
    # cap 500/333 = 1.501501... -> 1.50150 (never 1.50151)
    result = size(entry_price=333.0, stop_price=330.0, target_price=400.0)
    assert result.quantity == pytest.approx(1.5015)
    assert Decimal(str(result.quantity)) % DEFAULT_QUANTITY_STEP == 0


@pytest.mark.parametrize("bad", [{"stop_price": 500.0}, {"equity": 0.0}, {"cash": -1.0}])
def test_invalid_inputs_size_to_zero(bad: dict[str, float]) -> None:
    assert size(**bad).quantity == 0


def test_jumpy_size_factor_rounds_down_to_the_step() -> None:
    assert apply_size_factor(0.99999, 0.5, DEFAULT_QUANTITY_STEP, whole_only=False) == 0.49999
    assert apply_size_factor(3, 0.5, DEFAULT_QUANTITY_STEP, whole_only=True) == 1


# --- Properties: limits are never exceeded --------------------------------------------------

money = st.floats(min_value=10, max_value=100_000, allow_nan=False)
prices = st.floats(min_value=1, max_value=2_000, allow_nan=False)


@settings(max_examples=400, deadline=None)
@given(
    equity=money,
    cash_share=st.floats(min_value=0.01, max_value=1.0),
    entry=prices,
    stop_gap=st.floats(min_value=0.001, max_value=0.2),
    target_gap=st.floats(min_value=0.0, max_value=0.2),
    fractional=st.booleans(),
)
def test_sizing_never_exceeds_any_limit(
    equity: float,
    cash_share: float,
    entry: float,
    stop_gap: float,
    target_gap: float,
    fractional: bool,
) -> None:
    stop = entry * (1 - stop_gap)
    assume(stop > 0)
    cash = equity * cash_share
    result = size(
        equity=equity,
        cash=cash,
        entry_price=entry,
        stop_price=stop,
        target_price=entry * (1 + target_gap),
        fractional_allowed=fractional,
    )
    q = result.quantity
    assert q >= 0
    assert Decimal(str(q)) % DEFAULT_QUANTITY_STEP == 0
    if not fractional:
        assert q == int(q)
    if q > 0:
        assert q * (entry - stop) <= equity * 0.01 + 1e-6
        assert q * entry <= equity * 0.5 + 1e-6
        assert q * entry + TIGER.order_fee(q, price=entry, side="buy") <= cash + 1e-6
        assert q * entry >= 1.0 - 1e-9


# --- Same sizing in backtest and paper -------------------------------------------------------


def test_executor_uses_the_shared_sizer() -> None:
    broker = PaperBroker(1000, TIGER, slippage_bps=0)
    executor = TradeExecutor(broker, RiskEngine(), TIGER.with_profit_multiple(1.0), precision=5)
    result = executor.enter(
        "AAPL",
        entry_price=500,
        stop_price=495,
        take_profit=510,
        when=OPEN,
        data_age_seconds=0,
        halted=False,
        regime="CALM_TREND",
    )
    expected = size(target_price=510.0)
    assert result is not None
    assert result["quantity"] == pytest.approx(expected.quantity)


def test_backtest_uses_the_shared_sizer_with_the_position_cap() -> None:
    spec = StrategySpec.model_validate(
        {
            "name": "simple",
            "version": "1",
            "description": "test",
            "source": {"tool": "manual"},
            "timeframe": "1min",
            "universe": "default",
            "allowed_regimes": ["CALM_TREND"],
            "indicators": [{"id": "ma", "type": "SMA", "params": {"period": 2}}],
            "entry": [{"left": "close", "operator": ">", "right": "ma"}],
            "exit": {
                "stop_loss": {"type": "percent", "value": 0.001},
                "take_profit": {"type": "percent", "value": 0.5},
            },
            "side": "long",
        }
    )

    def bar(minute: int, close: float) -> dict[str, Any]:
        stamp = datetime(2024, 1, 3, 9, 30, tzinfo=ET) + timedelta(minutes=minute)
        return {
            "timestamp": stamp,
            "open": close,
            "high": close + 0.1,
            "low": close - 0.1,
            "close": close,
            "volume": 1000,
        }

    # One calm 2% rise at 09:35 (the first minute entries are allowed) instead
    # of a 20% jump: CALM_TREND, so the regime rule allows the entry (ROADMAP 11;
    # new data approved by the human 2026-12-09). Flat afterwards: one trade.
    bars = [bar(minute, 10) for minute in range(5)]
    bars.extend(bar(minute, 10.2) for minute in range(5, 381))
    report = run_backtest(spec, bars, starting_equity=1000, fees=FeeModel(), slippage_bps=0)
    assert report.trades == 1
    trade = report.trades_detail[0]
    # A tight 0.1% stop would size to 1000*0.01/0.01 = 1000 shares; the 50%
    # position cap limits it to 500/10 = 50 shares, as in paper.
    assert trade["quantity"] * trade["entry_price"] <= 500 + 1e-6
    expected = size(
        equity=1000.0,
        cash=1000.0,
        entry_price=trade["entry_price"],
        stop_price=trade["entry_price"] * 0.999,
        fees=FeeModel(),
        target_price=trade["entry_price"] * 1.5,
    )
    assert trade["quantity"] == pytest.approx(expected.quantity)


# --- Fractional eligibility (human decision 1a) -------------------------------------------------


def test_paper_treats_every_symbol_as_fractional_eligible() -> None:
    assert fractional_allowed("NVDA", live_mode=False, enabled=True) is True


def test_live_uses_only_confirmed_symbols_and_none_are_confirmed_yet() -> None:
    assert load_fractional_live_symbols() == frozenset()
    assert fractional_allowed("NVDA", live_mode=True, enabled=True) is False
    assert fractional_allowed("NVDA", live_mode=True, enabled=True, live_symbols={"NVDA"})


def test_fractional_disabled_globally_wins() -> None:
    assert fractional_allowed("NVDA", live_mode=False, enabled=False) is False


def test_live_executor_without_confirmed_symbols_sizes_whole_shares_only() -> None:
    broker = PaperBroker(1000, TIGER, slippage_bps=0)
    executor = TradeExecutor(broker, RiskEngine(), TIGER.with_profit_multiple(1.0), precision=5)
    result = executor.enter(
        "LLY",
        entry_price=600,
        stop_price=594,
        take_profit=700,
        when=OPEN,
        data_age_seconds=0,
        halted=False,
        regime="CALM_TREND",
        live_mode=True,
    )
    assert result is None  # 0.83 sh fits the cap, but live has no confirmed fractional symbols
    assert broker.positions() == {}


def test_settings_default_precision_is_five_decimals() -> None:
    assert Settings().fractional_precision == 5


# --- Partial-close rounding dust (AUDIT "Found later" 0.6) ------------------------------------


def test_partial_closes_leave_no_dust_position() -> None:
    broker = PaperBroker(1000, FeeModel(), slippage_bps=0)
    place(broker, "AAPL", "buy", 0.3, 10)
    place(broker, "AAPL", "sell", 0.1, 10)
    place(broker, "AAPL", "sell", 0.2, 10)  # 0.3 - 0.1 - 0.2 = 5.5e-17 in float
    assert broker.positions() == {}
    assert broker.closed_trades == 1


def test_close_within_rounding_of_the_position_is_allowed() -> None:
    broker = PaperBroker(1000, FeeModel(), slippage_bps=0)
    place(broker, "AAPL", "buy", 0.3, 10)
    place(broker, "AAPL", "sell", 0.1, 10)
    remaining = 0.3 - 0.1  # 0.19999999999999998
    place(broker, "AAPL", "sell", 0.2, 10)
    assert remaining != 0.2
    assert broker.positions() == {}

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from trading_bot.execution.paper import PaperBroker
from trading_bot.fees import FeeModel, size_position
from trading_bot.market import entry_time_allowed, flatten_due, is_trading_day, session_close
from trading_bot.risk.engine import RiskEngine, RiskLimits

ET = ZoneInfo("America/New_York")


def trading_time(hour=10, minute=0, day=3, month=1):
    return datetime(2024, month, day, hour, minute, tzinfo=ET)


def assess(risk, **overrides):
    values = {
        "symbol": "AAPL",
        "side": "long",
        "quantity": 1,
        "price": 10,
        "equity": 100,
        "daily_pnl": 0,
        "open_positions": {},
        "when": trading_time(),
        # Explicit fail-closed inputs (ROADMAP 0.4): same values as the old defaults.
        "data_age_seconds": 0.0,
        "halted": False,
        "fees_ok": True,
        "regime": "CALM_TREND",
    }
    values.update(overrides)
    return risk.assess_entry(**values)


def test_oversized_order_and_fee_hurdle_are_rejected():
    risk = RiskEngine(RiskLimits(max_stock_exposure_pct=0.1))
    assert assess(risk, quantity=2, price=10)[0] is False
    fees = FeeModel(minimum_per_order_usd=1, profit_to_fee_multiple=2)
    assert fees.profitable_after_fees(0.5, 1) is False


def test_fractional_sizing_and_whole_share_zero_fallback():
    assert size_position(100, 10, 9.5, fractional=True, precision=2) == 2.0
    assert size_position(10, 100, 90, fractional=False) == 0


def test_daily_loss_and_kill_switch_halt_new_trades():
    risk = RiskEngine()
    assert assess(risk, daily_pnl=-3)[0] is False
    risk.kill_switch = True
    assert assess(risk)[0] is False


def test_entry_windows_and_session_calendar():
    assert not entry_time_allowed(trading_time(9, 34))
    assert entry_time_allowed(trading_time(9, 35))
    assert not entry_time_allowed(trading_time(15, 30))
    assert session_close(datetime(2024, 7, 3).date()).hour == 13
    assert not is_trading_day(datetime(2024, 12, 25).date())
    assert flatten_due(trading_time(15, 50))


def test_short_orders_are_disabled_and_live_gates_are_independent():
    assert assess(RiskEngine(allow_shorts=False), side="short", shorts_ready=True)[0] is False
    risk = RiskEngine(allow_shorts=True)
    approved_base = {
        "side": "short",
        "shorts_ready": True,
        "live_mode": True,
        "margin_account": True,
        "shorts_paper_stage_passed": True,
        "shortable": True,
        "earnings_clear": True,
    }
    assert (
        assess(risk, equity=1999, **{**approved_base, "shorts_paper_stage_passed": False})[0]
        is False
    )
    assert assess(risk, equity=1999, **approved_base)[0] is False
    assert assess(risk, equity=3000, **{**approved_base, "margin_account": False})[0] is False
    assert (
        assess(risk, equity=3000, **{**approved_base, "shorts_paper_stage_passed": False})[0]
        is False
    )


def test_paper_broker_long_round_trip_is_net_of_fees():
    broker = PaperBroker(1000, FeeModel(minimum_per_order_usd=1), slippage_bps=0)
    broker.submit_market_order("AAPL", "buy", 2, 10)
    broker.submit_market_order("AAPL", "sell", 2, 12)
    assert broker.realized_pnl == pytest.approx(2)
    assert broker.total_fees == 2
    assert broker.equity() == pytest.approx(1002)


def test_whole_share_broker_rejects_fractional_and_short():
    broker = PaperBroker(100, fractional_shares=False)
    with pytest.raises(ValueError):
        broker.submit_market_order("AAPL", "buy", 0.5, 10)
    with pytest.raises(ValueError):
        broker.submit_market_order("AAPL", "short", 1, 10)


@pytest.mark.parametrize(
    "limits",
    [
        {"risk_per_trade_pct": 0},
        {"daily_loss_limit_pct": float("nan")},
        {"max_drawdown_pct": 1.1},
        {"max_stock_exposure_pct": -0.1},
        {"max_open_positions": 0},
        {"short_margin_minimum": -1},
    ],
)
def test_risk_limits_reject_invalid_configuration(limits):
    with pytest.raises(ValueError):
        RiskLimits(**limits)


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"quantity": float("nan")}, "non-finite risk input"),
        ({"data_age_seconds": -1}, "invalid market data age"),
        ({"data_stale_seconds": -1}, "invalid market data age"),
        ({"open_positions": {"MSFT": float("nan")}}, "invalid position exposure"),
        ({"when": None}, "invalid market timestamp"),
        ({"when": trading_time(8)}, "market is closed"),
        ({"when": trading_time(15, 30)}, "entry blocked by intraday time window"),
        ({"quantity": 0}, "invalid order size or price"),
        ({"side": "unknown"}, "unsupported order side"),
    ],
)
def test_risk_rejects_invalid_or_disallowed_entry_inputs(overrides, reason):
    assert assess(RiskEngine(), **overrides) == (False, reason)


def test_risk_rejects_position_count_and_exposure_limits():
    position_limited = RiskEngine(RiskLimits(max_open_positions=1))
    assert (
        assess(position_limited, open_positions={"MSFT": 10})[1] == "maximum open positions reached"
    )
    assert assess(RiskEngine(), open_positions={"AAPL": 50})[1] == "maximum stock exposure exceeded"


def test_short_entries_require_broker_and_earnings_clearance():
    risk = RiskEngine(allow_shorts=True)
    assert (
        assess(risk, side="short", shorts_ready=True)[1]
        == "broker has not confirmed the symbol is shortable"
    )
    assert (
        assess(risk, side="short", shorts_ready=True, shortable=True)[1]
        == "earnings restriction has not been cleared"
    )


def test_fee_model_rejects_bad_inputs_and_applies_fee_floor():
    with pytest.raises(ValueError):
        FeeModel(per_share_usd=-0.01)
    fees = FeeModel(minimum_per_order_usd=1, per_share_usd=0.1)
    assert fees.order_fee(-2) == pytest.approx(1)
    assert fees.round_trip_fee(20) == pytest.approx(4)
    assert fees.profitable_after_fees(float("nan"), 1) is False
    assert fees.profitable_after_fees(2, -1) is False


def test_paper_broker_handles_short_cover_and_rejects_invalid_close():
    broker = PaperBroker(1000, FeeModel(minimum_per_order_usd=1), slippage_bps=0, allow_shorts=True)
    broker.submit_market_order("AAPL", "short", 2, 10)
    with pytest.raises(ValueError, match="exceeds"):
        broker.submit_market_order("AAPL", "cover", 3, 8)
    broker.submit_market_order("AAPL", "cover", 2, 8)
    assert broker.positions() == {}
    assert broker.realized_pnl == pytest.approx(2)
    assert broker.closed_trades == 1


@pytest.mark.parametrize(
    "values",
    [
        (float("nan"), 10, 9, 0.01),
        (100, 0, 0, 0.01),
        (100, 10, 10, 0.01),
    ],
)
def test_position_sizing_rejects_invalid_risk_inputs(values):
    assert size_position(*values) == 0


def test_short_trailing_stop_only_moves_toward_profit():
    broker = PaperBroker(1000, slippage_bps=0, allow_shorts=True)
    broker.submit_market_order("AAPL", "short", 1, 10)
    broker.set_trailing_stop("AAPL", 11)
    broker.set_trailing_stop("AAPL", 10)
    broker.set_trailing_stop("AAPL", 12)
    assert broker.positions_by_symbol["AAPL"].trailing_stop == 10


def test_paper_broker_marks_and_reports_unrealized_pnl():
    broker = PaperBroker(1000, FeeModel(minimum_per_order_usd=1), slippage_bps=0)
    broker.submit_market_order("AAPL", "buy", 2, 10)
    broker.mark("AAPL", 12)
    assert broker.unrealized_pnl() == pytest.approx(3)
    with pytest.raises(ValueError, match="Mark price"):
        broker.mark("AAPL", 0)

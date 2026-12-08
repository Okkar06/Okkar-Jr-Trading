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

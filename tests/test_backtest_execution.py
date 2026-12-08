from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from trading_bot.backtest.engine import run_backtest
from trading_bot.execution.engine import TradeExecutor
from trading_bot.execution.paper import PaperBroker
from trading_bot.fees import FeeModel
from trading_bot.risk.engine import RiskEngine
from trading_bot.strategies.spec_engine import StrategySpec

ET = ZoneInfo("America/New_York")


def spec():
    return StrategySpec.model_validate(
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
                "stop_loss": {"type": "percent", "value": 0.1},
                "take_profit": {"type": "percent", "value": 0.5},
            },
            "side": "long",
        }
    )


def bar(minute, close, day=3):
    timestamp = datetime(2024, 1, day, 9, 30, tzinfo=ET) + timedelta(minutes=minute)
    return {
        "timestamp": timestamp,
        "open": close,
        "high": close + 0.1,
        "low": close - 0.1,
        "close": close,
        "volume": 1000,
    }


def test_backtest_blocks_last_entry_window_and_flattens_intraday():
    late_bars = [bar(359, 10), bar(360, 10), bar(361, 12), bar(362, 12)]
    assert run_backtest(spec(), late_bars).trades == 0

    intraday_bars = [bar(0, 10), bar(1, 10), bar(2, 12), bar(3, 10)]
    intraday_bars.extend(bar(minute, 12) for minute in range(4, 381))
    result = run_backtest(spec(), intraday_bars, starting_equity=1000, fees=FeeModel())
    assert result.trades == 1
    assert result.trades_detail[0]["exit_time"].endswith("15:50:00-05:00")


def test_trailing_stop_only_moves_in_profitable_direction_and_partial_close_is_safe():
    broker = PaperBroker(1000, FeeModel(minimum_per_order_usd=1), slippage_bps=0)
    broker.submit_market_order("AAPL", "buy", 2, 10)
    broker.set_trailing_stop("AAPL", 9.5)
    broker.set_trailing_stop("AAPL", 11)
    broker.set_trailing_stop("AAPL", 10)
    assert broker.positions_by_symbol["AAPL"].trailing_stop == 11
    broker.submit_market_order("AAPL", "sell", 1, 11)
    assert broker.positions()["AAPL"] == 1
    broker.submit_market_order("AAPL", "sell", 1, 11)
    assert broker.positions() == {}
    assert broker.closed_trades == 1


def test_executor_never_submits_when_risk_or_regime_blocks_order():
    broker = PaperBroker(1000)
    executor = TradeExecutor(broker, RiskEngine(), FeeModel(minimum_per_order_usd=1))
    refused = executor.enter(
        "AAPL",
        entry_price=100,
        stop_price=99,
        take_profit=101,
        when=datetime(2024, 1, 3, 8, 0, tzinfo=ET),
        daily_pnl=0,
        exposures={},
    )
    assert refused is None
    assert broker.positions() == {}
    refused = executor.enter(
        "AAPL",
        entry_price=100,
        stop_price=99,
        take_profit=110,
        when=datetime(2024, 1, 3, 10, 0, tzinfo=ET),
        daily_pnl=0,
        exposures={},
        regime="CRASH",
    )
    assert refused is None
    assert broker.positions() == {}


def test_executor_flattens_and_alerts_after_failed_close():
    broker = PaperBroker(1000)
    broker.submit_market_order("AAPL", "buy", 1, 10)
    alerts = []
    executor = TradeExecutor(broker, RiskEngine(), FeeModel(), alert=alerts.append)
    with pytest.raises(KeyError):
        executor.flatten(datetime(2024, 1, 3, 15, 50, tzinfo=ET), {})
    assert broker.positions()["AAPL"] == 1
    assert alerts and "after 3 attempts" in alerts[0]

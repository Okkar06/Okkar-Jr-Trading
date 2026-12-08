from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from trading_bot.backtest.engine import run_backtest
from trading_bot.execution.engine import TradeExecutor
from trading_bot.execution.flatten import FlattenError
from trading_bot.execution.paper import PaperBroker
from trading_bot.execution.tiger import TigerBroker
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
        data_age_seconds=0,
        halted=False,
        regime="CALM_TREND",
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
        data_age_seconds=0,
        halted=False,
        regime="CRASH",
    )
    assert refused is None
    assert broker.positions() == {}


def test_executor_flattens_and_alerts_after_failed_close():
    broker = PaperBroker(1000)
    broker.submit_market_order("AAPL", "buy", 1, 10)
    alerts = []
    executor = TradeExecutor(broker, RiskEngine(), FeeModel(), alert=alerts.append)
    # FlattenError (ROADMAP 0.5) replaces the raw KeyError; approved by the human.
    with pytest.raises(FlattenError):
        executor.flatten(datetime(2024, 1, 3, 15, 50, tzinfo=ET), {})
    assert broker.positions()["AAPL"] == 1
    assert alerts and "after 3 attempts" in alerts[0]


def test_executor_enforces_trade_limit_and_resets_the_day():
    broker = PaperBroker(1000, slippage_bps=0)
    executor = TradeExecutor(broker, RiskEngine(), FeeModel(), max_trades_per_day=1)
    args = {
        "entry_price": 100,
        "stop_price": 96,
        "take_profit": 110,
        "when": datetime(2024, 1, 3, 10, 0, tzinfo=ET),
        "daily_pnl": 0,
        "exposures": {},
        "data_age_seconds": 0,
        "halted": False,
        "regime": "CALM_TREND",
    }
    assert executor.enter("AAPL", **args) is not None
    assert executor.enter("MSFT", **args) is None
    assert executor.trades_today == 1

    broker.daily_pnl = 12
    executor.reset_day()
    assert executor.trades_today == 0
    assert broker.daily_pnl == 0


def test_executor_rejects_below_minimum_fractional_order_value():
    broker = PaperBroker(1000, slippage_bps=0)
    executor = TradeExecutor(broker, RiskEngine(), FeeModel(), fractional_min_order_value=1000)
    result = executor.enter(
        "AAPL",
        entry_price=100,
        stop_price=96,
        take_profit=110,
        when=datetime(2024, 1, 3, 10, 0, tzinfo=ET),
        daily_pnl=0,
        exposures={},
        data_age_seconds=0,
        halted=False,
        regime="CALM_TREND",
    )
    assert result is None
    assert broker.positions() == {}


def test_executor_fails_closed_when_broker_submission_raises(monkeypatch):
    broker = PaperBroker(1000, slippage_bps=0)
    executor = TradeExecutor(broker, RiskEngine(), FeeModel())

    def fail_order(*args, **kwargs):
        raise OSError("broker unavailable")

    monkeypatch.setattr(broker, "submit_market_order", fail_order)
    result = executor.enter(
        "AAPL",
        entry_price=100,
        stop_price=96,
        take_profit=110,
        when=datetime(2024, 1, 3, 10, 0, tzinfo=ET),
        daily_pnl=0,
        exposures={},
        data_age_seconds=0,
        halted=False,
        regime="CALM_TREND",
    )
    assert result is None
    assert executor.trades_today == 0


@pytest.mark.parametrize(
    ("side", "stop", "target", "bar", "expected_order"),
    [
        ("buy", 95, 110, {"close": 109, "high": 111, "low": 99}, "sell"),
        ("buy", 95, 110, {"close": 94, "high": 100, "low": 94}, "sell"),
        ("short", 105, 90, {"close": 91, "high": 101, "low": 89}, "cover"),
        ("short", 105, 90, {"close": 106, "high": 106, "low": 99}, "cover"),
    ],
)
def test_manage_bar_closes_long_and_short_protective_levels(
    side, stop, target, bar, expected_order
):
    broker = PaperBroker(1000, slippage_bps=0, allow_shorts=True)
    broker.submit_market_order("AAPL", side, 1, 100, stop_loss=stop, take_profit=target)
    executor = TradeExecutor(broker, RiskEngine(), FeeModel())
    result = executor.manage_bar("AAPL", bar, next_bar_open=100)
    assert result is not None
    assert result["side"] == expected_order
    assert broker.positions() == {}


def test_manage_bar_ignores_symbols_without_positions():
    executor = TradeExecutor(PaperBroker(1000), RiskEngine(), FeeModel())
    assert executor.manage_bar("AAPL", {"close": 100, "high": 101, "low": 99}, 100) is None


def test_executor_retries_transient_close_failure(monkeypatch):
    broker = PaperBroker(1000, slippage_bps=0)
    broker.submit_market_order("AAPL", "buy", 1, 100, take_profit=110)
    executor = TradeExecutor(broker, RiskEngine(), FeeModel())
    submit = broker.submit_market_order
    attempts = 0

    def fail_once(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise OSError("temporary broker error")
        return submit(*args, **kwargs)

    monkeypatch.setattr(broker, "submit_market_order", fail_once)
    result = executor.manage_bar("AAPL", {"close": 110, "high": 111, "low": 109}, next_bar_open=110)
    assert attempts == 2
    assert result is not None
    assert result["side"] == "sell"
    assert broker.positions() == {}


def test_executor_emergency_flattens_when_drawdown_kill_switch_trips():
    broker = PaperBroker(1000, slippage_bps=0)
    broker.submit_market_order("AAPL", "buy", 10, 100)
    executor = TradeExecutor(broker, RiskEngine(), FeeModel())
    broker.mark("AAPL", 80)

    result = executor.enter(
        "MSFT",
        entry_price=100,
        stop_price=96,
        take_profit=110,
        when=datetime(2024, 1, 3, 10, 0, tzinfo=ET),
        daily_pnl=0,
        exposures={},
        data_age_seconds=0,
        halted=False,
        regime="CALM_TREND",
    )
    assert result is None
    assert broker.positions() == {}
    assert executor.risk.kill_switch is True


def test_executor_flatten_skips_before_time_then_closes_all_sides():
    broker = PaperBroker(1000, slippage_bps=0, allow_shorts=True)
    broker.submit_market_order("LONG", "buy", 1, 10)
    broker.submit_market_order("SHORT", "short", 1, 10)
    executor = TradeExecutor(broker, RiskEngine(allow_shorts=True), FeeModel())
    before_flatten = datetime(2024, 1, 3, 15, 49, tzinfo=ET)
    assert executor.flatten(before_flatten, {"LONG": 10, "SHORT": 10}) == []
    assert set(broker.positions()) == {"LONG", "SHORT"}

    due = datetime(2024, 1, 3, 15, 50, tzinfo=ET)
    fills = executor.flatten(due, {"LONG": 10, "SHORT": 10})
    assert {fill["side"] for fill in fills} == {"sell", "cover"}
    assert broker.positions() == {}


def test_paper_broker_validates_orders_and_flattens_short_positions():
    with pytest.raises(ValueError, match="Starting cash"):
        PaperBroker(float("nan"))
    with pytest.raises(ValueError, match="Slippage"):
        PaperBroker(slippage_bps=-1)

    broker = PaperBroker(100, slippage_bps=0, allow_shorts=True)
    with pytest.raises(ValueError, match="Unsupported"):
        broker.submit_market_order("AAPL", "hold", 1, 10)
    with pytest.raises(ValueError, match="positive"):
        broker.submit_market_order("AAPL", "buy", 0, 10)
    with pytest.raises(ValueError, match="Insufficient cash"):
        broker.submit_market_order("AAPL", "buy", 11, 10)
    with pytest.raises(ValueError, match="existing position"):
        broker.submit_market_order("AAPL", "sell", 1, 10)

    broker.submit_market_order("MSFT", "short", 1, 10)
    with pytest.raises(ValueError, match="Adding to existing"):
        broker.submit_market_order("MSFT", "short", 1, 10)
    fills = broker.flatten_all({"MSFT": 10})
    assert fills[0]["side"] == "cover"
    assert broker.positions() == {}


def test_tiger_adapter_remains_disabled_until_sdk_is_verified():
    broker = TigerBroker()
    with pytest.raises(NotImplementedError):
        broker.account()
    with pytest.raises(NotImplementedError):
        broker.positions()
    with pytest.raises(NotImplementedError):
        broker.quotes(["AAPL"])
    with pytest.raises(RuntimeError, match="disabled"):
        broker.submit_market_order("AAPL", "buy", 1, 100)

    for live_enabled, confirm_live in [(False, False), (True, False), (False, True)]:
        guarded = TigerBroker(live_enabled, confirm_live)
        with pytest.raises(RuntimeError, match="LIVE_TRADING"):
            guarded.require_live_guards()
    with pytest.raises(RuntimeError, match="remains disabled"):
        TigerBroker(True, True).require_live_guards()

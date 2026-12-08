"""Red line: flatten ALL positions at the configured time; retry and alert on
failure. One symbol that cannot be closed must never stop the others from
being closed.

See docs/handoff/005-flatten-all-positions.md (ROADMAP 0.5).
"""

from datetime import datetime
from typing import Any

import pytest

from tests.order_helpers import place
from trading_bot.execution.engine import TradeExecutor
from trading_bot.execution.flatten import FlattenError, close_all
from trading_bot.execution.paper import PaperBroker
from trading_bot.fees import FeeModel
from trading_bot.market import ET
from trading_bot.risk.engine import RiskEngine, RiskLimits

FLATTEN_TIME = datetime(2024, 1, 3, 15, 50, tzinfo=ET)
BEFORE_FLATTEN = datetime(2024, 1, 3, 15, 49, tzinfo=ET)
SYMBOLS = ("AAPL", "MSFT", "NVDA")


class FlakyBroker(PaperBroker):
    """PaperBroker whose closing orders for some symbols always fail."""

    def __init__(self, failing: set[str]) -> None:
        super().__init__(10_000, slippage_bps=0)
        self.failing = failing
        self.close_attempts: dict[str, int] = {}

    def _fill(
        self, symbol: str, side: str, quantity: float, next_bar_open: float, **kwargs: Any
    ) -> dict[str, Any]:
        if side in {"sell", "cover"}:
            self.close_attempts[symbol] = self.close_attempts.get(symbol, 0) + 1
            if symbol in self.failing:
                raise ConnectionError(f"broker rejected close for {symbol}")
        return super()._fill(symbol, side, quantity, next_bar_open, **kwargs)


def open_three(broker: PaperBroker) -> dict[str, float]:
    for symbol in SYMBOLS:
        place(broker, symbol, "buy", 1, 100)
    return dict.fromkeys(SYMBOLS, 101.0)


def executor_for(broker: PaperBroker, alert: Any) -> TradeExecutor:
    return TradeExecutor(broker, RiskEngine(), FeeModel(), alert=alert)


# --- End-of-day flatten -------------------------------------------------------------


def test_one_failing_symbol_does_not_stop_the_others() -> None:
    broker = FlakyBroker(failing={"MSFT"})
    prices = open_three(broker)
    alerts: list[str] = []
    executor = executor_for(broker, alerts.append)

    with pytest.raises(FlattenError) as raised:
        executor.flatten(FLATTEN_TIME, prices)

    assert broker.positions() == {"MSFT": 1}
    assert set(raised.value.failures) == {"MSFT"}
    assert isinstance(raised.value.__cause__, ConnectionError)
    assert broker.close_attempts == {"AAPL": 1, "MSFT": 3, "NVDA": 1}
    assert len(alerts) == 1
    assert "MSFT" in alerts[0] and "after 3 attempts" in alerts[0]
    assert "AAPL" not in alerts[0] and "NVDA" not in alerts[0]


def test_failed_flatten_turns_on_the_kill_switch() -> None:
    broker = FlakyBroker(failing={"MSFT"})
    prices = open_three(broker)
    executor = executor_for(broker, None)
    with pytest.raises(FlattenError):
        executor.flatten(FLATTEN_TIME, prices)
    assert executor.risk.kill_switch is True


def test_every_symbol_failing_is_reported_in_one_alert() -> None:
    broker = FlakyBroker(failing=set(SYMBOLS))
    prices = open_three(broker)
    alerts: list[str] = []
    with pytest.raises(FlattenError) as raised:
        executor_for(broker, alerts.append).flatten(FLATTEN_TIME, prices)
    assert set(raised.value.failures) == set(SYMBOLS)
    assert len(alerts) == 1
    assert all(symbol in alerts[0] for symbol in SYMBOLS)


def test_missing_price_for_one_symbol_still_closes_the_others() -> None:
    broker = PaperBroker(10_000, slippage_bps=0)
    prices = open_three(broker)
    del prices["NVDA"]
    with pytest.raises(FlattenError) as raised:
        executor_for(broker, None).flatten(FLATTEN_TIME, prices)
    assert broker.positions() == {"NVDA": 1}
    assert set(raised.value.failures) == {"NVDA"}


def test_a_broken_alert_channel_cannot_stop_flattening() -> None:
    def broken_alert(message: str) -> None:
        raise NotImplementedError("Telegram delivery is a stub")

    broker = FlakyBroker(failing={"AAPL"})
    prices = open_three(broker)
    with pytest.raises(FlattenError):
        executor_for(broker, broken_alert).flatten(FLATTEN_TIME, prices)
    assert broker.positions() == {"AAPL": 1}


def test_all_closed_means_no_alert_and_kill_switch_unchanged() -> None:
    broker = PaperBroker(10_000, slippage_bps=0)
    prices = open_three(broker)
    alerts: list[str] = []
    executor = executor_for(broker, alerts.append)
    fills = executor.flatten(FLATTEN_TIME, prices)
    assert {fill["symbol"] for fill in fills} == set(SYMBOLS)
    assert broker.positions() == {}
    assert alerts == []
    assert executor.risk.kill_switch is False


def test_nothing_happens_before_flatten_time() -> None:
    broker = PaperBroker(10_000, slippage_bps=0)
    prices = open_three(broker)
    assert executor_for(broker, None).flatten(BEFORE_FLATTEN, prices) == []
    assert set(broker.positions()) == set(SYMBOLS)


# --- Emergency flatten (drawdown kill switch) ---------------------------------------


def test_emergency_flatten_closes_every_symbol_it_can() -> None:
    broker = FlakyBroker(failing={"MSFT"})
    open_three(broker)
    alerts: list[str] = []
    executor = TradeExecutor(
        broker, RiskEngine(RiskLimits(max_drawdown_pct=0.01)), FeeModel(), alert=alerts.append
    )
    for symbol in SYMBOLS:
        broker.mark(symbol, 50)  # deep loss: trips the drawdown kill switch on next entry

    with pytest.raises(FlattenError) as raised:
        executor.enter(
            "AAPL",
            entry_price=50,
            stop_price=49,
            take_profit=60,
            when=datetime(2024, 1, 3, 10, 0, tzinfo=ET),
            daily_pnl=0,
            exposures={},
            data_age_seconds=0,
            halted=False,
            regime="CALM_TREND",
        )

    assert broker.positions() == {"MSFT": 1}
    assert set(raised.value.failures) == {"MSFT"}
    assert executor.risk.kill_switch is True
    assert len(alerts) == 1 and "MSFT" in alerts[0]


# --- PaperBroker.flatten_all --------------------------------------------------------


def test_paper_flatten_all_closes_every_symbol_it_can() -> None:
    broker = FlakyBroker(failing={"NVDA"})
    prices = open_three(broker)
    alerts: list[str] = []
    with pytest.raises(FlattenError) as raised:
        broker.flatten_all(prices, risk=RiskEngine(), alert=alerts.append)
    assert broker.positions() == {"NVDA": 1}
    assert set(raised.value.failures) == {"NVDA"}
    assert len(alerts) == 1


def test_paper_flatten_all_success_returns_every_fill() -> None:
    broker = PaperBroker(10_000, slippage_bps=0)
    prices = open_three(broker)
    fills = broker.flatten_all(prices, risk=RiskEngine())
    assert [fill["symbol"] for fill in fills] == list(SYMBOLS)
    assert broker.positions() == {}


# --- Invalid retry count can never turn flatten into a silent no-op -----------------


@pytest.mark.parametrize("attempts", [0, -1])
def test_close_all_rejects_non_positive_attempts(attempts: int) -> None:
    calls: list[str] = []

    def close(symbol: str, side: str, quantity: float) -> dict[str, Any]:
        calls.append(symbol)
        return {"symbol": symbol}

    with pytest.raises(ValueError, match="attempts must be at least 1"):
        close_all({"AAPL": 1.0}, close, attempts=attempts)
    assert calls == []

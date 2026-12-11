"""ROADMAP 8 (SAFETY): one conservative exit rule for paper and backtest.

- A bar that opens past the stop (or target) fills at the open, not the level.
- A bar touching both the stop and the target exits at the stop.
- The trailing stop is set at entry, ratchets only toward profit, and moves
  only after the bar's exit check.
- Paper and backtest give the same exit price on the same bars.
- Malformed bars fail closed.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from tests.order_helpers import approved, place
from trading_bot.backtest import engine as backtest_engine
from trading_bot.backtest.engine import run_backtest
from trading_bot.execution import engine as executor_engine
from trading_bot.execution.engine import TradeExecutor
from trading_bot.execution.exits import exit_trigger, ratchet_trailing_stop
from trading_bot.execution.paper import PaperBroker, client_order_id
from trading_bot.fees import FeeModel
from trading_bot.market import ET
from trading_bot.risk.approval import verify
from trading_bot.risk.engine import RiskEngine
from trading_bot.strategies.spec_engine import StrategySpec

SLIPPAGE_BPS = 5.0
SELL = 1 - SLIPPAGE_BPS / 10_000
BUY = 1 + SLIPPAGE_BPS / 10_000


def ohlc(o: float, h: float, low: float, c: float, minute: int = 0) -> dict[str, Any]:
    when = datetime(2024, 1, 3, 10, 0, tzinfo=ET) + timedelta(minutes=minute)
    return {"timestamp": when, "open": o, "high": h, "low": low, "close": c, "volume": 1000}


# --- The rule itself ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("direction", "bar", "stop", "target", "expected"),
    [
        # Gap through the stop: filled at the (worse) open.
        ("long", ohlc(9.0, 9.2, 8.9, 9.1), 9.9, 16.0, ("stop", 9.0, True)),
        ("short", ohlc(12.0, 12.2, 11.9, 12.1), 11.0, 5.0, ("stop", 12.0, True)),
        # Gap through the target: a resting limit fills at the open.
        ("long", ohlc(17.0, 17.2, 16.9, 17.1), 9.9, 16.0, ("target", 17.0, True)),
        ("short", ohlc(4.0, 4.2, 3.9, 4.1), 11.0, 5.0, ("target", 4.0, True)),
        # One bar touches both: the stop wins (we cannot tell which came first).
        ("long", ohlc(11.0, 17.0, 9.0, 11.0), 9.9, 16.0, ("stop", 9.9, False)),
        ("short", ohlc(8.0, 12.0, 4.0, 8.0), 11.0, 5.0, ("stop", 11.0, False)),
        # A touched level fills at its price.
        ("long", ohlc(11.0, 11.2, 9.8, 10.0), 9.9, 16.0, ("stop", 9.9, False)),
        ("long", ohlc(11.0, 16.5, 10.9, 16.0), 9.9, 16.0, ("target", 16.0, False)),
        ("short", ohlc(8.0, 8.2, 4.8, 5.0), 11.0, 5.0, ("target", 5.0, False)),
        # Nothing touched.
        ("long", ohlc(11.0, 11.5, 10.5, 11.2), 9.9, 16.0, None),
        ("long", ohlc(11.0, 20.0, 1.0, 11.2), None, None, None),
    ],
)
def test_exit_rule(
    direction: Any, bar: dict[str, Any], stop: float, target: float, expected: Any
) -> None:
    trigger = exit_trigger(direction, bar, stop=stop, target=target)
    if expected is None:
        assert trigger is None
    else:
        assert trigger is not None
        assert (trigger.reason, trigger.price, trigger.gapped) == expected


@pytest.mark.parametrize(
    "bar",
    [
        {"high": 11, "low": 9, "close": 10},  # no open
        {"open": float("nan"), "high": 11, "low": 9, "close": 10},
        {"open": 10, "high": 11, "low": 9, "close": float("inf")},
        {"open": 0, "high": 11, "low": 0, "close": 10},
        {"open": 10, "high": 9, "low": 9, "close": 10},  # high below open
        {"open": 10, "high": 11, "low": 10.5, "close": 10.6},  # low above open
        {"open": "x", "high": 11, "low": 9, "close": 10},
    ],
)
def test_malformed_bars_fail_closed(bar: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        exit_trigger("long", bar, stop=9.5, target=12)
    broker = PaperBroker(1000, slippage_bps=0)
    place(broker, "AAPL", "buy", 1, 10, stop_loss=9.5, take_profit=12)
    with pytest.raises(ValueError):
        TradeExecutor(broker, RiskEngine(), FeeModel()).manage_bar("AAPL", bar)
    assert broker.positions() == {"AAPL": 1}  # nothing was guessed


@pytest.mark.parametrize("level", [float("nan"), 0.0, -1.0])
def test_invalid_levels_and_distances_fail_closed(level: float) -> None:
    bar = ohlc(10, 11, 9, 10)
    with pytest.raises(ValueError):
        exit_trigger("long", bar, stop=level, target=None)
    with pytest.raises(ValueError):
        exit_trigger("long", bar, stop=None, target=level)
    with pytest.raises(ValueError):
        ratchet_trailing_stop("long", None, bar, level)


def test_unknown_direction_fails_closed() -> None:
    with pytest.raises(ValueError):
        exit_trigger("sideways", ohlc(10, 11, 9, 10), stop=9, target=12)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        ratchet_trailing_stop("sideways", None, ohlc(10, 11, 9, 10), 1)  # type: ignore[arg-type]


def test_trailing_stop_only_moves_toward_profit() -> None:
    assert ratchet_trailing_stop("long", 10.0, ohlc(11, 12, 10.5, 11.5), 1.0) == 11.0
    assert ratchet_trailing_stop("long", 11.0, ohlc(10, 10.5, 9.5, 10), 1.0) == 11.0
    assert ratchet_trailing_stop("short", 10.0, ohlc(9, 9.5, 8.0, 8.5), 1.0) == 9.0
    assert ratchet_trailing_stop("short", 9.0, ohlc(10, 11, 9.5, 10), 1.0) == 9.0
    assert ratchet_trailing_stop("long", None, ohlc(11, 12, 10.5, 11.5), 1.0) == 11.0


def test_paper_and_backtest_share_the_exit_rule() -> None:
    assert backtest_engine.exit_trigger is executor_engine.exit_trigger is exit_trigger
    assert backtest_engine.ratchet_trailing_stop is executor_engine.ratchet_trailing_stop


# --- Paper broker -------------------------------------------------------------------------


def paper(trailing_distance: float | None = None) -> tuple[PaperBroker, TradeExecutor, float]:
    broker = PaperBroker(1000, slippage_bps=SLIPPAGE_BPS, allow_shorts=True)
    executor = TradeExecutor(broker, RiskEngine(allow_shorts=True), FeeModel())
    fill = 11.0 * BUY
    place(
        broker,
        "AAPL",
        "buy",
        1,
        11.0,
        stop_loss=fill * 0.9,
        take_profit=fill * 1.5,
        trailing_distance=trailing_distance,
    )
    return broker, executor, fill


def test_paper_gap_through_stop_fills_at_the_open_not_the_stop() -> None:
    broker, executor, _ = paper()
    result = executor.manage_bar("AAPL", ohlc(9.0, 9.2, 8.9, 9.1))
    assert result is not None
    assert result["fill_price"] == pytest.approx(9.0 * SELL)  # stop was 9.9
    assert broker.positions() == {}


def test_paper_bar_touching_stop_and_target_exits_at_the_stop() -> None:
    broker, executor, fill = paper()
    result = executor.manage_bar("AAPL", ohlc(11.0, 20.0, 9.0, 11.0))
    assert result is not None
    assert result["fill_price"] == pytest.approx(fill * 0.9 * SELL)
    assert broker.realized_pnl < 0


def test_paper_short_gap_through_stop_fills_at_the_open() -> None:
    broker = PaperBroker(1000, slippage_bps=0, allow_shorts=True)
    executor = TradeExecutor(broker, RiskEngine(allow_shorts=True), FeeModel())
    place(broker, "AAPL", "short", 1, 10.0, stop_loss=11.0, take_profit=5.0)
    result = executor.manage_bar("AAPL", ohlc(12.0, 12.5, 11.8, 12.2))
    assert result is not None
    assert result["side"] == "cover"
    assert result["fill_price"] == 12.0


def test_paper_trailing_stop_is_set_at_entry_and_ratchets_after_the_bar() -> None:
    broker, executor, fill = paper(trailing_distance=0.5)
    position = broker.positions_by_symbol["AAPL"]
    assert position.trailing_stop == pytest.approx(fill - 0.5)
    # High 12 would lift the stop to 11.5, above this bar's low of 11.1. The
    # exit check runs first with the old stop, so this bar does not exit.
    assert executor.manage_bar("AAPL", ohlc(11.2, 12.0, 11.1, 11.9)) is None
    assert position.trailing_stop == pytest.approx(11.5)
    # A lower high never lowers it.
    assert executor.manage_bar("AAPL", ohlc(11.9, 11.95, 11.6, 11.7)) is None
    assert position.trailing_stop == pytest.approx(11.5)
    result = executor.manage_bar("AAPL", ohlc(11.7, 11.8, 11.4, 11.45))
    assert result is not None
    assert result["fill_price"] == pytest.approx(11.5 * SELL)


def test_short_trailing_stop_ratchets_down() -> None:
    broker = PaperBroker(1000, slippage_bps=0, allow_shorts=True)
    executor = TradeExecutor(broker, RiskEngine(allow_shorts=True), FeeModel())
    place(broker, "AAPL", "short", 1, 10.0, stop_loss=11.0, take_profit=5.0, trailing_distance=0.5)
    position = broker.positions_by_symbol["AAPL"]
    assert position.trailing_stop == 10.5
    assert position.active_stop() == 10.5  # tighter than the fixed 11.0
    assert executor.manage_bar("AAPL", ohlc(9.8, 9.9, 9.0, 9.2)) is None
    assert position.trailing_stop == 9.5
    result = executor.manage_bar("AAPL", ohlc(9.2, 9.6, 9.1, 9.5))
    assert result is not None and result["fill_price"] == 9.5


def test_trailing_distance_is_part_of_the_signed_order() -> None:
    order = approved("AAPL", "buy", 1, stop_loss=9, take_profit=12, trailing_distance=0.5)
    assert verify(order).trailing_distance == 0.5
    with pytest.raises(PermissionError):
        verify(replace(order, trailing_distance=5.0))  # altered after signing
    with pytest.raises(PermissionError):
        approved("AAPL", "buy", 1, trailing_distance=-1)
    with pytest.raises(PermissionError):
        approved("AAPL", "buy", 1, trailing_distance=float("nan"))
    with pytest.raises(PermissionError):
        approved("AAPL", "sell", 1, trailing_distance=0.5)  # exits carry none


def test_executor_passes_trailing_distance_through_the_risk_engine() -> None:
    broker = PaperBroker(1000, slippage_bps=0)
    executor = TradeExecutor(broker, RiskEngine(), FeeModel())
    result = executor.enter(
        "AAPL",
        entry_price=100,
        stop_price=96,
        take_profit=110,
        trailing_distance=2,
        when=datetime(2024, 1, 3, 10, 0, tzinfo=ET),
        data_age_seconds=0,
        halted=False,
        regime="CALM_TREND",
    )
    assert result is not None
    assert broker.positions_by_symbol["AAPL"].trailing_stop == 98


# --- Paper and backtest agree -------------------------------------------------------------


def trailing_spec(trailing: float | None) -> StrategySpec:
    exits: dict[str, Any] = {
        "stop_loss": {"type": "percent", "value": 0.1},
        "take_profit": {"type": "percent", "value": 0.5},
    }
    if trailing is not None:
        exits["trailing_stop"] = {"type": "percent", "value": trailing}
    return StrategySpec.model_validate(
        {
            "name": "parity",
            "version": "1",
            "description": "test",
            "source": {"tool": "manual"},
            "timeframe": "1min",
            "universe": "default",
            "allowed_regimes": ["CALM_TREND"],
            "indicators": [{"id": "ma", "type": "SMA", "params": {"period": 2}}],
            "entry": [{"left": "close", "operator": ">", "right": "ma"}],
            "exit": exits,
            "side": "long",
        }
    )


# Bars after entry at 11.0 (entry bar first). Stop 10% below the entry fill,
# target 50% above; trailing distance 5% of the entry fill when set.
SCENARIOS: dict[str, tuple[float | None, list[tuple[float, float, float, float]], str]] = {
    "gap through stop": (None, [(11, 11.1, 10.9, 11), (9.0, 9.2, 8.9, 9.1)], "stop (gap at open)"),
    "stop and target in one bar": (None, [(11, 11.1, 10.9, 11), (11, 20, 9, 11)], "stop"),
    "target touched": (None, [(11, 11.1, 10.9, 11), (11, 16.6, 10.9, 16)], "target"),
    "gap through target": (
        None,
        [(11, 11.1, 10.9, 11), (17, 17.2, 16.9, 17)],
        "target (gap at open)",
    ),
    "trailing stop": (
        0.05,
        [
            (11, 11.1, 10.9, 11),
            (11.2, 12.0, 11.1, 11.9),
            (11.9, 11.95, 11.6, 11.7),
            (11.7, 11.8, 11.3, 11.4),
        ],
        "stop",
    ),
}


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_paper_and_backtest_exit_at_the_same_price(name: str) -> None:
    trailing, after_entry, reason = SCENARIOS[name]
    # Signal on minute 2 (close 10.2 > SMA 10.1), entry at minute 3's open.
    # The signal bar rises 2% (CALM_TREND), not 10% (JUMPY), so the regime rule
    # allows the entry (ROADMAP 11; new data approved by the human 2026-12-11).
    lead = [
        ohlc(10, 10.1, 9.9, 10, 0),
        ohlc(10, 10.1, 9.9, 10, 1),
        ohlc(10.2, 10.3, 10.1, 10.2, 2),
    ]
    bars = lead + [ohlc(*prices, minute=3 + k) for k, prices in enumerate(after_entry)]
    report = run_backtest(
        trailing_spec(trailing),
        bars,
        starting_equity=1000,
        fees=FeeModel(),
        slippage_bps=SLIPPAGE_BPS,
    )
    trade = report.trades_detail[0]
    assert trade["exit_reason"] == reason

    entry = 11.0 * BUY
    broker = PaperBroker(1000, slippage_bps=SLIPPAGE_BPS)
    executor = TradeExecutor(broker, RiskEngine(), FeeModel())
    place(
        broker,
        "AAPL",
        "buy",
        1,
        11.0,
        stop_loss=entry - entry * 0.1,
        take_profit=entry + entry * 0.5,
        trailing_distance=None if trailing is None else entry * trailing,
    )
    result = None
    for prices in after_entry:  # the entry bar is managed too, as in the backtest
        result = executor.manage_bar("AAPL", ohlc(*prices))
        if result is not None:
            break
    assert result is not None
    assert result["fill_price"] == pytest.approx(trade["exit_price"])
    assert trade["entry_price"] == pytest.approx(entry)


# --- Client order ids and exact money -----------------------------------------------------


def test_every_fill_has_a_client_order_id_from_its_decision() -> None:
    broker = PaperBroker(1000, slippage_bps=0)
    order = approved("AAPL", "buy", 1)
    fill = broker.execute(order, 10)
    assert (
        fill["client_order_id"] == client_order_id(order.decision_id) == "okj-" + order.decision_id
    )
    close = broker.execute(approved("AAPL", "sell", 1), 10)
    assert close["client_order_id"] != fill["client_order_id"]
    with pytest.raises(PermissionError, match="already executed"):
        broker.execute(order, 10)  # the same decision never trades twice


@pytest.mark.parametrize("bad", ["", "abc-def", "x y"])
def test_client_order_id_rejects_bad_decision_ids(bad: str) -> None:
    with pytest.raises(ValueError):
        client_order_id(bad)


def test_ledger_is_exact_over_many_trades() -> None:
    broker = PaperBroker(1000, FeeModel(minimum_per_order_usd=0.01), slippage_bps=0)
    for _ in range(500):
        place(broker, "AAPL", "buy", 0.1, 10.01)
        place(broker, "AAPL", "sell", 0.1, 10.01)
    ledger = broker.ledger()
    assert ledger["total_fees"] == Decimal("10.00")  # 1000 orders x 0.01
    assert ledger["cash"] == Decimal("990.00")
    assert ledger["realized_pnl"] == Decimal("-10.00")
    assert ledger["cash"] == Decimal(1000) + ledger["realized_pnl"]


def test_bad_starting_cash_is_rejected() -> None:
    for bad in (float("nan"), float("inf"), -1.0):
        with pytest.raises(ValueError):
            PaperBroker(bad)


def test_bad_trailing_stop_update_is_rejected() -> None:
    broker = PaperBroker(1000, slippage_bps=0)
    place(broker, "AAPL", "buy", 1, 10)
    for bad in (float("nan"), 0.0, -1.0):
        with pytest.raises(ValueError):
            broker.set_trailing_stop("AAPL", bad)
    assert broker.positions_by_symbol["AAPL"].trailing_stop is None

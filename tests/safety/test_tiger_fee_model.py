"""Red line: all P&L is net of fees, with the same fee model in backtest, paper
and live. These tests pin the Tiger Brokers (Singapore) Prime schedule from
trading_bot/config/fees.yaml. Expected values are worked out by hand in the
comments, component by component, with half-up rounding to cents per fee and
9% GST on all fees.

See docs/handoff/010-tiger-fee-model.md (ROADMAP 5).
"""

import copy
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
import yaml
from hypothesis import given, settings
from hypothesis import strategies as st

from tests.order_helpers import place
from trading_bot import main
from trading_bot.backtest.engine import run_backtest
from trading_bot.execution.paper import PaperBroker
from trading_bot.fees import TigerFeeModel
from trading_bot.strategies.spec_engine import StrategySpec

ROOT = Path(__file__).parents[2]
CONFIG = ROOT / "trading_bot/config/fees.yaml"
RAW: dict[str, Any] = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
TIGER = TigerFeeModel.from_yaml(CONFIG)
ET = ZoneInfo("America/New_York")


# --- Worked examples ------------------------------------------------------------------

WORKED = [
    # 1 @ $50 buy: commission max(min(.005, .25), .99)=.99; platform 1.00;
    # settlement min(.003, .25)=.003 -> .00; CAT -> .00; sum 1.99; GST .1791 -> .18
    (1, 50.0, "buy", 2.17),
    # same + SEC max(.00103, .01)=.01 -> sum 2.00; GST .18
    (1, 50.0, "sell", 2.18),
    # 0.5 @ $50 (value 25, under one share): platform min(.25, 1)=.25; GST .0225 -> .02
    (0.5, 50.0, "buy", 0.27),
    # under one share: no pass-through fees, so no SEC on the sell either
    (0.5, 50.0, "sell", 0.27),
    # 0.9 @ $500 (value 450): platform min(4.50, 1.00)=1.00; GST .09
    (0.9, 500.0, "buy", 1.09),
    # 2000 @ $0.50 (value 1000): commission min(10, 5)=5 -> 5.00; platform 5.00;
    # settlement min(6, 5)=5.00; CAT .006 -> .01; sum 15.01; GST 1.3509 -> 1.35
    (2000, 0.5, "buy", 16.36),
    # 200 @ $100 (value 20000): commission 1.00; platform 1.00; settlement .60;
    # CAT .0006 -> .00; sum 2.60; GST .234 -> .23
    (200, 100.0, "buy", 2.83),
    # same + SEC .412 -> .41; sum 3.01; GST .2709 -> .27
    (200, 100.0, "sell", 3.28),
    # 10 @ $0.10 (value 1): caps .005 lose to minimums .99 and 1.00;
    # settlement min(.03, .005)=.005 -> .01 (half up); sum 2.00; GST .18
    (10, 0.10, "buy", 2.18),
]


@pytest.mark.parametrize(("quantity", "price", "side", "expected"), WORKED)
def test_worked_examples(quantity: float, price: float, side: str, expected: float) -> None:
    assert TIGER.order_fee(quantity, price=price, side=side) == pytest.approx(expected, abs=1e-9)


def test_short_sale_pays_sell_side_fees_and_cover_pays_buy_side() -> None:
    assert TIGER.order_fee(1, price=50, side="short") == pytest.approx(2.18)
    assert TIGER.order_fee(1, price=50, side="cover") == pytest.approx(2.17)


def test_price_and_side_are_required() -> None:
    with pytest.raises(ValueError, match="price"):
        TIGER.order_fee(1)
    with pytest.raises(ValueError, match="side"):
        TIGER.order_fee(1, price=50)
    with pytest.raises(ValueError, match="side"):
        TIGER.order_fee(1, price=50, side="hold")


@pytest.mark.parametrize("price", [0.0, -1.0, float("nan"), float("inf")])
def test_invalid_price_is_rejected(price: float) -> None:
    with pytest.raises(ValueError, match="price"):
        TIGER.order_fee(1, price=price, side="buy")


def test_gst_only_on_broker_fees_when_configured() -> None:
    raw = copy.deepcopy(RAW)
    raw["tax"]["gst_applies_to"] = "broker_fees_only"
    model = TigerFeeModel.from_mapping(raw)
    # 200 @ $100 sell: broker 2.00 + GST .18; pass-through .41 + .60 without GST
    assert model.order_fee(200, price=100, side="sell") == pytest.approx(3.19)


def test_schedule_is_configured_unverified_and_uses_the_profit_multiple() -> None:
    assert TIGER.is_unconfigured is False
    assert TIGER.verified is False
    assert TIGER.profit_to_fee_multiple == pytest.approx(2.0)


# --- Properties ------------------------------------------------------------------------

quantities = st.floats(min_value=0.001, max_value=10_000, allow_nan=False)
prices = st.floats(min_value=0.01, max_value=5_000, allow_nan=False)
sides = st.sampled_from(["buy", "sell"])


@settings(max_examples=300, deadline=None)
@given(quantities, prices, sides)
def test_fee_is_never_negative(quantity: float, price: float, side: str) -> None:
    assert TIGER.order_fee(quantity, price=price, side=side) >= 0


@settings(max_examples=300, deadline=None)
@given(st.floats(min_value=1, max_value=10_000, allow_nan=False), prices, sides)
def test_one_share_or_more_pays_at_least_the_minimums(
    quantity: float, price: float, side: str
) -> None:
    # (0.99 + 1.00) * 1.09 = 2.1691 -> 2.17 once GST is rounded
    assert TIGER.order_fee(quantity, price=price, side=side) >= 2.17 - 1e-9


@settings(max_examples=300, deadline=None)
@given(st.floats(min_value=0.001, max_value=0.999, allow_nan=False), prices, sides)
def test_under_one_share_never_pays_more_than_one_dollar_plus_gst(
    quantity: float, price: float, side: str
) -> None:
    assert TIGER.order_fee(quantity, price=price, side=side) <= 1.09 + 1e-9


@settings(max_examples=300, deadline=None)
@given(quantities, prices)
def test_sell_never_costs_less_than_buy(quantity: float, price: float) -> None:
    buy = TIGER.order_fee(quantity, price=price, side="buy")
    sell = TIGER.order_fee(quantity, price=price, side="sell")
    assert sell >= buy


# --- 2x fee rule uses the real round trip ------------------------------------------------


def test_two_x_rule_uses_real_round_trip() -> None:
    # 1 @ $50: buy 2.17 + sell (at ~$58.70) 2.18 = 4.35; 2x = 8.70
    assert TIGER.round_trip_fee(1, entry_price=50, exit_price=58.70) == pytest.approx(4.35)
    assert TIGER.profitable_after_fees(8.71, 1, entry_price=50) is True
    assert TIGER.profitable_after_fees(8.69, 1, entry_price=50) is False


def test_two_x_rule_needs_an_entry_price() -> None:
    with pytest.raises(ValueError, match="price"):
        TIGER.profitable_after_fees(10, 1)


@pytest.mark.parametrize(("target", "quantity"), [(float("nan"), 1), (-1, 1), (10, -1)])
def test_two_x_rule_rejects_invalid_inputs(target: float, quantity: float) -> None:
    assert TIGER.profitable_after_fees(target, quantity, entry_price=50) is False


# --- Config is validated strictly ------------------------------------------------------


def mutated(path: list[str], value: Any) -> dict[str, Any]:
    raw = copy.deepcopy(RAW)
    node = raw
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    return raw


@pytest.mark.parametrize(
    "raw",
    [
        mutated(["broker_fees", "commission", "per_share"], -0.005),
        mutated(["tax", "gst_rate"], -0.09),
        mutated(["tax", "gst_applies_to"], "some_fees"),
        mutated(["rounding", "mode"], "banker"),
        mutated(["pass_through_fees", "sec_fee", "applies_to"], "sometimes"),
        mutated(["broker_fees", "commission", "surprise"], 1),
        mutated(["unexpected_section"], {}),
    ],
)
def test_invalid_config_is_rejected(raw: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        TigerFeeModel.from_mapping(raw)


def test_missing_section_is_rejected() -> None:
    raw = copy.deepcopy(RAW)
    del raw["broker_fees"]
    with pytest.raises(ValueError):
        TigerFeeModel.from_mapping(raw)


def test_all_zero_schedule_counts_as_unconfigured() -> None:
    raw = copy.deepcopy(RAW)
    for fee in raw["broker_fees"].values():
        fee.update(per_share=0, min_per_order=0)
    raw["fractional"]["sub_one_share"]["platform_fee"]["rate_of_trade_value"] = 0
    for fee in raw["pass_through_fees"].values():
        for key in fee:
            if key != "applies_to":
                fee[key] = 0
    assert TigerFeeModel.from_mapping(raw).is_unconfigured is True


# --- Wiring: every caller charges exactly the model's fees -------------------------------


def test_paper_round_trip_charges_tiger_fees() -> None:
    broker = PaperBroker(1000, TIGER, slippage_bps=0)
    place(broker, "AAPL", "buy", 1, 50)
    assert broker.cash == pytest.approx(1000 - 50 - 2.17)
    place(broker, "AAPL", "sell", 1, 60)
    assert broker.cash == pytest.approx(1000 + 10 - 2.17 - 2.18)
    assert broker.realized_pnl == pytest.approx(10 - 4.35)
    assert broker.total_fees == pytest.approx(4.35)


def test_backtest_charges_tiger_fees_on_each_side() -> None:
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
                "stop_loss": {"type": "percent", "value": 0.1},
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
    report = run_backtest(spec, bars, starting_equity=1000, fees=TIGER)
    assert report.trades == 1
    trade = report.trades_detail[0]
    expected = TIGER.order_fee(
        trade["quantity"], price=trade["entry_price"], side="buy"
    ) + TIGER.order_fee(trade["quantity"], price=trade["exit_price"], side="sell")
    assert trade["fees"] == pytest.approx(expected)
    assert trade["fees"] > 4  # about 9.8 shares: both sides pay at least the minimums


def test_cli_loads_the_tiger_schedule() -> None:
    model = main._fee_model()
    assert isinstance(model, TigerFeeModel)
    assert model.is_unconfigured is False

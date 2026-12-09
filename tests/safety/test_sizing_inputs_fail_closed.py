"""Red line: fail closed. Bad sizing inputs give a zero-size order (no trade) or
an error, never a guessed size. ROADMAP item 1 (coverage floor for sizing).
"""

from decimal import Decimal
from typing import Any

import pytest

from trading_bot.fees import FeeModel
from trading_bot.sizing import apply_size_factor, size_order, step_for_precision

NAN = float("nan")
INF = float("inf")


def size(**overrides: Any) -> Any:
    values: dict[str, Any] = {
        "equity": 1000.0,
        "cash": 1000.0,
        "entry_price": 100.0,
        "stop_price": 96.0,
        "risk_fraction": 0.01,
        "max_position_fraction": 0.5,
        "fees": FeeModel(),
        "fractional_allowed": True,
    }
    values.update(overrides)
    return size_order(**values)


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"equity": NAN}, "non-finite sizing input"),
        ({"cash": INF}, "non-finite sizing input"),
        ({"stop_price": NAN}, "non-finite sizing input"),
        ({"target_price": NAN}, "non-finite target price"),
        ({"target_price": INF}, "non-finite target price"),
        ({"risk_fraction": 0.0}, "fractions must be in (0, 1]"),
        ({"risk_fraction": 1.5}, "fractions must be in (0, 1]"),
        ({"max_position_fraction": 0.0}, "fractions must be in (0, 1]"),
        ({"max_position_fraction": 2.0}, "fractions must be in (0, 1]"),
    ],
)
def test_invalid_sizing_inputs_size_to_zero(overrides: dict[str, Any], reason: str) -> None:
    result = size(**overrides)
    assert result.quantity == 0.0
    assert reason in result.reason


@pytest.mark.parametrize("step", [Decimal(0), Decimal("-0.01")])
def test_non_positive_quantity_step_is_an_error(step: Decimal) -> None:
    with pytest.raises(ValueError, match="step"):
        size(step=step)


def test_negative_precision_is_an_error() -> None:
    with pytest.raises(ValueError, match="precision"):
        step_for_precision(-1)


@pytest.mark.parametrize("factor", [NAN, INF, -0.5])
def test_invalid_size_factor_is_an_error(factor: float) -> None:
    with pytest.raises(ValueError, match="size factor"):
        apply_size_factor(1.0, factor, Decimal("0.001"), whole_only=False)


class GrowingFee:
    """A fee schedule whose buy fee always exceeds the cash left after it."""

    def order_fee(self, quantity: float, *, price: float, side: str) -> float:
        return 1_000_000.0

    def round_trip_fee(self, quantity: float, *, entry_price: float, exit_price: float) -> float:
        return 2_000_000.0


class AlwaysJustTooHighFee:
    """Each retry shrinks the size by one step, but the fee always grows to
    exceed the cash again (cash 1000, price 100), so the fit never converges."""

    def order_fee(self, quantity: float, *, price: float, side: str) -> float:
        return 1000.0 - (quantity - 0.01) * price

    def round_trip_fee(self, quantity: float, *, entry_price: float, exit_price: float) -> float:
        return 0.0


@pytest.mark.parametrize("fees", [GrowingFee(), AlwaysJustTooHighFee()])
def test_cash_that_can_never_cover_the_fee_sizes_to_zero(fees: Any) -> None:
    result = size(fees=fees, step=Decimal("0.01"))
    assert result.quantity == 0.0

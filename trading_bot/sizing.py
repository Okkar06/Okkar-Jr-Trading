"""Fee-aware position sizing shared by the backtester and the paper executor.

Hard limits, never exceeded: the risk budget (equity x risk fraction / stop
distance), the per-position cap (equity x max position fraction) and the cash
on hand including the buy fee. Quantities are Decimal internally and always
rounded DOWN to the broker's step, so rounding never increases risk.

Within those limits the sizer picks, from a few candidate sizes (the largest
allowed, whole shares, and just under one share), the one with the highest
expected profit after round-trip fees at the target. Tiger's sub-one-share fee
is capped at USD 1 per side, so for expensive stocks 0.99999 shares can beat
1.2 shares. Choosing a candidate never increases size beyond the limits.

See docs/handoff/012-fee-aware-sizing.md (ROADMAP 6).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_FLOOR, Decimal
from math import isfinite

from trading_bot.fees import FeeSchedule

# Tiger Brokers fractional step (confirmed 2026-12-08): 0.00001 share.
DEFAULT_QUANTITY_STEP = Decimal("0.00001")
_CASH_FIT_ITERATIONS = 8


@dataclass(frozen=True)
class SizingResult:
    quantity: float
    fractional: bool
    reason: str


def step_for_precision(precision: int) -> Decimal:
    if precision < 0:
        raise ValueError("precision must be non-negative")
    return Decimal(1).scaleb(-precision)


def floor_to_step(quantity: Decimal, step: Decimal) -> Decimal:
    if quantity <= 0:
        return Decimal(0)
    return (quantity / step).to_integral_value(rounding=ROUND_FLOOR) * step


def _d(value: float) -> Decimal:
    return Decimal(str(value))


def _zero(reason: str) -> SizingResult:
    return SizingResult(0.0, False, reason)


def size_order(
    *,
    equity: float,
    cash: float,
    entry_price: float,
    stop_price: float,
    risk_fraction: float,
    max_position_fraction: float,
    fees: FeeSchedule,
    fractional_allowed: bool,
    target_price: float | None = None,
    step: Decimal = DEFAULT_QUANTITY_STEP,
    min_order_value: float = 1.0,
) -> SizingResult:
    """Largest risk-, cap- and cash-compliant order, choosing the candidate size
    with the best expected net profit at the target when one is given."""
    numbers = (equity, cash, entry_price, stop_price, risk_fraction, max_position_fraction)
    if not all(isfinite(value) for value in numbers):
        return _zero("non-finite sizing input")
    if target_price is not None and not isfinite(target_price):
        return _zero("non-finite target price")
    if equity <= 0 or cash <= 0 or entry_price <= 0 or stop_price <= 0:
        return _zero("equity, cash and prices must be positive")
    if not 0 < risk_fraction <= 1 or not 0 < max_position_fraction <= 1:
        return _zero("risk and position fractions must be in (0, 1]")
    if step <= 0:
        raise ValueError("quantity step must be positive")

    entry, stop = _d(entry_price), _d(stop_price)
    risk_per_share = abs(entry - stop)
    if risk_per_share == 0:
        return _zero("stop equals entry")
    q_risk = _d(equity) * _d(risk_fraction) / risk_per_share
    q_cap = _d(equity) * _d(max_position_fraction) / entry
    q_cash = _fit_cash(_d(cash), entry, fees, step)
    q_max = min(q_risk, q_cap, q_cash)

    candidates: set[Decimal] = set()
    if fractional_allowed:
        candidates.add(floor_to_step(q_max, step))
        if q_max >= 1:
            candidates.add(Decimal(1) - step)  # largest sub-one-share order
    candidates.add(floor_to_step(q_max, Decimal(1)))  # whole shares
    valid = sorted(
        q for q in candidates if q > 0 and q * entry >= _d(min_order_value) and q <= q_max
    )
    if not valid:
        if not fractional_allowed and q_max < 1:
            return _zero("less than one whole share allowed and fractional not allowed")
        return _zero("order would be below the minimum order value")

    if target_price is None:
        best = valid[-1]
    else:
        target = _d(target_price)

        def net_at_target(quantity: Decimal) -> Decimal:
            fee = _d(
                fees.round_trip_fee(
                    float(quantity), entry_price=entry_price, exit_price=target_price
                )
            )
            return quantity * abs(target - entry) - fee

        # Highest net profit; on a tie, the smaller (less risky) size.
        best = max(valid, key=lambda quantity: (net_at_target(quantity), -quantity))
    return SizingResult(float(best), best != best.to_integral_value(), "ok")


def _fit_cash(cash: Decimal, entry: Decimal, fees: FeeSchedule, step: Decimal) -> Decimal:
    """Largest quantity (on the step) whose cost plus buy fee fits in cash."""
    quantity = floor_to_step(cash / entry, step)
    for _ in range(_CASH_FIT_ITERATIONS):
        if quantity <= 0:
            return Decimal(0)
        fee = _d(fees.order_fee(float(quantity), price=float(entry), side="buy"))
        if quantity * entry + fee <= cash:
            return quantity
        quantity = floor_to_step((cash - fee) / entry, step)
    return Decimal(0)


def apply_size_factor(quantity: float, factor: float, step: Decimal, whole_only: bool) -> float:
    """Scale a size down (e.g. JUMPY regime) and re-floor it to the step."""
    if not isfinite(factor) or factor < 0:
        raise ValueError("size factor must be finite and non-negative")
    scaled = _d(quantity) * _d(factor)
    return float(floor_to_step(scaled, Decimal(1) if whole_only else step))

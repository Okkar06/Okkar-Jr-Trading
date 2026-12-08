from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class FeeModel:
    minimum_per_order_usd: float = 0.0
    per_share_usd: float = 0.0
    regulatory_per_share_usd: float = 0.0
    profit_to_fee_multiple: float = 2.0

    def __post_init__(self) -> None:
        values = (
            self.minimum_per_order_usd,
            self.per_share_usd,
            self.regulatory_per_share_usd,
            self.profit_to_fee_multiple,
        )
        if not all(isfinite(value) and value >= 0 for value in values):
            raise ValueError("Fee model values must be finite and non-negative")

    @property
    def is_unconfigured(self) -> bool:
        """True while every cost is zero (the placeholder config). Results would
        then ignore fees, so validation refuses and backtests need an opt-in."""
        return (
            self.minimum_per_order_usd == 0
            and self.per_share_usd == 0
            and self.regulatory_per_share_usd == 0
        )

    def order_fee(self, quantity: float) -> float:
        if not isfinite(quantity):
            raise ValueError("Order quantity must be finite")
        return max(
            self.minimum_per_order_usd,
            abs(quantity) * (self.per_share_usd + self.regulatory_per_share_usd),
        )

    def round_trip_fee(self, quantity: float) -> float:
        return 2 * self.order_fee(quantity)

    def profitable_after_fees(self, target_distance: float, quantity: float) -> bool:
        if (
            not isfinite(target_distance)
            or target_distance < 0
            or not isfinite(quantity)
            or quantity < 0
        ):
            return False
        return target_distance * quantity >= self.profit_to_fee_multiple * self.round_trip_fee(
            quantity
        )


# Shared default used where callers pass no fee model. FeeModel is frozen, so
# sharing one instance is safe. All fees are zero placeholders: see
# docs/AUDIT.md item 0.8 and docs/ROADMAP.md item 5.
ZERO_FEE_MODEL = FeeModel()


def size_position(
    equity: float,
    entry_price: float,
    stop_price: float,
    risk_fraction: float = 0.01,
    fractional: bool = True,
    precision: int = 3,
) -> float:
    if not all(isfinite(value) for value in (equity, entry_price, stop_price, risk_fraction)):
        return 0.0
    if min(equity, entry_price, risk_fraction) <= 0 or stop_price <= 0:
        return 0.0
    risk_per_share = abs(entry_price - stop_price)
    if risk_per_share == 0:
        return 0.0
    raw = min(equity * risk_fraction / risk_per_share, equity / entry_price)
    if fractional:
        scale: int = 10**precision
        return int(raw * scale) / scale
    return float(int(raw))

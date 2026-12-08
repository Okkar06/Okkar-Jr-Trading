from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import ROUND_DOWN, ROUND_HALF_UP, ROUND_UP, Decimal
from math import isfinite
from pathlib import Path
from typing import Any, Literal, Protocol

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

# Order sides as the brokers use them. "short" opens with a sale and "cover"
# closes with a purchase, so they pay sell-side and buy-side fees respectively.
_SELL_SIDES = {"sell", "short"}
_BUY_SIDES = {"buy", "cover"}


class FeeSchedule(Protocol):
    """What every caller (backtest, paper, live, risk) needs from a fee model."""

    @property
    def is_unconfigured(self) -> bool: ...

    @property
    def verified(self) -> bool: ...

    @property
    def profit_to_fee_multiple(self) -> float: ...

    def order_fee(
        self, quantity: float, *, price: float | None = None, side: str | None = None
    ) -> float: ...

    def round_trip_fee(
        self,
        quantity: float,
        *,
        entry_price: float | None = None,
        exit_price: float | None = None,
    ) -> float: ...

    def profitable_after_fees(
        self, target_distance: float, quantity: float, *, entry_price: float | None = None
    ) -> bool: ...

    def with_profit_multiple(self, multiple: float) -> FeeSchedule:
        """Same fees with a different fee-rule multiple (per stage)."""
        ...


def _check_multiple(multiple: float) -> float:
    if not isfinite(multiple) or multiple < 0:
        raise ValueError("profit_to_fee_multiple must be finite and non-negative")
    return float(multiple)


@dataclass(frozen=True)
class FeeModel:
    """Simple flat model (minimum per order + per-share). Used by tests and quick
    experiments; it ignores price and side. Real fees: TigerFeeModel."""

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

    @property
    def verified(self) -> bool:
        return False

    def with_profit_multiple(self, multiple: float) -> FeeModel:
        return replace(self, profit_to_fee_multiple=_check_multiple(multiple))

    def order_fee(
        self, quantity: float, *, price: float | None = None, side: str | None = None
    ) -> float:
        if not isfinite(quantity):
            raise ValueError("Order quantity must be finite")
        return max(
            self.minimum_per_order_usd,
            abs(quantity) * (self.per_share_usd + self.regulatory_per_share_usd),
        )

    def round_trip_fee(
        self,
        quantity: float,
        *,
        entry_price: float | None = None,
        exit_price: float | None = None,
    ) -> float:
        return 2 * self.order_fee(quantity)

    def profitable_after_fees(
        self, target_distance: float, quantity: float, *, entry_price: float | None = None
    ) -> bool:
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


# --- Tiger Brokers fee schedule (trading_bot/config/fees.yaml) -------------------------

NonNegative = Field(ge=0)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class _Meta(_Strict):
    broker: str
    entity: str
    account_type: str
    market: str
    currency: Literal["USD"]
    source_url: str
    last_verified: str
    verified_against_real_statement: bool


class _Tax(_Strict):
    gst_rate: Decimal = NonNegative
    gst_applies_to: Literal["all_fees", "broker_fees_only"]


class _Rounding(_Strict):
    decimals: int = Field(ge=0, le=6)
    mode: Literal["half_up", "up", "down"]
    apply: Literal["per_fee", "total_only"]


class _CappedPerShare(_Strict):
    per_share: Decimal = NonNegative
    min_per_order: Decimal = NonNegative
    max_rate_of_trade_value: Decimal = NonNegative


class _BrokerFees(_Strict):
    commission: _CappedPerShare
    platform_fee: _CappedPerShare


class _PlatformRate(_Strict):
    rate_of_trade_value: Decimal = NonNegative
    max_per_order: Decimal = NonNegative


class _SubOneShare(_Strict):
    commission: Decimal = NonNegative
    platform_fee: _PlatformRate
    pass_through_fees: bool


class _Fractional(_Strict):
    enabled: bool
    sub_one_share: _SubOneShare
    one_or_more_shares: Literal["standard"]


AppliesTo = Literal["buy", "sell", "both"]


class _SecFee(_Strict):
    applies_to: AppliesTo
    rate_of_trade_value: Decimal = NonNegative
    min_per_trade: Decimal = NonNegative


class _SettlementFee(_Strict):
    applies_to: AppliesTo
    per_share: Decimal = NonNegative
    max_rate_of_trade_value: Decimal = NonNegative


class _FinraTaf(_Strict):
    applies_to: AppliesTo
    per_share: Decimal = NonNegative
    min_per_trade: Decimal = NonNegative
    max_per_trade: Decimal = NonNegative


class _CatFee(_Strict):
    applies_to: AppliesTo
    per_share_nms: Decimal = NonNegative
    per_share_otc: Decimal = NonNegative


class _PassThrough(_Strict):
    sec_fee: _SecFee
    settlement_fee: _SettlementFee
    finra_taf: _FinraTaf
    cat_fee: _CatFee


class _ProfitRule(_Strict):
    min_expected_profit_to_round_trip_fees: Decimal = NonNegative


class TigerFeeConfig(_Strict):
    """Strict schema for trading_bot/config/fees.yaml: unknown keys, negative
    values and missing sections are errors, never silent zeros."""

    meta: _Meta
    tax: _Tax
    rounding: _Rounding
    min_vs_max_rule: Literal["minimum_wins"]
    fractional: _Fractional
    broker_fees: _BrokerFees
    pass_through_fees: _PassThrough
    not_modeled: dict[str, str] = Field(default_factory=dict)
    profit_rule: _ProfitRule


_ROUNDING_MODES = {"half_up": ROUND_HALF_UP, "up": ROUND_UP, "down": ROUND_DOWN}


def _applies(applies_to: str, is_sell: bool) -> bool:
    return applies_to == "both" or (applies_to == "sell") == is_sell


@dataclass(frozen=True)
class TigerFeeModel:
    """Tiger Brokers fee schedule computed per order from quantity, price and
    side. Money math is Decimal internally; results are returned as float for
    the (still float-based) callers until ROADMAP items 6 and 8."""

    config: TigerFeeConfig
    # Per-stage override of the config's profit rule (see stages.yaml).
    profit_multiple_override: float | None = None

    @classmethod
    def from_mapping(cls, raw: Any) -> TigerFeeModel:
        try:
            return cls(TigerFeeConfig.model_validate(raw))
        except ValidationError as error:
            raise ValueError(f"Invalid fee schedule: {error}") from error

    @classmethod
    def from_yaml(cls, path: str | Path) -> TigerFeeModel:
        with Path(path).open(encoding="utf-8") as file:
            return cls.from_mapping(yaml.safe_load(file))

    @property
    def verified(self) -> bool:
        return self.config.meta.verified_against_real_statement

    @property
    def profit_to_fee_multiple(self) -> float:
        if self.profit_multiple_override is not None:
            return self.profit_multiple_override
        return float(self.config.profit_rule.min_expected_profit_to_round_trip_fees)

    def with_profit_multiple(self, multiple: float) -> TigerFeeModel:
        return replace(self, profit_multiple_override=_check_multiple(multiple))

    @property
    def is_unconfigured(self) -> bool:
        """True when every fee in the schedule is zero (probe a 1-share and a
        half-share order on both sides)."""
        probes = [(q, side) for q in (1.0, 0.5) for side in ("buy", "sell")]
        return all(self.order_fee(q, price=100.0, side=side) == 0 for q, side in probes)

    def _round(self, value: Decimal) -> Decimal:
        step = Decimal(1).scaleb(-self.config.rounding.decimals)
        return value.quantize(step, rounding=_ROUNDING_MODES[self.config.rounding.mode])

    def _components(
        self, quantity: Decimal, value: Decimal, is_sell: bool
    ) -> tuple[list[Decimal], list[Decimal]]:
        """Broker fees and pass-through fees before GST and rounding."""
        cfg = self.config
        broker: list[Decimal] = []
        passthrough: list[Decimal] = []
        if cfg.fractional.enabled and quantity < 1:
            sub = cfg.fractional.sub_one_share
            platform = sub.platform_fee
            broker.append(sub.commission)
            broker.append(min(platform.rate_of_trade_value * value, platform.max_per_order))
            if not sub.pass_through_fees:
                return broker, passthrough
        else:
            for fee in (cfg.broker_fees.commission, cfg.broker_fees.platform_fee):
                capped = min(fee.per_share * quantity, fee.max_rate_of_trade_value * value)
                broker.append(max(capped, fee.min_per_order))  # minimum wins over cap
        fees = cfg.pass_through_fees
        if _applies(fees.sec_fee.applies_to, is_sell):
            sec = fees.sec_fee.rate_of_trade_value * value
            passthrough.append(max(sec, fees.sec_fee.min_per_trade))
        if _applies(fees.settlement_fee.applies_to, is_sell):
            settle = fees.settlement_fee
            passthrough.append(
                min(settle.per_share * quantity, settle.max_rate_of_trade_value * value)
            )
        taf = fees.finra_taf
        if _applies(taf.applies_to, is_sell) and taf.per_share > 0:
            passthrough.append(
                min(max(taf.per_share * quantity, taf.min_per_trade), taf.max_per_trade)
            )
        if _applies(fees.cat_fee.applies_to, is_sell):
            passthrough.append(fees.cat_fee.per_share_nms * quantity)
        return broker, passthrough

    def order_fee(
        self, quantity: float, *, price: float | None = None, side: str | None = None
    ) -> float:
        if not isfinite(quantity):
            raise ValueError("Order quantity must be finite")
        if price is None or not isfinite(price) or price <= 0:
            raise ValueError("Tiger fees need a finite, positive price")
        if side not in _SELL_SIDES | _BUY_SIDES:
            raise ValueError(f"Tiger fees need an order side (buy/sell/short/cover), got {side!r}")
        qty = Decimal(str(abs(quantity)))
        value = qty * Decimal(str(price))
        broker, passthrough = self._components(qty, value, side in _SELL_SIDES)
        gst_rate = self.config.tax.gst_rate
        taxable = broker + passthrough if self.config.tax.gst_applies_to == "all_fees" else broker
        if self.config.rounding.apply == "per_fee":
            broker_r = [self._round(fee) for fee in broker]
            pass_r = [self._round(fee) for fee in passthrough]
            taxable_r = broker_r + pass_r if taxable is not broker else broker_r
            gst = self._round(gst_rate * sum(taxable_r, Decimal(0)))
            total = sum(broker_r + pass_r, Decimal(0)) + gst
        else:
            gst = gst_rate * sum(taxable, Decimal(0))
            total = self._round(sum(broker + passthrough, Decimal(0)) + gst)
        return float(total)

    def round_trip_fee(
        self,
        quantity: float,
        *,
        entry_price: float | None = None,
        exit_price: float | None = None,
    ) -> float:
        exit_at = exit_price if exit_price is not None else entry_price
        return self.order_fee(quantity, price=entry_price, side="buy") + self.order_fee(
            quantity, price=exit_at, side="sell"
        )

    def profitable_after_fees(
        self, target_distance: float, quantity: float, *, entry_price: float | None = None
    ) -> bool:
        """2x rule: expected profit at the target must be at least
        profit_to_fee_multiple times the real round trip (buy at entry, sell at
        the target price)."""
        if (
            not isfinite(target_distance)
            or target_distance < 0
            or not isfinite(quantity)
            or quantity < 0
        ):
            return False
        if entry_price is None:
            raise ValueError("The Tiger 2x fee rule needs the entry price")
        round_trip = self.round_trip_fee(
            quantity, entry_price=entry_price, exit_price=entry_price + target_distance
        )
        return target_distance * quantity >= self.profit_to_fee_multiple * round_trip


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

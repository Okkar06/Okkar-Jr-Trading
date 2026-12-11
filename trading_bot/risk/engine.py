from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from math import isfinite
from typing import Any

from trading_bot.config.loaders import load_risk_limits
from trading_bot.market import entry_time_allowed, market_is_open
from trading_bot.regime.classifier import Regime
from trading_bot.risk.approval import (
    QUANTITY_EPSILON,
    ApprovedOrder,
    _sign,
    new_decision_id,
)
from trading_bot.risk.state import RiskState, RiskStateStore

KNOWN_REGIMES = frozenset(regime.value for regime in Regime)

# risk_limits.yaml is the single source of the default limits (ROADMAP 2). It is
# validated strictly at import, so a bad file stops the bot (fail closed).
_CONFIG = load_risk_limits()


@dataclass(frozen=True)
class RiskLimits:
    risk_per_trade_pct: float = _CONFIG.risk_per_trade_pct
    daily_loss_limit_pct: float = _CONFIG.daily_loss_limit_pct
    max_drawdown_pct: float = _CONFIG.max_drawdown_pct
    max_open_positions: int = _CONFIG.max_open_positions
    max_stock_exposure_pct: float = _CONFIG.max_stock_exposure_pct
    # All open positions together (no leverage; human decision 2026-12-08).
    max_total_exposure_pct: float = _CONFIG.max_total_exposure_pct
    short_margin_minimum: float = _CONFIG.short_margin_minimum

    def __post_init__(self) -> None:
        fractions = (
            self.risk_per_trade_pct,
            self.daily_loss_limit_pct,
            self.max_drawdown_pct,
            self.max_stock_exposure_pct,
            self.max_total_exposure_pct,
        )
        if not all(isfinite(value) and 0 < value <= 1 for value in fractions):
            raise ValueError("Risk percentages must be finite and between 0 and 1")
        if self.max_open_positions < 1 or self.short_margin_minimum < 0:
            raise ValueError("Risk limits must be positive")


class RiskEngine:
    """Entry checks, order approval, and the persisted risk state (kill switch,
    peak equity, today's trade count). Without a store the state lives in
    memory only (tests, backtests); the trading loop must pass a store."""

    def __init__(
        self,
        limits: RiskLimits = RiskLimits(),
        allow_shorts: bool = False,
        state_store: RiskStateStore | None = None,
    ):
        self.limits = limits
        self.allow_shorts = allow_shorts
        self._store = state_store
        self.state: RiskState = state_store.load() if state_store else RiskState()

    def _persist(self) -> None:
        if self._store is not None:
            self._store.save(self.state)

    @property
    def kill_switch(self) -> bool:
        return self.state.kill_switch

    @kill_switch.setter
    def kill_switch(self, value: bool) -> None:
        if not value:
            raise PermissionError(
                "The kill switch can only be turned off by the human "
                "(trading-bot reset-kill-switch --confirm)"
            )
        self.trip_kill_switch("kill switch set")

    def trip_kill_switch(self, reason: str) -> None:
        """Turn the kill switch on and persist it. Never turns it off."""
        if not self.state.kill_switch:
            self.state.kill_switch = True
            self.state.kill_switch_reason = reason
            self._persist()

    def reset_kill_switch(self) -> None:
        """HUMAN ACTION ONLY: called by `trading-bot reset-kill-switch --confirm`.
        A source-scan test ensures nothing else in trading_bot/ calls it."""
        self.state.kill_switch = False
        self.state.kill_switch_reason = ""
        self._persist()

    def record_equity(self, equity: float) -> float:
        """Raise the persisted peak equity if needed; return the peak."""
        if isfinite(equity) and equity > self.state.peak_equity:
            self.state.peak_equity = equity
            self._persist()
        return self.state.peak_equity

    def start_trading_day(self, day: str) -> None:
        """Roll the persisted trade count over when the ET trading date changes."""
        if self.state.trading_date != day:
            self.state.trading_date = day
            self.state.trades_today = 0
            self._persist()

    def count_trade(self) -> None:
        self.state.trades_today += 1
        self._persist()

    def reset_trade_count(self) -> None:
        self.state.trades_today = 0
        self._persist()

    def assess_entry(
        self,
        *,
        symbol: str,
        side: str,
        quantity: float,
        price: float,
        equity: float,
        daily_pnl: float,
        open_positions: dict[str, float],
        when: datetime,
        # Fail closed: these have no defaults. Callers must state them, and
        # None means "unknown", which rejects the entry.
        data_age_seconds: float | None,
        halted: bool | None,
        fees_ok: bool,
        regime: str | None,
        data_stale_seconds: float = _CONFIG.data_stale_seconds,
        shorts_ready: bool = False,
        live_mode: bool = False,
        margin_account: bool = False,
        shorts_paper_stage_passed: bool = False,
        margin_minimum: float | None = None,
        shortable: bool = False,
        earnings_clear: bool = False,
        allowed_regimes: Collection[str] | None = None,
    ) -> tuple[bool, str]:
        """`allowed_regimes`: the strategy's spec list; None means the caller
        has no strategy restriction (CRASH and unknown are refused anyway)."""
        if self.kill_switch:
            return False, "kill switch active"
        refusal = self.regime_refusal(regime, allowed_regimes)
        if refusal is not None:
            return False, refusal
        if data_age_seconds is None:
            return False, "market data age unknown"
        if halted is None:
            return False, "halt status unknown"
        finite_inputs = (quantity, price, equity, daily_pnl, data_age_seconds, data_stale_seconds)
        if not all(isfinite(value) for value in finite_inputs):
            return False, "non-finite risk input"
        if data_age_seconds < 0 or data_stale_seconds < 0:
            return False, "invalid market data age"
        if any(not isfinite(value) or value < 0 for value in open_positions.values()):
            return False, "invalid position exposure"
        if data_age_seconds > data_stale_seconds:
            return False, "market data is stale"
        if halted:
            return False, "symbol is halted"
        try:
            if not market_is_open(when):
                return False, "market is closed"
            if not entry_time_allowed(when):
                return False, "entry blocked by intraday time window"
        except (AttributeError, TypeError, ValueError):
            return False, "invalid market timestamp"
        if daily_pnl <= -equity * self.limits.daily_loss_limit_pct:
            return False, "daily loss limit reached"
        if quantity <= 0 or price <= 0 or equity <= 0:
            return False, "invalid order size or price"
        if symbol not in open_positions and len(open_positions) >= self.limits.max_open_positions:
            return False, "maximum open positions reached"
        exposure = open_positions.get(symbol, 0.0) + quantity * price
        if exposure > equity * self.limits.max_stock_exposure_pct:
            return False, "maximum stock exposure exceeded"
        total_exposure = sum(open_positions.values()) + quantity * price
        if total_exposure > equity * self.limits.max_total_exposure_pct:
            return False, "maximum total exposure exceeded"
        if side.lower() == "short" and not (self.allow_shorts and shorts_ready):
            return False, "short selling is disabled or not approved"
        if side.lower() == "short" and not shortable:
            return False, "broker has not confirmed the symbol is shortable"
        if side.lower() == "short" and not earnings_clear:
            return False, "earnings restriction has not been cleared"
        if side.lower() == "short" and live_mode:
            minimum = (
                margin_minimum if margin_minimum is not None else self.limits.short_margin_minimum
            )
            if equity < minimum:
                return False, "live shorts require minimum margin equity"
            if not margin_account:
                return False, "live shorts require a margin account"
            if not shorts_paper_stage_passed:
                return False, "live shorts paper stage has not passed"
        if side.lower() not in {"long", "short"}:
            return False, "unsupported order side"
        if not fees_ok:
            return False, "fees too high"
        return True, "approved"

    @staticmethod
    def regime_refusal(
        regime: str | None, allowed_regimes: Collection[str] | None = None
    ) -> str | None:
        """Why the regime refuses a new entry, or None if it allows one. The
        one regime rule, used by assess_entry and by the executor before it
        sizes an order (so a CRASH skip is logged as CRASH)."""
        if regime is None:
            return "market regime unknown"
        if regime not in KNOWN_REGIMES:
            return "unrecognized market regime"
        if regime == "CRASH":
            return "CRASH regime blocks new entries"
        if allowed_regimes is not None and regime not in allowed_regimes:
            return f"{regime} regime is not allowed by the strategy"
        return None

    def approve_entry(
        self,
        *,
        stop_loss: float | None,
        take_profit: float | None,
        trailing_distance: float | None = None,
        **checks: Any,
    ) -> tuple[ApprovedOrder | None, str]:
        """Run every entry check (assess_entry); only if all pass, issue a signed
        ApprovedOrder. This is the only way an entry can reach a broker."""
        accepted, reason = self.assess_entry(**checks)
        if not accepted:
            return None, reason
        side = str(checks["side"]).lower()
        order = _sign(
            symbol=str(checks["symbol"]),
            side="buy" if side == "long" else "short",
            quantity=float(checks["quantity"]),
            kind="entry",
            decision_id=new_decision_id(),
            reason=reason,
            stop_loss=stop_loss,
            take_profit=take_profit,
            trailing_distance=trailing_distance,
        )
        return order, reason

    def approve_exit(
        self, *, symbol: str, position_quantity: float, quantity: float, reason: str
    ) -> ApprovedOrder:
        """Approve a reduce-only close. Allowed even while the kill switch is on
        (closing reduces risk), but never one that would grow or flip a position."""
        if not isfinite(position_quantity) or abs(position_quantity) <= QUANTITY_EPSILON:
            raise ValueError(f"No open position in {symbol} to close")
        if not isfinite(quantity) or quantity <= 0:
            raise ValueError("Exit quantity must be finite and positive")
        if quantity > abs(position_quantity) + QUANTITY_EPSILON:
            raise ValueError(
                f"Exit must be reduce-only: {quantity} exceeds the open position "
                f"{abs(position_quantity)} in {symbol}"
            )
        return _sign(
            symbol=symbol,
            side="sell" if position_quantity > 0 else "cover",
            quantity=min(quantity, abs(position_quantity)),
            kind="exit",
            decision_id=new_decision_id(),
            reason=reason,
        )

    @staticmethod
    def apply_regime_sizing(
        quantity: float, regime: str | None, jumpy_factor: float = _CONFIG.jumpy_size_factor
    ) -> float:
        if regime == "CRASH":
            return 0.0
        if regime == "JUMPY":
            return quantity * jumpy_factor
        return quantity

    def update_drawdown(self, equity: float, peak_equity: float) -> bool:
        if peak_equity > 0 and equity <= peak_equity * (1 - self.limits.max_drawdown_pct):
            self.trip_kill_switch(
                f"maximum drawdown: equity {equity:.2f} vs peak {peak_equity:.2f}"
            )
        return self.kill_switch

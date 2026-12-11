from __future__ import annotations

from collections.abc import Callable, Collection
from datetime import datetime, time
from typing import Any

from trading_bot.config.loaders import load_risk_limits
from trading_bot.config.settings import Settings
from trading_bot.execution.exits import exit_trigger, ratchet_trailing_stop
from trading_bot.execution.flatten import FlattenError, close_all, send_alert
from trading_bot.execution.paper import PaperBroker, PaperStateSaveError
from trading_bot.fees import FeeSchedule
from trading_bot.logging_setup import DecisionLogger
from trading_bot.market import ET, flatten_due
from trading_bot.risk.engine import RiskEngine
from trading_bot.sizing import apply_size_factor, size_order, step_for_precision
from trading_bot.universe import fractional_allowed

# Defaults come from the config schemas (ROADMAP 2), not repeated literals.
# These are the code defaults; the CLI passes the environment-loaded Settings.
_SETTINGS = Settings()
_LIMITS = load_risk_limits()


class TradeExecutor:
    """Single order gate: every entry must be approved by the risk engine."""

    def __init__(
        self,
        broker: PaperBroker,
        risk: RiskEngine,
        fees: FeeSchedule,
        *,
        max_trades_per_day: int = _SETTINGS.max_trades_per_day,
        fractional: bool = _SETTINGS.fractional_shares,
        precision: int = _SETTINGS.fractional_precision,
        fractional_min_order_value: float = _SETTINGS.fractional_min_order_value,
        jumpy_size_factor: float = _LIMITS.jumpy_size_factor,
        alert: Callable[[str], None] | None = None,
        decision_logger: DecisionLogger | None = None,
        fractional_live_symbols: frozenset[str] | None = None,
    ) -> None:
        self.broker = broker
        self.risk = risk
        self.fees = fees
        self.max_trades_per_day = max_trades_per_day
        self.fractional = fractional and broker.fractional_shares
        self.precision = precision
        self.step = step_for_precision(precision)
        # None = read universe.yaml at use time; live is fail-closed either way.
        self.fractional_live_symbols = fractional_live_symbols
        self.fractional_min_order_value = fractional_min_order_value
        self.jumpy_size_factor = jumpy_size_factor
        self.alert = alert or (lambda message: None)
        self.logger = decision_logger or DecisionLogger()
        self.risk.record_equity(broker.equity())

    @property
    def trades_today(self) -> int:
        return self.risk.state.trades_today

    @property
    def peak_equity(self) -> float:
        return self.risk.state.peak_equity

    def enter(
        self,
        symbol: str,
        *,
        entry_price: float,
        stop_price: float,
        take_profit: float,
        when: datetime,
        trailing_distance: float | None = None,
        # Fail closed: no defaults; None means "unknown" and places no order.
        data_age_seconds: float | None,
        halted: bool | None,
        side: str = "long",
        regime: str | None,
        allowed_regimes: Collection[str] | None = None,
        shortable: bool = False,
        earnings_clear: bool = False,
        live_mode: bool = False,
        margin_account: bool = False,
        shorts_paper_stage_passed: bool = False,
    ) -> dict[str, Any] | None:
        side = side.lower()
        if when.tzinfo is None or when.utcoffset() is None:
            self._reject(symbol, "invalid market timestamp", {})
            return None
        # Already on (for any reason): no new entries, open positions keep their
        # exits. Before, this fell into the drawdown branch below, which logged
        # "maximum drawdown" and emergency-flattened even after a manual /kill.
        if self.risk.kill_switch:
            self._reject(symbol, "kill switch active", {})
            return None
        equity = self.broker.equity()
        peak = self.risk.record_equity(equity)
        if self.risk.update_drawdown(equity, peak):
            self._emergency_flatten()
            self._reject(symbol, "maximum drawdown kill switch", {})
            return None
        self.risk.start_trading_day(when.astimezone(ET).date().isoformat())
        # The regime rule runs before sizing, so a refusal is logged with its
        # real reason (a CRASH size factor of 0 used to show up as "size zero").
        # assess_entry checks it again; this only moves the refusal earlier.
        refusal = self.risk.regime_refusal(regime, allowed_regimes)
        if refusal is not None:
            self._reject(symbol, refusal, {"regime": regime})
            return None
        if self.trades_today >= self.max_trades_per_day:
            self._reject(symbol, "maximum trades per day reached", {})
            return None
        fractional = fractional_allowed(
            symbol,
            live_mode=live_mode,
            enabled=self.fractional,
            live_symbols=self.fractional_live_symbols,
        )
        sizing = size_order(
            equity=self.broker.equity(),
            cash=self.broker.cash,
            entry_price=entry_price,
            stop_price=stop_price,
            risk_fraction=self.risk.limits.risk_per_trade_pct,
            max_position_fraction=self.risk.limits.max_stock_exposure_pct,
            fees=self.fees,
            fractional_allowed=fractional,
            target_price=take_profit,
            step=self.step,
            min_order_value=self.fractional_min_order_value,
        )
        if sizing.quantity <= 0:
            self._reject(
                symbol,
                f"position size is zero ({sizing.reason})",
                {"price": entry_price, "stop": stop_price},
            )
            return None
        factor = self.risk.apply_regime_sizing(1.0, regime, self.jumpy_size_factor)
        quantity = apply_size_factor(sizing.quantity, factor, self.step, whole_only=not fractional)
        if fractional and quantity * entry_price < self.fractional_min_order_value:
            self._reject(
                symbol,
                "fractional order is below configured minimum value",
                {"quantity": quantity, "price": entry_price},
            )
            return None
        fees_ok = self.fees.profitable_after_fees(
            abs(take_profit - entry_price), quantity, entry_price=entry_price
        )
        order, reason = self.risk.approve_entry(
            stop_loss=stop_price,
            take_profit=take_profit,
            trailing_distance=trailing_distance,
            symbol=symbol,
            side=side,
            quantity=quantity,
            price=entry_price,
            equity=self.broker.equity(),
            # Risk state comes from the broker, never from the caller: today's
            # realized + unrealized P&L, and the value of every open position.
            daily_pnl=self.broker.todays_pnl(),
            open_positions=self.broker.exposures(),
            when=when,
            data_age_seconds=data_age_seconds,
            halted=halted,
            fees_ok=fees_ok,
            shorts_ready=self.risk.allow_shorts,
            live_mode=live_mode,
            margin_account=margin_account,
            shorts_paper_stage_passed=shorts_paper_stage_passed,
            regime=regime,
            allowed_regimes=allowed_regimes,
            shortable=shortable,
            earnings_clear=earnings_clear,
        )
        if order is None:
            self._reject(symbol, reason, {"quantity": quantity, "price": entry_price})
            return None
        try:
            result = self.broker.execute(order, entry_price)
        except PaperStateSaveError as error:
            # Filled, but not saved: keep the fill, block new entries, alert.
            result = error.fill
            self._save_failed(symbol, error)
        # Fail closed: any other broker error means no position and a logged reason.
        except Exception as error:  # noqa: BLE001
            self._reject(
                symbol, f"order submission failed ({type(error).__name__})", {"quantity": quantity}
            )
            return None
        self.risk.count_trade()
        self.logger.log(
            symbol=symbol,
            decision="ENTER",
            reason="risk approved",
            inputs={"quantity": quantity, "decision_id": order.decision_id},
            outcome=str(result),
        )
        return result

    def _reject(self, symbol: str, reason: str, inputs: dict[str, Any]) -> None:
        self.logger.log(
            symbol=symbol, decision="SKIP", reason=reason, inputs=inputs, outcome="no order"
        )

    def manage_bar(self, symbol: str, bar: dict[str, Any]) -> dict[str, Any] | None:
        """Apply one completed bar to an open position with the shared exit rule
        (trading_bot/execution/exits.py, the same rule as the backtester): a gap
        past the stop or target fills at the bar's open; a bar touching both
        exits at the stop; otherwise a touched level fills at its price. A close
        returns the fill with its `exit_reason` ("stop", "target", "... (gap at
        open)"). If the
        position stays open, its trailing stop ratchets on this bar's high/low.
        A malformed bar raises ValueError (fail closed, nothing is guessed)."""
        position = self.broker.positions_by_symbol.get(symbol)
        if position is None:
            return None
        trigger = exit_trigger(
            position.direction,
            bar,
            stop=position.active_stop(),
            target=position.take_profit,
        )
        self.broker.mark(symbol, float(bar["close"]))
        if trigger is not None:
            reason = f"{trigger.reason}{' (gap at open)' if trigger.gapped else ''}"
            result = self._close_with_retry(symbol, abs(position.quantity), trigger.price, reason)
            return {**result, "exit_reason": reason}
        if position.trailing_distance is not None:
            self.broker.set_trailing_stop(
                symbol,
                ratchet_trailing_stop(
                    position.direction,
                    position.trailing_stop,
                    bar,
                    position.trailing_distance,
                ),
            )
        return None

    def update_trailing_stop(self, symbol: str, stop: float) -> None:
        self.broker.set_trailing_stop(symbol, stop)

    def flatten(
        self,
        when: datetime,
        next_bar_opens: dict[str, float],
        flatten_at: time = _SETTINGS.flatten_time,
    ) -> list[dict[str, Any]]:
        if not flatten_due(when, flatten_at):
            return []

        def close(symbol: str, side: str, quantity: float) -> dict[str, Any]:
            return self._approved_close(symbol, quantity, next_bar_opens[symbol], "flatten")

        return self._close_all_or_halt(close)

    def _approved_close(
        self, symbol: str, quantity: float, price: float, reason: str
    ) -> dict[str, Any]:
        """Every exit goes through a reduce-only ApprovedOrder from the risk engine."""
        position = self.broker.positions_by_symbol[symbol]
        order = self.risk.approve_exit(
            symbol=symbol, position_quantity=position.quantity, quantity=quantity, reason=reason
        )
        try:
            return self.broker.execute(order, price)
        except PaperStateSaveError as error:
            self._save_failed(symbol, error)
            return error.fill

    def _save_failed(self, symbol: str, error: PaperStateSaveError) -> None:
        """A fill was not saved: turn the kill switch on (no new entries until
        the human checks the state files) and alert. The kill switch is set in
        memory first, so it holds even if its own save fails too."""
        reason = f"{error} for {symbol}"
        try:
            self.risk.trip_kill_switch(reason)
        except Exception:  # noqa: BLE001 - already on in memory; the alert says why
            reason += "; the kill switch could not be saved either"
        send_alert(self.alert, f"Kill switch on: {reason}")

    def _close_all_or_halt(
        self, close: Callable[[str, str, float], dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Close every position; if any stays open, block new entries."""
        try:
            return close_all(self._open_quantities(), close, alert=self.alert)
        except FlattenError as error:
            self.risk.trip_kill_switch(f"flatten failed: {error}")
            raise

    def _open_quantities(self) -> dict[str, float]:
        return {
            symbol: position.quantity
            for symbol, position in self.broker.positions_by_symbol.items()
        }

    def _close_with_retry(
        self, symbol: str, quantity: float, price: float, reason: str
    ) -> dict[str, Any]:
        for attempt in range(3):
            try:
                return self._approved_close(symbol, quantity, price, reason)
            except Exception as error:
                if attempt == 2:
                    send_alert(self.alert, f"Failed to close {symbol} after 3 attempts: {error}")
                    raise
        raise RuntimeError("unreachable")

    def _emergency_flatten(self) -> None:
        def close(symbol: str, side: str, quantity: float) -> dict[str, Any]:
            position = self.broker.positions_by_symbol[symbol]
            price = self.broker._last_prices.get(symbol, position.average_price)
            return self._approved_close(symbol, quantity, price, "drawdown kill switch")

        self._close_all_or_halt(close)

    def reset_day(self) -> None:
        self.risk.reset_trade_count()
        self.broker.daily_pnl = 0.0

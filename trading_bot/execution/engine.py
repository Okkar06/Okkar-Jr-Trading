from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, time
from typing import Any

from trading_bot.execution.paper import PaperBroker
from trading_bot.fees import FeeModel, size_position
from trading_bot.logging_setup import DecisionLogger
from trading_bot.market import flatten_due
from trading_bot.risk.engine import RiskEngine


class TradeExecutor:
    """Single order gate: every entry must be approved by the risk engine."""

    def __init__(
        self,
        broker: PaperBroker,
        risk: RiskEngine,
        fees: FeeModel,
        *,
        max_trades_per_day: int = 3,
        fractional: bool = True,
        precision: int = 3,
        fractional_min_order_value: float = 1.0,
        jumpy_size_factor: float = 0.5,
        alert: Callable[[str], None] | None = None,
        decision_logger: DecisionLogger | None = None,
    ) -> None:
        self.broker = broker
        self.risk = risk
        self.fees = fees
        self.max_trades_per_day = max_trades_per_day
        self.fractional = fractional and broker.fractional_shares
        self.precision = precision
        self.fractional_min_order_value = fractional_min_order_value
        self.jumpy_size_factor = jumpy_size_factor
        self.alert = alert or (lambda message: None)
        self.logger = decision_logger or DecisionLogger()
        self.trades_today = 0
        self.peak_equity = broker.equity()

    def enter(
        self,
        symbol: str,
        *,
        entry_price: float,
        stop_price: float,
        take_profit: float,
        when: datetime,
        daily_pnl: float,
        exposures: dict[str, float],
        data_age_seconds: float = 0,
        halted: bool = False,
        side: str = "long",
        regime: str | None = None,
        shortable: bool = False,
        earnings_clear: bool = False,
        live_mode: bool = False,
        margin_account: bool = False,
        shorts_paper_stage_passed: bool = False,
    ) -> dict[str, Any] | None:
        side = side.lower()
        self.peak_equity = max(self.peak_equity, self.broker.equity())
        if self.risk.update_drawdown(self.broker.equity(), self.peak_equity):
            self._emergency_flatten()
            self._reject(symbol, "maximum drawdown kill switch", {})
            return None
        if self.trades_today >= self.max_trades_per_day:
            self._reject(symbol, "maximum trades per day reached", {})
            return None
        quantity = size_position(
            self.broker.equity(),
            entry_price,
            stop_price,
            self.risk.limits.risk_per_trade_pct,
            self.fractional,
            self.precision,
        )
        quantity = self.risk.apply_regime_sizing(quantity, regime, self.jumpy_size_factor)
        if self.fractional and quantity * entry_price < self.fractional_min_order_value:
            self._reject(
                symbol,
                "fractional order is below configured minimum value",
                {"quantity": quantity, "price": entry_price},
            )
            return None
        fees_ok = self.fees.profitable_after_fees(abs(take_profit - entry_price), quantity)
        accepted, reason = self.risk.assess_entry(
            symbol=symbol,
            side=side,
            quantity=quantity,
            price=entry_price,
            equity=self.broker.equity(),
            daily_pnl=daily_pnl,
            open_positions=exposures,
            when=when,
            data_age_seconds=data_age_seconds,
            halted=halted,
            fees_ok=fees_ok,
            shorts_ready=self.risk.allow_shorts,
            live_mode=live_mode,
            margin_account=margin_account,
            shorts_paper_stage_passed=shorts_paper_stage_passed,
            regime=regime,
            shortable=shortable,
            earnings_clear=earnings_clear,
        )
        if not accepted:
            self._reject(symbol, reason, {"quantity": quantity, "price": entry_price})
            return None
        broker_side = "buy" if side == "long" else "short"
        try:
            result = self.broker.submit_market_order(
                symbol,
                broker_side,
                quantity,
                entry_price,
                stop_loss=stop_price,
                take_profit=take_profit,
            )
        # Fail closed: any broker error means no position and a logged reason.
        except Exception as error:  # noqa: BLE001
            self._reject(
                symbol, f"order submission failed ({type(error).__name__})", {"quantity": quantity}
            )
            return None
        self.trades_today += 1
        self.logger.log(
            symbol=symbol,
            decision="ENTER",
            reason="risk approved",
            inputs={"quantity": quantity},
            outcome=str(result),
        )
        return result

    def _reject(self, symbol: str, reason: str, inputs: dict[str, Any]) -> None:
        self.logger.log(
            symbol=symbol, decision="SKIP", reason=reason, inputs=inputs, outcome="no order"
        )

    def manage_bar(
        self, symbol: str, bar: dict[str, Any], next_bar_open: float
    ) -> dict[str, Any] | None:
        position = self.broker.positions_by_symbol.get(symbol)
        if position is None:
            return None
        self.broker.mark(symbol, bar["close"])
        if position.quantity > 0:
            stop = max(position.stop_loss or float("-inf"), position.trailing_stop or float("-inf"))
            if position.take_profit is not None and bar["high"] >= position.take_profit:
                return self._close(symbol, abs(position.quantity), next_bar_open)
            if stop != float("-inf") and bar["low"] <= stop:
                return self._close(symbol, abs(position.quantity), next_bar_open)
        elif position.quantity < 0:
            stop = min(position.stop_loss or float("inf"), position.trailing_stop or float("inf"))
            if position.take_profit is not None and bar["low"] <= position.take_profit:
                return self._close(symbol, abs(position.quantity), next_bar_open, short=True)
            if stop != float("inf") and bar["high"] >= stop:
                return self._close(symbol, abs(position.quantity), next_bar_open, short=True)
        return None

    def update_trailing_stop(self, symbol: str, stop: float) -> None:
        self.broker.set_trailing_stop(symbol, stop)

    def flatten(
        self, when: datetime, next_bar_opens: dict[str, float], flatten_at: time = time(15, 50)
    ) -> list[dict[str, Any]]:
        if not flatten_due(when, flatten_at):
            return []
        results = []
        for symbol, position in list(self.broker.positions_by_symbol.items()):
            side = "sell" if position.quantity > 0 else "cover"
            for attempt in range(3):
                try:
                    results.append(
                        self.broker.submit_market_order(
                            symbol, side, abs(position.quantity), next_bar_opens[symbol]
                        )
                    )
                    break
                except Exception as error:
                    if attempt == 2:
                        self.alert(f"Failed to flatten {symbol} after 3 attempts: {error}")
                        raise
        return results

    def _close(
        self, symbol: str, quantity: float, next_bar_open: float, short: bool = False
    ) -> dict[str, Any]:
        return self._close_with_retry(symbol, quantity, next_bar_open, short)

    def _close_with_retry(
        self, symbol: str, quantity: float, price: float, short: bool = False
    ) -> dict[str, Any]:
        for attempt in range(3):
            try:
                return self.broker.submit_market_order(
                    symbol, "cover" if short else "sell", quantity, price
                )
            except Exception as error:
                if attempt == 2:
                    self.alert(f"Failed to close {symbol} after 3 attempts: {error}")
                    raise
        raise RuntimeError("unreachable")

    def _emergency_flatten(self) -> None:
        for symbol, position in list(self.broker.positions_by_symbol.items()):
            price = self.broker._last_prices.get(symbol, position.average_price)
            self._close_with_retry(
                symbol, abs(position.quantity), price, short=position.quantity < 0
            )

    def reset_day(self) -> None:
        self.trades_today = 0
        self.broker.daily_pnl = 0.0

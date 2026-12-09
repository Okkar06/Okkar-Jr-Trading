from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from math import isfinite
from typing import TYPE_CHECKING, Any

from trading_bot.execution.flatten import close_all
from trading_bot.fees import ZERO_FEE_MODEL, FeeSchedule
from trading_bot.risk.approval import QUANTITY_EPSILON, ApprovedOrder, verify

if TYPE_CHECKING:
    from trading_bot.risk.engine import RiskEngine

__all__ = ["QUANTITY_EPSILON", "PaperBroker", "Position"]


@dataclass
class Position:
    quantity: float
    average_price: float
    entry_fees: float
    stop_loss: float | None = None
    take_profit: float | None = None
    trailing_stop: float | None = None


class PaperBroker:
    """Deterministic simulator. Orders fill at the supplied next-bar open.

    The only way to trade is execute(ApprovedOrder, fill_price): the order must
    be signed by the risk engine, unaltered, and not executed before."""

    def __init__(
        self,
        starting_cash: float = 100.0,
        fee_model: FeeSchedule = ZERO_FEE_MODEL,
        slippage_bps: float = 5.0,
        allow_shorts: bool = False,
        fractional_shares: bool = True,
    ):
        if not isfinite(starting_cash) or starting_cash < 0:
            raise ValueError("Starting cash must be finite and non-negative")
        if not isfinite(slippage_bps) or slippage_bps < 0:
            raise ValueError("Slippage must be finite and non-negative")
        self.cash = starting_cash
        self.fees = fee_model
        self.slippage_bps = slippage_bps
        self.allow_shorts = allow_shorts
        self.fractional_shares = fractional_shares
        self.positions_by_symbol: dict[str, Position] = {}
        self.realized_pnl = 0.0
        self.total_fees = 0.0
        self.closed_trades = 0
        self.daily_pnl = 0.0
        self._last_prices: dict[str, float] = {}
        self._executed: set[str] = set()

    def positions(self) -> dict[str, float]:
        return {symbol: position.quantity for symbol, position in self.positions_by_symbol.items()}

    def exposures(self) -> dict[str, float]:
        """Market value of each open position (absolute, at the last price)."""
        return {
            symbol: abs(position.quantity) * self._last_prices.get(symbol, position.average_price)
            for symbol, position in self.positions_by_symbol.items()
        }

    def todays_pnl(self) -> float:
        """Today's realized P&L plus unrealized P&L on open positions (net of fees)."""
        return self.daily_pnl + self.unrealized_pnl()

    def equity(self) -> float:
        return self.cash + sum(
            position.quantity * self._last_prices.get(symbol, position.average_price)
            for symbol, position in self.positions_by_symbol.items()
        )

    def execute(self, order: object, fill_price: float) -> dict[str, Any]:
        """Execute a risk-approved order at fill_price (plus slippage). Raises
        PermissionError for anything that is not a genuine, unused ApprovedOrder."""
        approved: ApprovedOrder = verify(order)
        if approved.decision_id in self._executed:
            raise PermissionError(f"ApprovedOrder {approved.decision_id} was already executed")
        result = self._fill(
            approved.symbol,
            approved.side,
            approved.quantity,
            fill_price,
            stop_loss=approved.stop_loss,
            take_profit=approved.take_profit,
        )
        self._executed.add(approved.decision_id)
        return {**result, "decision_id": approved.decision_id}

    def _fill(
        self,
        symbol: str,
        side: str,
        quantity: float,
        next_bar_open: float,
        *,
        stop_loss: float | None = None,
        take_profit: float | None = None,
    ) -> dict[str, Any]:
        side = side.lower()
        if side not in {"buy", "sell", "short", "cover"}:
            raise ValueError(f"Unsupported order side: {side}")
        if (
            not isfinite(quantity)
            or not isfinite(next_bar_open)
            or quantity <= 0
            or next_bar_open <= 0
        ):
            raise ValueError("Quantity and price must be positive")
        if side == "short" and not self.allow_shorts:
            raise ValueError("Short selling is disabled")
        if not self.fractional_shares and quantity != int(quantity):
            raise ValueError("Fractional shares are disabled")
        position = self.positions_by_symbol.get(symbol)
        if side in {"buy", "short"} and position is not None:
            raise ValueError("Adding to existing positions is not supported")
        if side in {"sell", "cover"} and (
            position is None or quantity > abs(position.quantity) + QUANTITY_EPSILON
        ):
            raise ValueError("Close order exceeds the existing position")
        # A close within rounding dust of the whole position closes all of it.
        if (
            side in {"sell", "cover"}
            and position is not None
            and abs(abs(position.quantity) - quantity) <= QUANTITY_EPSILON
        ):
            quantity = abs(position.quantity)
        # The close side must match the position's direction; a mismatch would
        # move cash the wrong way (ROADMAP 0.6). Checked before any state change.
        if side == "sell" and position is not None and position.quantity < 0:
            raise ValueError("sell only closes a long position")
        if side == "cover" and position is not None and position.quantity > 0:
            raise ValueError("cover only closes a short position")
        buy_side = side in {"buy", "cover"}
        fill = next_bar_open * (1 + self.slippage_bps / 10_000 * (1 if buy_side else -1))
        fee = self.fees.order_fee(quantity, price=fill, side=side)
        if side == "buy":
            cost = fill * quantity + fee
            if cost > self.cash:
                raise ValueError("Insufficient cash")
            self.cash -= cost
            self.positions_by_symbol[symbol] = Position(quantity, fill, fee, stop_loss, take_profit)
        elif side == "short":
            self.cash += fill * quantity - fee
            self.positions_by_symbol[symbol] = Position(
                -quantity, fill, fee, stop_loss, take_profit
            )
        else:
            if position is None:  # already rejected above; narrows the type
                raise ValueError("Close order exceeds the existing position")
            pnl_gross = (
                (fill - position.average_price) * quantity * (1 if position.quantity > 0 else -1)
            )
            allocated_entry_fee = position.entry_fees * quantity / abs(position.quantity)
            pnl = pnl_gross - allocated_entry_fee - fee
            if side == "sell":
                self.cash += fill * quantity - fee
            else:
                self.cash -= fill * quantity + fee
            self.realized_pnl += pnl
            self.daily_pnl += pnl
            remaining = abs(position.quantity) - quantity
            if remaining <= QUANTITY_EPSILON:
                self.closed_trades += 1
                del self.positions_by_symbol[symbol]
            else:
                position.quantity = remaining * (1 if position.quantity > 0 else -1)
                position.entry_fees -= allocated_entry_fee
        self.total_fees += fee
        self._last_prices[symbol] = fill
        return {
            "symbol": symbol,
            "side": side,
            "quantity": quantity,
            "fill_price": fill,
            "fee": fee,
        }

    def mark(self, symbol: str, price: float) -> None:
        if not isfinite(price) or price <= 0:
            raise ValueError("Mark price must be finite and positive")
        self._last_prices[symbol] = price

    def set_trailing_stop(self, symbol: str, stop: float) -> None:
        position = self.positions_by_symbol[symbol]
        if position.quantity > 0:
            position.trailing_stop = max(position.trailing_stop or stop, stop)
        else:
            position.trailing_stop = min(position.trailing_stop or stop, stop)

    def flatten_all(
        self,
        next_bar_opens: dict[str, float],
        *,
        risk: RiskEngine,
        alert: Callable[[str], None] | None = None,
    ) -> list[dict[str, Any]]:
        """Close every position through risk-approved reduce-only orders; raises
        FlattenError only after trying all."""

        def close(symbol: str, side: str, quantity: float) -> dict[str, Any]:
            order = risk.approve_exit(
                symbol=symbol,
                position_quantity=self.positions_by_symbol[symbol].quantity,
                quantity=quantity,
                reason="flatten all",
            )
            return self.execute(order, next_bar_opens[symbol])

        quantities = {symbol: pos.quantity for symbol, pos in self.positions_by_symbol.items()}
        return close_all(quantities, close, alert=alert)

    def unrealized_pnl(self) -> float:
        return sum(
            (self._last_prices.get(symbol, pos.average_price) - pos.average_price) * pos.quantity
            - pos.entry_fees
            for symbol, pos in self.positions_by_symbol.items()
        )

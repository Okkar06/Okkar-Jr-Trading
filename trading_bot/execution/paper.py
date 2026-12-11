"""Paper broker: a deterministic simulator of a cash account (ROADMAP 8).

- Trades only through `execute(ApprovedOrder, price)`: the order must be signed
  by the risk engine, unaltered, and not executed before.
- Money (cash, realized P&L, fees, today's P&L) is kept in Decimal, so many
  small trades never drift by float rounding. The public attributes are float
  views, because sizing and the risk engine work in floats.
- Each fill carries a client order id derived from the order's decision id.
- An entry with a trailing distance gets a trailing stop at fill time; the
  executor ratchets it after each bar with the shared exit rule
  (trading_bot/execution/exits.py), the same rule the backtester uses.
- With a `state_store`, the ledger and positions are saved after every change
  and restored at startup (trading_bot/execution/paper_state.py).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from math import isfinite
from typing import TYPE_CHECKING, Any

from trading_bot.execution.exits import Direction, initial_trailing_stop
from trading_bot.execution.flatten import close_all
from trading_bot.fees import ZERO_FEE_MODEL, FeeSchedule
from trading_bot.risk.approval import QUANTITY_EPSILON, ApprovedOrder, verify

if TYPE_CHECKING:
    from trading_bot.execution.paper_state import PaperStateStore
    from trading_bot.risk.engine import RiskEngine

__all__ = ["CLIENT_ORDER_PREFIX", "QUANTITY_EPSILON", "PaperBroker", "Position", "client_order_id"]

# TODO(verify tigeropen): Tiger's limits on client order ids (length, allowed
# characters) are unverified; check before TigerBroker places orders (item 20).
CLIENT_ORDER_PREFIX = "okj-"


def client_order_id(decision_id: str) -> str:
    """The broker-side id for an order: one per risk decision, so a retried or
    replayed order is recognisable as the same order."""
    if not decision_id or not decision_id.isalnum():
        raise ValueError("decision id must be a non-empty alphanumeric string")
    return CLIENT_ORDER_PREFIX + decision_id


def to_decimal(value: float | Decimal | str) -> Decimal:
    """Exact decimal of a value as written (0.1 -> Decimal('0.1'), not the
    binary float's long expansion). Rejects non-finite values."""
    result = value if isinstance(value, Decimal) else Decimal(str(value))
    if not result.is_finite():
        raise ValueError("money values must be finite")
    return result


class PaperStateSaveError(RuntimeError):
    """An order filled but the paper state could not be saved. `fill` is the
    completed fill; the caller must treat the order as executed."""

    def __init__(self, fill: dict[str, Any], error: BaseException) -> None:
        super().__init__(f"paper state could not be saved after a fill ({type(error).__name__})")
        self.fill = fill


@dataclass
class Position:
    quantity: float
    average_price: float
    entry_fees: float
    stop_loss: float | None = None
    take_profit: float | None = None
    trailing_stop: float | None = None
    trailing_distance: float | None = None

    @property
    def direction(self) -> Direction:
        return "long" if self.quantity > 0 else "short"

    def active_stop(self) -> float | None:
        """The tighter of the fixed and trailing stops (None if neither)."""
        stops = [stop for stop in (self.stop_loss, self.trailing_stop) if stop is not None]
        if not stops:
            return None
        return max(stops) if self.quantity > 0 else min(stops)


class PaperBroker:
    """Deterministic simulator. Orders fill at the supplied price plus slippage."""

    def __init__(
        self,
        starting_cash: float | Decimal = 100.0,
        fee_model: FeeSchedule = ZERO_FEE_MODEL,
        slippage_bps: float = 5.0,
        allow_shorts: bool = False,
        fractional_shares: bool = True,
        state_store: PaperStateStore | None = None,
    ):
        try:
            cash = to_decimal(starting_cash)
        except (ValueError, ArithmeticError) as error:
            raise ValueError("Starting cash must be finite and non-negative") from error
        if cash < 0:
            raise ValueError("Starting cash must be finite and non-negative")
        if not isfinite(slippage_bps) or slippage_bps < 0:
            raise ValueError("Slippage must be finite and non-negative")
        self._cash = cash
        self.fees = fee_model
        self.slippage_bps = slippage_bps
        self.allow_shorts = allow_shorts
        self.fractional_shares = fractional_shares
        self.positions_by_symbol: dict[str, Position] = {}
        self._realized = Decimal(0)
        self._fees_paid = Decimal(0)
        self._daily = Decimal(0)
        self.closed_trades = 0
        self._last_prices: dict[str, float] = {}
        self._executed: set[str] = set()
        self._store = state_store

    # --- Decimal ledger, float views ------------------------------------------------------

    @property
    def cash(self) -> float:
        return float(self._cash)

    @property
    def realized_pnl(self) -> float:
        return float(self._realized)

    @property
    def total_fees(self) -> float:
        return float(self._fees_paid)

    @property
    def daily_pnl(self) -> float:
        return float(self._daily)

    @daily_pnl.setter
    def daily_pnl(self, value: float) -> None:
        self._daily = to_decimal(value)
        self._persist()

    def ledger(self) -> dict[str, Decimal]:
        """The exact money fields (for persistence and reports)."""
        return {
            "cash": self._cash,
            "realized_pnl": self._realized,
            "total_fees": self._fees_paid,
            "daily_pnl": self._daily,
        }

    def restore(
        self,
        *,
        realized_pnl: Decimal,
        total_fees: Decimal,
        daily_pnl: Decimal,
        closed_trades: int,
        positions: dict[str, Position],
    ) -> None:
        """STARTUP ONLY (paper_state.open_paper_broker): load a validated saved
        account into a fresh broker."""
        if self.positions_by_symbol or self._executed:
            raise RuntimeError("restore is only allowed on a fresh broker")
        self._realized = to_decimal(realized_pnl)
        self._fees_paid = to_decimal(total_fees)
        self._daily = to_decimal(daily_pnl)
        self.closed_trades = closed_trades
        self.positions_by_symbol = dict(positions)

    def attach_store(self, store: PaperStateStore) -> None:
        """Save to `store` now and after every change from here on."""
        self._store = store
        self._persist()

    def _persist(self) -> None:
        if self._store is not None:
            self._store.save(self)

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
        order_id = client_order_id(approved.decision_id)
        result = self._fill(
            approved.symbol,
            approved.side,
            approved.quantity,
            fill_price,
            stop_loss=approved.stop_loss,
            take_profit=approved.take_profit,
            trailing_distance=approved.trailing_distance,
        )
        self._executed.add(approved.decision_id)
        filled = {**result, "decision_id": approved.decision_id, "client_order_id": order_id}
        try:
            self._persist()
        except Exception as error:
            # The fill happened; only the save failed. Say so, with the fill,
            # so the caller keeps its records right and stops new entries.
            raise PaperStateSaveError(filled, error) from error
        return filled

    def book_external_fill(self, order: object, quantity: float, price: float) -> dict[str, Any]:
        """Book a fill made at a real broker (ROADMAP 20, TigerLiveBroker) for
        a genuine, unused ApprovedOrder: at most its quantity, at the broker's
        price (no simulated slippage is added when slippage_bps is 0). The
        order is marked executed, so it can never be booked twice."""
        approved: ApprovedOrder = verify(order)
        if approved.decision_id in self._executed:
            raise PermissionError(f"ApprovedOrder {approved.decision_id} was already executed")
        if (
            not isfinite(quantity)
            or quantity <= 0
            or quantity > approved.quantity + QUANTITY_EPSILON
        ):
            raise ValueError("Booked quantity must be positive and at most the approved quantity")
        result = self._fill(
            approved.symbol,
            approved.side,
            quantity,
            price,
            stop_loss=approved.stop_loss,
            take_profit=approved.take_profit,
            trailing_distance=approved.trailing_distance,
        )
        self._executed.add(approved.decision_id)
        return result

    def _fill(
        self,
        symbol: str,
        side: str,
        quantity: float,
        next_bar_open: float,
        *,
        stop_loss: float | None = None,
        take_profit: float | None = None,
        trailing_distance: float | None = None,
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
        # The float fill is the recorded price; the ledger uses its exact
        # decimal, so cash and P&L agree to the cent over any number of trades.
        fill = next_bar_open * (1 + self.slippage_bps / 10_000 * (1 if buy_side else -1))
        fee = self.fees.order_fee(quantity, price=fill, side=side)
        fill_d, fee_d, quantity_d = to_decimal(fill), to_decimal(fee), to_decimal(quantity)
        if side in {"buy", "short"}:
            direction: Direction = "long" if side == "buy" else "short"
            if side == "buy":
                cost = fill_d * quantity_d + fee_d
                if cost > self._cash:
                    raise ValueError("Insufficient cash")
                self._cash -= cost
            else:
                self._cash += fill_d * quantity_d - fee_d
            self.positions_by_symbol[symbol] = Position(
                quantity if side == "buy" else -quantity,
                fill,
                fee,
                stop_loss,
                take_profit,
                trailing_stop=(
                    None
                    if trailing_distance is None
                    else initial_trailing_stop(direction, fill, trailing_distance)
                ),
                trailing_distance=trailing_distance,
            )
        else:
            if position is None:  # already rejected above; narrows the type
                raise ValueError("Close order exceeds the existing position")
            sign = 1 if position.quantity > 0 else -1
            held = to_decimal(abs(position.quantity))
            entry_fees = to_decimal(position.entry_fees)
            pnl_gross = (fill_d - to_decimal(position.average_price)) * quantity_d * sign
            allocated_entry_fee = entry_fees * quantity_d / held
            pnl = pnl_gross - allocated_entry_fee - fee_d
            if side == "sell":
                self._cash += fill_d * quantity_d - fee_d
            else:
                self._cash -= fill_d * quantity_d + fee_d
            self._realized += pnl
            self._daily += pnl
            remaining = abs(position.quantity) - quantity
            if remaining <= QUANTITY_EPSILON:
                self.closed_trades += 1
                del self.positions_by_symbol[symbol]
            else:
                position.quantity = remaining * sign
                position.entry_fees = float(entry_fees - allocated_entry_fee)
        self._fees_paid += fee_d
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
        """Move the trailing stop; it only ever moves toward profit."""
        if not isfinite(stop) or stop <= 0:
            raise ValueError("Trailing stop must be finite and positive")
        position = self.positions_by_symbol[symbol]
        current = position.trailing_stop
        if position.quantity > 0:
            position.trailing_stop = stop if current is None else max(current, stop)
        else:
            position.trailing_stop = stop if current is None else min(current, stop)
        if position.trailing_stop != current:
            self._persist()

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

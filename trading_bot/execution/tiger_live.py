"""The live broker (ROADMAP 20): the paper machinery, real orders.

TigerLiveBroker is a PaperBroker whose `execute` first sends the order to
Tiger (TigerBroker.execute: every lock, a real market order, wait for the
fill) and only then books what Tiger actually filled, at Tiger's price, in
the same exact ledger. Stops, targets, trailing stops, the flatten and every
risk check run exactly as in paper; only the fills are real.

Checked BEFORE anything is sent (a refused order never reaches Tiger):
the order is a genuine, unused ApprovedOrder; buy only without a position;
sell only up to the held quantity; cash covers the order with a 2% margin.

An unclear outcome (TigerOrderUncertain) calls `on_uncertain` (the live
session turns the kill switch on and alerts) and re-raises. A fill that
cannot be booked (it never should) is handled the same way.
This module does not import tigeropen; only execution/tiger.py does.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from decimal import Decimal
from typing import Any

from trading_bot.execution.paper import (
    PaperBroker,
    PaperStateSaveError,
    client_order_id,
    to_decimal,
)
from trading_bot.execution.tiger import TigerBroker, TigerOrderUncertain
from trading_bot.fees import ZERO_FEE_MODEL, FeeSchedule
from trading_bot.risk.approval import QUANTITY_EPSILON, ApprovedOrder, verify

CASH_MARGIN = Decimal("1.02")  # market orders can fill a little above the last price


class TigerLiveBroker(PaperBroker):
    def __init__(
        self,
        starting_cash: float | Decimal = 100.0,
        fee_model: FeeSchedule = ZERO_FEE_MODEL,
        slippage_bps: float = 0.0,
        allow_shorts: bool = False,
        fractional_shares: bool = False,
        *,
        tiger: TigerBroker,
        on_uncertain: Callable[[str], None] | None = None,
    ) -> None:
        # Real fills carry their own price: no simulated slippage, no shorts,
        # whole shares only (fractional live orders are unverified).
        super().__init__(
            starting_cash,
            fee_model=fee_model,
            slippage_bps=0.0,
            allow_shorts=False,
            fractional_shares=False,
        )
        self.tiger = tiger
        self.on_uncertain = on_uncertain

    def _uncertain(self, message: str) -> None:
        if self.on_uncertain is not None:
            self.on_uncertain(message)

    def _precheck(self, order: ApprovedOrder, price: float) -> None:
        position = self.positions_by_symbol.get(order.symbol)
        if order.side == "buy":
            if position is not None:
                raise ValueError("Adding to existing positions is not supported")
            needed = to_decimal(order.quantity) * to_decimal(price) * CASH_MARGIN
            needed += to_decimal(self.fees.order_fee(order.quantity, price=price, side="buy"))
            if needed > self.ledger()["cash"]:
                raise ValueError("Insufficient cash for a live market order (2% margin)")
        elif order.side == "sell":
            if position is None or position.quantity <= 0:
                raise ValueError("No long position to sell")
            if order.quantity > position.quantity + QUANTITY_EPSILON:
                raise ValueError("Close order exceeds the existing position")
        else:
            raise ValueError(f"{order.side} orders are not allowed live (long only)")

    def execute(self, order: object, fill_price: float) -> dict[str, Any]:
        approved: ApprovedOrder = verify(order)
        if approved.decision_id in self._executed:
            raise PermissionError(f"ApprovedOrder {approved.decision_id} was already executed")
        self._precheck(approved, fill_price)
        try:
            fill = self.tiger.execute(approved, fill_price)
        except TigerOrderUncertain as error:
            self._executed.add(approved.decision_id)  # never resend it
            self._uncertain(str(error))
            raise
        try:
            result = self.book_external_fill(approved, fill.quantity, fill.average_price)
        except (ValueError, PermissionError) as error:
            self._executed.add(approved.decision_id)
            message = (
                f"Tiger filled order {fill.order_id} ({fill.quantity} {approved.symbol}) "
                f"but it could not be booked ({error}); check the account by hand"
            )
            self._uncertain(message)
            raise TigerOrderUncertain(message) from None
        filled = {
            **result,
            "decision_id": approved.decision_id,
            "client_order_id": client_order_id(approved.decision_id),
            "tiger_order_id": fill.order_id,
        }
        try:
            self._persist()
        except Exception as error:
            raise PaperStateSaveError(filled, error) from error
        return filled


def position_mismatches(booked: Mapping[str, float], at_tiger: Mapping[str, float]) -> list[str]:
    """Differences between the bot's saved live positions and Tiger's."""
    problems = []
    for symbol in sorted(set(booked) | set(at_tiger)):
        ours, theirs = booked.get(symbol, 0.0), at_tiger.get(symbol, 0.0)
        if abs(ours - theirs) > QUANTITY_EPSILON:
            problems.append(f"{symbol}: bot {ours:g}, Tiger {theirs:g}")
    return problems

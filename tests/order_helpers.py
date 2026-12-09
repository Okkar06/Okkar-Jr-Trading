"""Test-only helpers to place orders on a PaperBroker.

Since ROADMAP 7a a broker executes only signed ApprovedOrders. Tests that need
to set up positions (or check the broker's own validation) sign orders here.
This is the ONLY place outside trading_bot/risk/engine.py allowed to call
`_sign`; the source-scan safety test checks that no module in trading_bot/
does. Tests that exercise the risk engine go through RiskEngine.approve_*.
"""

from __future__ import annotations

from typing import Any

from trading_bot.execution.paper import PaperBroker
from trading_bot.risk.approval import ENTRY_SIDES, ApprovedOrder, _sign, new_decision_id


def approved(
    symbol: str,
    side: str,
    quantity: float,
    *,
    stop_loss: float | None = None,
    take_profit: float | None = None,
    trailing_distance: float | None = None,
) -> ApprovedOrder:
    side = side.lower()
    return _sign(
        symbol=symbol,
        side=side,  # type: ignore[arg-type]
        quantity=quantity,
        kind="entry" if side in ENTRY_SIDES else "exit",
        decision_id=new_decision_id(),
        reason="test setup",
        stop_loss=stop_loss,
        take_profit=take_profit,
        trailing_distance=trailing_distance,
    )


def place(
    broker: PaperBroker,
    symbol: str,
    side: str,
    quantity: float,
    price: float,
    *,
    stop_loss: float | None = None,
    take_profit: float | None = None,
    trailing_distance: float | None = None,
) -> dict[str, Any]:
    """Same arguments as the old broker.submit_market_order, but signed."""
    return broker.execute(
        approved(
            symbol,
            side,
            quantity,
            stop_loss=stop_loss,
            take_profit=take_profit,
            trailing_distance=trailing_distance,
        ),
        price,
    )

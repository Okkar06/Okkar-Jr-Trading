"""Red line: P&L is reported correctly and net of fees. A close order whose side
does not match the position (cover a long, sell a short) must be refused
before it touches cash, positions or P&L.

See docs/handoff/006-paper-close-side.md (ROADMAP 0.6).
"""

from typing import Any

import pytest

from trading_bot.execution.paper import PaperBroker
from trading_bot.fees import FeeModel


def snapshot(broker: PaperBroker) -> dict[str, Any]:
    return {
        "cash": broker.cash,
        "positions": broker.positions(),
        "realized_pnl": broker.realized_pnl,
        "daily_pnl": broker.daily_pnl,
        "total_fees": broker.total_fees,
        "closed_trades": broker.closed_trades,
        "last_prices": dict(broker._last_prices),
    }


def new_broker() -> PaperBroker:
    return PaperBroker(1000, FeeModel(minimum_per_order_usd=1), slippage_bps=0, allow_shorts=True)


def test_cover_cannot_close_a_long_position() -> None:
    broker = new_broker()
    broker.submit_market_order("AAPL", "buy", 1, 10)
    before = snapshot(broker)
    with pytest.raises(ValueError, match="cover only closes a short position"):
        broker.submit_market_order("AAPL", "cover", 1, 10)
    assert snapshot(broker) == before


def test_sell_cannot_close_a_short_position() -> None:
    broker = new_broker()
    broker.submit_market_order("AAPL", "short", 1, 10)
    before = snapshot(broker)
    with pytest.raises(ValueError, match="sell only closes a long position"):
        broker.submit_market_order("AAPL", "sell", 1, 10)
    assert snapshot(broker) == before


def test_sell_closes_a_long_with_correct_cash() -> None:
    broker = new_broker()
    broker.submit_market_order("AAPL", "buy", 1, 10)  # cash 1000 - 10 - 1 fee
    broker.submit_market_order("AAPL", "sell", 1, 12)  # cash + 12 - 1 fee
    assert broker.positions() == {}
    assert broker.cash == pytest.approx(1000)
    assert broker.realized_pnl == pytest.approx(0)  # +2 gross - 2 fees


def test_cover_closes_a_short_with_correct_cash() -> None:
    broker = new_broker()
    broker.submit_market_order("AAPL", "short", 1, 10)  # cash 1000 + 10 - 1 fee
    broker.submit_market_order("AAPL", "cover", 1, 8)  # cash - 8 - 1 fee
    assert broker.positions() == {}
    assert broker.cash == pytest.approx(1000)
    assert broker.realized_pnl == pytest.approx(0)  # +2 gross - 2 fees


def test_partial_close_on_the_correct_side_still_works() -> None:
    broker = new_broker()
    broker.submit_market_order("AAPL", "buy", 2, 10)
    broker.submit_market_order("AAPL", "sell", 1, 10)
    assert broker.positions() == {"AAPL": 1}
    with pytest.raises(ValueError, match="cover only closes a short position"):
        broker.submit_market_order("AAPL", "cover", 1, 10)
    assert broker.positions() == {"AAPL": 1}

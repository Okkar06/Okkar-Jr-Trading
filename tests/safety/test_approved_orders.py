"""Red line: the risk engine has the final say on every order. A broker executes
only a signed, unaltered, unused ApprovedOrder, which only the risk engine can
issue; exits are reduce-only.

See docs/handoff/013-approved-orders.md (ROADMAP 7a).
"""

import ast
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from trading_bot.execution.engine import TradeExecutor
from trading_bot.execution.paper import PaperBroker
from trading_bot.execution.tiger import TigerBroker
from trading_bot.fees import FeeModel
from trading_bot.market import ET
from trading_bot.risk.approval import ApprovedOrder, verify
from trading_bot.risk.engine import RiskEngine

PACKAGE = Path(__file__).parents[2] / "trading_bot"
OPEN = datetime(2024, 1, 3, 10, 0, tzinfo=ET)
SIGNERS = {"risk/approval.py", "risk/engine.py"}


def checks(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "symbol": "AAPL",
        "side": "long",
        "quantity": 1.0,
        "price": 10.0,
        "equity": 100.0,
        "daily_pnl": 0.0,
        "open_positions": {},
        "when": OPEN,
        "data_age_seconds": 0.0,
        "halted": False,
        "fees_ok": True,
        "regime": "CALM_TREND",
    }
    values.update(overrides)
    return values


def approved_entry(risk: RiskEngine | None = None, **overrides: Any) -> ApprovedOrder:
    order, reason = (risk or RiskEngine()).approve_entry(
        stop_loss=9.5, take_profit=11.0, **checks(**overrides)
    )
    assert order is not None, reason
    return order


# --- Only the risk engine can sign --------------------------------------------------------


def _modules() -> list[tuple[str, ast.Module]]:
    return [
        (path.relative_to(PACKAGE).as_posix(), ast.parse(path.read_text(encoding="utf-8")))
        for path in PACKAGE.rglob("*.py")
    ]


def test_no_module_outside_the_risk_engine_can_sign_orders() -> None:
    private = {"_sign", "_SECRET", "_signature"}
    offenders = []
    for name, tree in _modules():
        if name in SIGNERS:
            continue
        for node in ast.walk(tree):
            used = (
                {alias.name for alias in node.names}
                if isinstance(node, ast.ImportFrom)
                else {node.attr}
                if isinstance(node, ast.Attribute)
                else {node.id}
                if isinstance(node, ast.Name)
                else set()
            )
            if used & private:
                offenders.append(f"{name}:{node.lineno}")
    assert offenders == []


def test_no_module_constructs_approved_orders_directly() -> None:
    offenders = [
        f"{name}:{node.lineno}"
        for name, tree in _modules()
        if name != "risk/approval.py"
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and getattr(node.func, "id", getattr(node.func, "attr", None)) == "ApprovedOrder"
    ]
    assert offenders == []


def test_nothing_bypasses_execute_to_fill_orders() -> None:
    offenders = [
        f"{name}:{node.lineno}"
        for name, tree in _modules()
        if name != "execution/paper.py"
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and node.attr == "_fill"
    ]
    assert offenders == []


def test_paper_broker_has_no_raw_order_method() -> None:
    assert not hasattr(PaperBroker, "submit_market_order")


# --- The broker refuses anything else ------------------------------------------------------


@pytest.mark.parametrize(
    "fake",
    [
        ("AAPL", "buy", 1, 10),
        {"symbol": "AAPL", "side": "buy", "quantity": 1},
        "buy 1 AAPL",
        None,
    ],
)
def test_broker_refuses_raw_orders(fake: object) -> None:
    broker = PaperBroker(1000, slippage_bps=0)
    with pytest.raises(PermissionError, match="ApprovedOrder"):
        broker.execute(fake, 10)
    assert broker.positions() == {}
    assert broker.cash == 1000


def test_broker_refuses_unsigned_and_forged_orders() -> None:
    broker = PaperBroker(1000, slippage_bps=0)
    unsigned = ApprovedOrder("AAPL", "buy", 1.0, "entry", "id-1", "forged")
    forged = replace(unsigned, signature="0" * 64)
    for order in (unsigned, forged):
        with pytest.raises(PermissionError, match="signature"):
            broker.execute(order, 10)
    assert broker.positions() == {}


@pytest.mark.parametrize(
    "change",
    [
        {"quantity": 1000.0},
        {"symbol": "TSLA"},
        {"side": "short"},
        {"take_profit": 99.0},
        {"decision_id": "replay"},
    ],
)
def test_broker_refuses_an_approved_order_altered_afterwards(change: dict[str, Any]) -> None:
    broker = PaperBroker(1000, slippage_bps=0, allow_shorts=True)
    tampered = replace(approved_entry(), **change)
    with pytest.raises(PermissionError, match="signature"):
        broker.execute(tampered, 10)
    assert broker.positions() == {}


def test_broker_refuses_to_execute_the_same_order_twice() -> None:
    broker = PaperBroker(1000, slippage_bps=0)
    order = approved_entry()
    broker.execute(order, 10)
    position = broker.positions()
    with pytest.raises(PermissionError, match="already executed"):
        broker.execute(order, 10)
    assert broker.positions() == position


def test_tiger_adapter_also_refuses_raw_orders() -> None:
    with pytest.raises(PermissionError):
        TigerBroker().execute(("AAPL", "buy", 1), 100)


# --- approve_entry runs every check --------------------------------------------------------


def test_approve_entry_issues_a_verifiable_order() -> None:
    order = approved_entry()
    assert verify(order) is order
    assert (order.kind, order.side, order.quantity) == ("entry", "buy", 1.0)
    assert order.stop_loss == 9.5 and order.take_profit == 11.0
    assert "signature" not in repr(order)


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"regime": "CRASH"}, "CRASH"),
        ({"data_age_seconds": None}, "data age unknown"),
        ({"fees_ok": False}, "fees too high"),
        ({"when": datetime(2024, 1, 3, 8, 0, tzinfo=ET)}, "market is closed"),
    ],
)
def test_approve_entry_refuses_when_any_check_fails(overrides: dict[str, Any], reason: str) -> None:
    order, why = RiskEngine().approve_entry(stop_loss=9.5, take_profit=11.0, **checks(**overrides))
    assert order is None
    assert reason in why


def test_kill_switch_blocks_entries() -> None:
    risk = RiskEngine()
    risk.kill_switch = True
    order, why = risk.approve_entry(stop_loss=9.5, take_profit=11.0, **checks())
    assert order is None and "kill switch" in why


# --- approve_exit is reduce-only -------------------------------------------------------------


def test_exit_closes_long_with_sell_and_short_with_cover() -> None:
    risk = RiskEngine()
    long_exit = risk.approve_exit(symbol="AAPL", position_quantity=2, quantity=2, reason="t")
    short_exit = risk.approve_exit(symbol="AAPL", position_quantity=-2, quantity=1, reason="t")
    assert (long_exit.kind, long_exit.side) == ("exit", "sell")
    assert (short_exit.kind, short_exit.side) == ("exit", "cover")


@pytest.mark.parametrize(
    ("position", "quantity"), [(2.0, 2.5), (-1.0, 3.0), (0.0, 1.0), (2.0, 0.0), (2.0, -1.0)]
)
def test_exit_can_never_grow_or_flip_a_position(position: float, quantity: float) -> None:
    with pytest.raises(ValueError):
        RiskEngine().approve_exit(
            symbol="AAPL", position_quantity=position, quantity=quantity, reason="t"
        )


def test_exits_are_allowed_while_the_kill_switch_is_on() -> None:
    risk = RiskEngine()
    risk.kill_switch = True
    order = risk.approve_exit(symbol="AAPL", position_quantity=1, quantity=1, reason="t")
    assert order.kind == "exit"


def test_an_exit_order_cannot_open_a_position() -> None:
    broker = PaperBroker(1000, slippage_bps=0)
    order = RiskEngine().approve_exit(symbol="AAPL", position_quantity=1, quantity=1, reason="t")
    with pytest.raises(ValueError, match="existing position"):
        broker.execute(order, 10)
    assert broker.positions() == {}


# --- End to end: every executor order carries a decision id ----------------------------------


def test_executor_entry_and_exit_both_go_through_approved_orders() -> None:
    broker = PaperBroker(1000, slippage_bps=0)
    executor = TradeExecutor(broker, RiskEngine(), FeeModel())
    entry = executor.enter(
        "AAPL",
        entry_price=100,
        stop_price=96,
        take_profit=110,
        when=OPEN,
        daily_pnl=0,
        exposures={},
        data_age_seconds=0,
        halted=False,
        regime="CALM_TREND",
    )
    assert entry is not None and entry["decision_id"]
    exit_fill = executor.manage_bar("AAPL", {"close": 111, "high": 111, "low": 109}, 110)
    assert exit_fill is not None
    assert exit_fill["side"] == "sell"
    assert exit_fill["decision_id"] != entry["decision_id"]
    assert broker.positions() == {}

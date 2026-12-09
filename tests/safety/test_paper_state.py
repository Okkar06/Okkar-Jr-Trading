"""ROADMAP 8 (SAFETY): persisted paper account and startup reconciliation.

Fail closed: anything that does not reconcile turns the kill switch on (and
it stays on across restarts); exits stay allowed; an untrusted file is never
overwritten.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from tests.order_helpers import place
from trading_bot.execution.engine import TradeExecutor
from trading_bot.execution.paper import PaperBroker
from trading_bot.execution.paper_state import (
    PaperStateError,
    PaperStateStore,
    open_paper_broker,
    reconcile,
)
from trading_bot.fees import FeeModel
from trading_bot.risk.engine import RiskEngine
from trading_bot.risk.state import RiskStateStore


def stores(tmp_path: Path) -> tuple[PaperStateStore, RiskStateStore]:
    return PaperStateStore(tmp_path / "paper.json"), RiskStateStore(tmp_path / "risk.json")


def first_session(tmp_path: Path) -> tuple[PaperBroker, RiskEngine]:
    """A normal first run that opens a position and records risk history."""
    paper, risk_store = stores(tmp_path)
    risk = RiskEngine(state_store=risk_store)
    broker = open_paper_broker(paper, risk, starting_cash=1000, slippage_bps=0)
    TradeExecutor(broker, risk, FeeModel())  # records peak equity
    place(broker, "AAPL", "buy", 0.5, 10.01, stop_loss=9.5, take_profit=12, trailing_distance=0.3)
    place(broker, "MSFT", "buy", 1, 20)
    place(broker, "MSFT", "sell", 1, 21)
    return broker, risk


def test_first_run_starts_fresh_and_saves(tmp_path: Path) -> None:
    paper, risk_store = stores(tmp_path)
    risk = RiskEngine(state_store=risk_store)
    broker = open_paper_broker(paper, risk, starting_cash=1000)
    assert not risk.kill_switch
    assert broker.cash == 1000 and broker.positions() == {}
    assert paper.load()["cash"] == Decimal(1000)


def test_restart_before_any_trade_is_clean(tmp_path: Path) -> None:
    for _ in range(2):
        paper, risk_store = stores(tmp_path)
        risk = RiskEngine(state_store=risk_store)
        open_paper_broker(paper, risk, starting_cash=1000)
        assert not risk.kill_switch, risk.state.kill_switch_reason


def test_state_round_trips_exactly_after_a_restart(tmp_path: Path) -> None:
    before, _ = first_session(tmp_path)
    paper, risk_store = stores(tmp_path)
    risk = RiskEngine(state_store=risk_store)
    after = open_paper_broker(paper, risk, starting_cash=1000, slippage_bps=0)
    assert not risk.kill_switch, risk.state.kill_switch_reason
    assert after.ledger() == before.ledger()
    assert after.closed_trades == before.closed_trades == 1
    assert after.positions_by_symbol == before.positions_by_symbol
    assert after.positions_by_symbol["AAPL"].trailing_distance == 0.3
    # The restored broker keeps saving.
    place(after, "AAPL", "sell", 0.5, 11)
    assert paper.load()["positions"] == {}


def test_every_change_is_saved(tmp_path: Path) -> None:
    broker, _ = first_session(tmp_path)
    paper, _ = stores(tmp_path)
    broker.set_trailing_stop("AAPL", 9.9)
    assert paper.load()["positions"]["AAPL"].trailing_stop == 9.9
    broker.daily_pnl = 0
    assert paper.load()["daily_pnl"] == Decimal(0)


def assert_failed_closed(risk: RiskEngine, tmp_path: Path, text: str) -> None:
    assert risk.kill_switch
    assert text in risk.state.kill_switch_reason
    # Persisted: a restart does not clear it.
    assert RiskStateStore(tmp_path / "risk.json").load().kill_switch


@pytest.mark.parametrize(
    "content",
    [
        "{not json",
        "[]",
        json.dumps({"version": 1}),
        "",
    ],
)
def test_corrupt_paper_file_trips_the_kill_switch_and_is_kept(tmp_path: Path, content: str) -> None:
    first_session(tmp_path)
    paper, risk_store = stores(tmp_path)
    paper.path.write_text(content, encoding="utf-8")
    risk = RiskEngine(state_store=risk_store)
    broker = open_paper_broker(paper, risk, starting_cash=1000)
    assert_failed_closed(risk, tmp_path, "unreadable")
    assert broker.positions() == {}
    place(broker, "AAPL", "buy", 1, 10)  # in memory only
    assert paper.path.read_text(encoding="utf-8") == content  # never overwritten


def valid_state(tmp_path: Path) -> dict[str, Any]:
    first_session(tmp_path)
    return json.loads((tmp_path / "paper.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    "corrupt",
    [
        lambda s: s.update(version=2),
        lambda s: s.update(cash="-1"),
        lambda s: s.update(cash="NaN"),
        lambda s: s.update(cash="abc"),
        lambda s: s.update(cash=1000.0),  # money must be a decimal string
        lambda s: s.update(total_fees="-0.01"),
        lambda s: s.update(closed_trades=-1),
        lambda s: s.update(closed_trades=True),
        lambda s: s.update(extra=1),
        lambda s: s.update(positions=[]),
        lambda s: s["positions"]["AAPL"].update(quantity=0),
        lambda s: s["positions"]["AAPL"].update(quantity="1"),
        lambda s: s["positions"]["AAPL"].update(average_price=-1),
        lambda s: s["positions"]["AAPL"].update(entry_fees=-1),
        lambda s: s["positions"]["AAPL"].update(stop_loss=0),
        lambda s: s["positions"]["AAPL"].update(trailing_distance=float("inf")),
        lambda s: s["positions"]["AAPL"].pop("take_profit"),
        lambda s: s["positions"].update({"": s["positions"]["AAPL"]}),
    ],
)
def test_invalid_saved_values_are_rejected(tmp_path: Path, corrupt: Any) -> None:
    state = valid_state(tmp_path)
    corrupt(state)
    paper, _ = stores(tmp_path)
    paper.path.write_text(json.dumps(state), encoding="utf-8")
    with pytest.raises(PaperStateError):
        paper.load()
    risk = RiskEngine(state_store=RiskStateStore(tmp_path / "risk.json"))
    open_paper_broker(paper, risk)
    assert_failed_closed(risk, tmp_path, "unreadable")


def test_missing_paper_file_with_risk_history_trips_the_kill_switch(tmp_path: Path) -> None:
    first_session(tmp_path)
    paper, risk_store = stores(tmp_path)
    paper.path.unlink()
    risk = RiskEngine(state_store=risk_store)
    open_paper_broker(paper, risk, starting_cash=1000)
    assert_failed_closed(risk, tmp_path, "paper state file is missing")


def test_lost_risk_state_trips_the_kill_switch(tmp_path: Path) -> None:
    first_session(tmp_path)
    paper, risk_store = stores(tmp_path)
    risk_store.path.unlink()
    risk = RiskEngine(state_store=risk_store)
    broker = open_paper_broker(paper, risk, starting_cash=1000)
    assert_failed_closed(risk, tmp_path, "risk state is fresh")
    assert set(broker.positions()) == {"AAPL"}  # restored, so it can be closed


def test_restored_shorts_while_shorts_are_disabled_trip_the_kill_switch(tmp_path: Path) -> None:
    paper, risk_store = stores(tmp_path)
    risk = RiskEngine(allow_shorts=True, state_store=risk_store)
    broker = open_paper_broker(paper, risk, starting_cash=1000, allow_shorts=True)
    TradeExecutor(broker, risk, FeeModel())
    place(broker, "AAPL", "short", 1, 10)
    risk = RiskEngine(state_store=risk_store)
    state, problems = reconcile(paper, risk, allow_shorts=False)
    assert state is not None and problems
    open_paper_broker(paper, risk)
    assert_failed_closed(risk, tmp_path, "short positions")


def test_exits_still_work_after_a_failed_reconciliation(tmp_path: Path) -> None:
    first_session(tmp_path)
    paper, risk_store = stores(tmp_path)
    risk_store.path.unlink()
    risk = RiskEngine(state_store=risk_store)
    broker = open_paper_broker(paper, risk, starting_cash=1000, slippage_bps=0)
    executor = TradeExecutor(broker, risk, FeeModel())
    assert risk.kill_switch
    result = executor.manage_bar("AAPL", {"open": 9.0, "high": 9.1, "low": 8.9, "close": 9.0})
    assert result is not None and result["side"] == "sell"
    assert broker.positions() == {}
    assert paper.load()["positions"] == {}


def test_restore_only_on_a_fresh_broker() -> None:
    broker = PaperBroker(1000, slippage_bps=0)
    place(broker, "AAPL", "buy", 1, 10)
    with pytest.raises(RuntimeError):
        broker.restore(
            realized_pnl=Decimal(0),
            total_fees=Decimal(0),
            daily_pnl=Decimal(0),
            closed_trades=0,
            positions={},
        )

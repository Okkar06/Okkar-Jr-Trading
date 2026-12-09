"""Red lines: the risk engine has the final say, fail closed, and the bot never
relaxes risk by itself. ROADMAP 7b: risk state comes from the broker (not the
caller); a total exposure cap; the kill switch, peak equity and trade count
survive restarts; only the human resets the kill switch.

See docs/handoff/014-persisted-risk-state.md.
"""

import ast
import inspect
import json
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from tests.order_helpers import place
from trading_bot import main
from trading_bot.execution.engine import TradeExecutor
from trading_bot.execution.paper import PaperBroker
from trading_bot.fees import FeeModel
from trading_bot.market import ET
from trading_bot.risk.engine import RiskEngine, RiskLimits
from trading_bot.risk.state import RiskState, RiskStateStore

PACKAGE = Path(__file__).parents[2] / "trading_bot"
DAY1 = datetime(2024, 1, 3, 10, 0, tzinfo=ET)
DAY2 = datetime(2024, 1, 4, 10, 0, tzinfo=ET)


def enter(executor: TradeExecutor, symbol: str = "AAPL", **overrides: Any) -> Any:
    values: dict[str, Any] = {
        "entry_price": 100,
        "stop_price": 96,
        "take_profit": 110,
        "when": DAY1,
        "data_age_seconds": 0,
        "halted": False,
        "regime": "CALM_TREND",
    }
    values.update(overrides)
    return executor.enter(symbol, **values)


def assess(**overrides: Any) -> tuple[bool, str]:
    values: dict[str, Any] = {
        "symbol": "NEW",
        "side": "long",
        "quantity": 4.5,
        "price": 100.0,
        "equity": 1000.0,
        "daily_pnl": 0.0,
        "open_positions": {},
        "when": DAY1,
        "data_age_seconds": 0.0,
        "halted": False,
        "fees_ok": True,
        "regime": "CALM_TREND",
    }
    values.update(overrides)
    return RiskEngine(RiskLimits(max_open_positions=5)).assess_entry(**values)


# --- Risk state comes from the broker, never the caller -------------------------------


def test_enter_no_longer_accepts_caller_supplied_risk_state() -> None:
    parameters = inspect.signature(TradeExecutor.enter).parameters
    assert "daily_pnl" not in parameters
    assert "exposures" not in parameters
    with pytest.raises(TypeError):
        enter(TradeExecutor(PaperBroker(1000), RiskEngine(), FeeModel()), daily_pnl=0)


def test_open_broker_positions_count_toward_the_position_limit() -> None:
    broker = PaperBroker(10_000, slippage_bps=0)
    place(broker, "MSFT", "buy", 1, 100)
    place(broker, "NVDA", "buy", 1, 100)
    executor = TradeExecutor(broker, RiskEngine(), FeeModel())  # max 2 positions
    assert enter(executor) is None
    assert set(broker.positions()) == {"MSFT", "NVDA"}


def test_unrealized_losses_count_toward_the_daily_loss_limit() -> None:
    broker = PaperBroker(1000, slippage_bps=0)
    place(broker, "MSFT", "buy", 1, 100)
    broker.mark("MSFT", 60)  # unrealized -40 on ~960 equity: beyond the 3% limit
    executor = TradeExecutor(broker, RiskEngine(), FeeModel())
    assert broker.daily_pnl == 0  # nothing realized yet
    assert enter(executor) is None
    assert set(broker.positions()) == {"MSFT"}


# --- Total exposure cap ---------------------------------------------------------------------


def test_total_exposure_cap_is_100_percent_by_default() -> None:
    assert RiskLimits().max_total_exposure_pct == 1.0


def test_total_exposure_above_equity_is_rejected() -> None:
    # 450 new is within the 50% per-position cap, but 600 + 450 > 1000 total.
    assert assess(open_positions={"A": 600.0}) == (False, "maximum total exposure exceeded")
    assert assess(open_positions={"A": 500.0})[0] is True


@pytest.mark.parametrize("bad", [0.0, 1.5, float("nan")])
def test_invalid_total_exposure_limit_is_rejected(bad: float) -> None:
    with pytest.raises(ValueError):
        RiskLimits(max_total_exposure_pct=bad)


# --- Persisted state survives restarts ------------------------------------------------------


def test_kill_switch_survives_a_restart(tmp_path: Path) -> None:
    store = RiskStateStore(tmp_path / "risk_state.json")
    RiskEngine(state_store=store).trip_kill_switch("test trip")
    restarted = RiskEngine(state_store=RiskStateStore(tmp_path / "risk_state.json"))
    assert restarted.kill_switch is True
    assert restarted.state.kill_switch_reason == "test trip"


def test_peak_equity_survives_a_restart_and_drawdown_uses_it(tmp_path: Path) -> None:
    path = tmp_path / "risk_state.json"
    TradeExecutor(PaperBroker(1000), RiskEngine(state_store=RiskStateStore(path)), FeeModel())
    # Restart with less money: the old peak still counts for the drawdown check.
    broker = PaperBroker(800, slippage_bps=0)
    risk = RiskEngine(state_store=RiskStateStore(path))
    executor = TradeExecutor(broker, risk, FeeModel())
    assert executor.peak_equity == 1000
    assert enter(executor) is None  # 800 vs peak 1000 is a 20% drawdown (> 15%)
    assert risk.kill_switch is True
    assert "drawdown" in RiskStateStore(path).load().kill_switch_reason


def test_trade_count_survives_a_restart_and_rolls_over_daily(tmp_path: Path) -> None:
    path = tmp_path / "risk_state.json"
    first = TradeExecutor(
        PaperBroker(10_000, slippage_bps=0),
        RiskEngine(state_store=RiskStateStore(path)),
        FeeModel(),
        max_trades_per_day=1,
    )
    assert enter(first) is not None
    restarted = TradeExecutor(
        PaperBroker(10_000, slippage_bps=0),
        RiskEngine(state_store=RiskStateStore(path)),
        FeeModel(),
        max_trades_per_day=1,
    )
    assert restarted.trades_today == 1
    assert enter(restarted, "MSFT") is None  # limit already used today
    assert enter(restarted, "MSFT", when=DAY2) is not None  # new trading day


def test_failed_flatten_kill_switch_is_persisted(tmp_path: Path) -> None:
    path = tmp_path / "risk_state.json"
    broker = PaperBroker(1000, slippage_bps=0)
    place(broker, "AAPL", "buy", 1, 10)
    executor = TradeExecutor(broker, RiskEngine(state_store=RiskStateStore(path)), FeeModel())
    with pytest.raises(Exception, match="flatten"):
        executor.flatten(datetime(2024, 1, 3, 15, 50, tzinfo=ET), {})  # no price: fails
    assert RiskStateStore(path).load().kill_switch is True


# --- A damaged state file fails closed ---------------------------------------------------------


@pytest.mark.parametrize(
    "content",
    [
        "{not json",
        "[]",
        json.dumps({"kill_switch": False}),  # missing keys
        json.dumps({**RiskState().__dict__, "peak_equity": -5}),
        json.dumps({**RiskState().__dict__, "trades_today": "many"}),
        json.dumps({**RiskState().__dict__, "kill_switch": "no"}),
        json.dumps({**RiskState().__dict__, "extra": 1}),
    ],
)
def test_corrupt_state_file_turns_the_kill_switch_on(tmp_path: Path, content: str) -> None:
    path = tmp_path / "risk_state.json"
    path.write_text(content, encoding="utf-8")
    risk = RiskEngine(state_store=RiskStateStore(path))
    assert risk.kill_switch is True
    assert "unreadable" in risk.state.kill_switch_reason


def test_missing_state_file_is_a_fresh_start(tmp_path: Path) -> None:
    assert RiskEngine(state_store=RiskStateStore(tmp_path / "none.json")).kill_switch is False


def test_state_is_written_atomically_as_valid_json(tmp_path: Path) -> None:
    path = tmp_path / "risk_state.json"
    RiskEngine(state_store=RiskStateStore(path)).trip_kill_switch("x")
    assert json.loads(path.read_text(encoding="utf-8"))["kill_switch"] is True
    assert [p.name for p in tmp_path.iterdir()] == ["risk_state.json"]  # no temp files left


# --- Only the human turns the kill switch off ---------------------------------------------------


def test_the_kill_switch_cannot_be_turned_off_by_assignment() -> None:
    risk = RiskEngine()
    risk.kill_switch = True
    with pytest.raises(PermissionError):
        risk.kill_switch = False
    assert risk.kill_switch is True


def test_only_the_cli_command_calls_reset_kill_switch() -> None:
    callers = []
    for path in PACKAGE.rglob("*.py"):
        name = path.relative_to(PACKAGE).as_posix()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and getattr(node.func, "attr", None) == "reset_kill_switch"
            ):
                callers.append(name)
    assert callers == ["main.py"]


def test_cli_reset_requires_confirm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "risk_state.json"
    monkeypatch.setenv("RISK_STATE_PATH", str(path))
    RiskEngine(state_store=RiskStateStore(path)).trip_kill_switch("max drawdown")

    assert main.main(["reset-kill-switch"]) == 2
    assert RiskStateStore(path).load().kill_switch is True
    assert "max drawdown" in capsys.readouterr().out

    assert main.main(["reset-kill-switch", "--confirm"]) == 0
    assert RiskStateStore(path).load().kill_switch is False
    assert main.main(["reset-kill-switch"]) == 0  # already off: nothing to do

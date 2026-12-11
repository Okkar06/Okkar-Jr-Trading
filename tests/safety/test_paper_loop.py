"""ROADMAP 13 (SAFETY): the intraday paper loop, end to end on a fake feed.

premarket check -> signal -> risk engine -> ApprovedOrder -> paper fill ->
manage -> flatten, every step in a JSON-lines decision log with a decision_id.
The loop must trade exactly like the backtester on the same bars, and fail
closed on stale data, unknown halts, overnight positions and save failures.
"""

from __future__ import annotations

import json
import random
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from trading_bot import main
from trading_bot.ai.client import NewsDecision
from trading_bot.backtest.engine import run_backtest
from trading_bot.clock import FakeClock
from trading_bot.execution.engine import TradeExecutor
from trading_bot.execution.paper import PaperBroker
from trading_bot.fees import FeeModel
from trading_bot.paper_loop import PaperLoop, ReplayFeed, build_paper_loop, run_session
from trading_bot.risk.engine import RiskEngine
from trading_bot.strategies.spec_engine import StrategySpec

ET = ZoneInfo("America/New_York")
FEES = FeeModel(minimum_per_order_usd=0.5)


def make_spec(
    regimes: tuple[str, ...] = ("CALM_TREND", "SIDEWAYS"),
    timeframe: str = "1min",
    side: str = "long",
    trailing: float | None = None,
) -> StrategySpec:
    exits: dict[str, Any] = {
        "stop_loss": {"type": "percent", "value": 0.01},
        "take_profit": {"type": "percent", "value": 0.02},
    }
    if trailing is not None:
        exits["trailing_stop"] = {"type": "percent", "value": trailing}
    return StrategySpec.model_validate(
        {
            "name": "loop-test",
            "version": "1",
            "description": "test",
            "source": {"tool": "manual"},
            "timeframe": timeframe,
            "universe": "default",
            "allowed_regimes": list(regimes),
            "indicators": [{"id": "ma", "type": "SMA", "params": {"period": 2}}],
            "entry": [{"left": "close", "operator": ">", "right": "ma"}],
            "exit": exits,
            "side": side,
        }
    )


def bar(day: date, minute: int, close: float, **override: float) -> dict[str, Any]:
    stamp = datetime(day.year, day.month, day.day, 9, 30, tzinfo=ET) + timedelta(minutes=minute)
    row = {
        "timestamp": stamp,
        "open": close,
        "high": close + 0.005,
        "low": close - 0.005,
        "close": close,
        "volume": 1000,
    }
    row.update(override)
    return row


DAY = date(2024, 1, 3)


def calm_day(day: date = DAY, until: int = 390) -> list[dict[str, Any]]:
    """Flat at 10, a quiet signal at 09:35 (10.02), then flat at 10.02:
    one entry at 09:36, closed by the 15:50 flatten."""
    bars = [bar(day, minute, 10.0) for minute in range(5)]
    bars += [bar(day, minute, 10.02) for minute in range(5, until)]
    return bars


def session(
    tmp_path: Path,
    bars: list[dict[str, Any]],
    *,
    spec: StrategySpec | None = None,
    news: dict[str, Any] | None = None,
    halted: dict[str, bool | None] | None = None,
    alerts: list[str] | None = None,
    start: datetime | None = None,
) -> tuple[PaperLoop, FakeClock]:
    clock = FakeClock(start or bars[0]["timestamp"])
    feed = ReplayFeed({"AAPL": bars}, timeframe="1min", halted=halted)
    loop = build_paper_loop(
        specs=[spec or make_spec()],
        symbols=["AAPL"],
        feed=feed,
        clock=clock,
        fees=FEES,
        state_dir=tmp_path / "state",
        starting_cash=1000,
        news=news,
        alert=(alerts.append if alerts is not None else None),
    )
    return loop, clock


def replay(loop: PaperLoop, clock: FakeClock, until: datetime) -> None:
    run_session(loop, clock, lambda seconds: clock.advance(seconds=seconds), until=until)


def decisions(tmp_path: Path) -> list[dict[str, Any]]:
    path = tmp_path / "state" / "decisions.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def end_of(bars: list[dict[str, Any]]) -> datetime:
    last: datetime = bars[-1]["timestamp"]
    return last + timedelta(minutes=1)


# --- End to end -----------------------------------------------------------------------------


def test_a_full_paper_session_end_to_end(tmp_path: Path) -> None:
    bars = calm_day()
    loop, clock = session(tmp_path, bars)
    replay(loop, clock, end_of(bars))
    assert loop.broker.positions() == {}
    assert loop.broker.closed_trades == 1
    log = decisions(tmp_path)
    kinds = [row["decision"] for row in log]
    assert kinds[0] == "PREMARKET"
    for step in ("SIGNAL", "ENTER", "FILL", "EXIT"):
        assert step in kinds, step
    assert kinds.index("SIGNAL") < kinds.index("ENTER") < kinds.index("FILL") < kinds.index("EXIT")
    assert all(row["decision_id"] and row["time"] for row in log)
    enter = next(row for row in log if row["decision"] == "ENTER")
    fill = next(row for row in log if row["decision"] == "FILL")
    assert fill["decision_id"] == enter["inputs"]["decision_id"]  # the ApprovedOrder's id
    exit_row = next(row for row in log if row["decision"] == "EXIT")
    assert exit_row["reason"] == "flatten"
    exit_time = datetime.fromisoformat(exit_row["time"]).astimezone(ET)
    assert (exit_time.date(), exit_time.hour, exit_time.minute // 10) == (DAY, 15, 5)


def test_the_loop_trades_exactly_like_the_backtester(tmp_path: Path) -> None:
    """Same bars, same fees and slippage: the paper loop and the backtester
    end with the same money to the cent, over several days and exits."""
    rng = random.Random(4)
    bars: list[dict[str, Any]] = []
    for day in (date(2024, 1, 3), date(2024, 1, 4), date(2024, 1, 5)):
        price = 10.0
        for minute in range(390):
            price = max(1.0, price * (1 + rng.uniform(-0.002, 0.0022)))
            spread = price * rng.uniform(0.0005, 0.004)
            bars.append(
                bar(
                    day,
                    minute,
                    round(price, 4),
                    open=round(price + rng.uniform(-spread, spread) / 2, 4),
                    high=round(price + spread, 4),
                    low=round(price - spread, 4),
                )
            )
    spec = make_spec(("CALM_TREND", "SIDEWAYS", "JUMPY"), trailing=0.008)
    report = run_backtest(spec, bars, starting_equity=1000, fees=FEES, slippage_bps=5)
    assert report.trades >= 5
    loop, clock = session(tmp_path, bars, spec=spec)
    replay(loop, clock, end_of(bars))
    assert loop.broker.closed_trades == report.trades
    assert loop.broker.equity() == pytest.approx(report.final_equity, abs=1e-9)
    assert loop.broker.total_fees == pytest.approx(report.total_fees, abs=1e-9)


# --- Fail closed ----------------------------------------------------------------------------


def test_stale_data_blocks_entries(tmp_path: Path) -> None:
    bars = calm_day(until=60)
    # The loop wakes up an hour late: every bar is old when it is first seen.
    loop, _clock = session(tmp_path, bars, start=end_of(bars) + timedelta(hours=1))
    loop.step()
    assert loop.broker.closed_trades == 0 and loop.broker.positions() == {}
    reasons = [row["reason"] for row in decisions(tmp_path) if row["decision"] == "SKIP"]
    assert "market data is stale" in reasons


def test_unknown_halt_status_blocks_entries(tmp_path: Path) -> None:
    bars = calm_day(until=60)
    loop, clock = session(tmp_path, bars, halted={"AAPL": None})
    replay(loop, clock, end_of(bars))
    assert loop.broker.positions() == {}
    assert "halt status unknown" in [row["reason"] for row in decisions(tmp_path)]


def test_a_halted_symbol_is_not_entered(tmp_path: Path) -> None:
    bars = calm_day(until=60)
    loop, clock = session(tmp_path, bars, halted={"AAPL": True})
    replay(loop, clock, end_of(bars))
    assert loop.broker.positions() == {}
    assert "symbol is halted" in [row["reason"] for row in decisions(tmp_path)]


@pytest.mark.parametrize(
    ("news", "expected"),
    [
        (
            {"AAPL": NewsDecision(decision="SKIP", reason="lawsuit", confidence=0.9)},
            "SKIP (lawsuit)",
        ),
        ({}, "no premarket news check"),
    ],
)
def test_the_news_check_can_only_block(tmp_path: Path, news: dict[str, Any], expected: str) -> None:
    bars = calm_day(until=60)
    loop, clock = session(tmp_path, bars, news=news)
    replay(loop, clock, end_of(bars))
    assert loop.broker.positions() == {} and loop.broker.closed_trades == 0
    assert any(expected in row["reason"] for row in decisions(tmp_path))


def test_news_ok_does_not_create_a_trade_by_itself(tmp_path: Path) -> None:
    flat = [bar(DAY, minute, 10.0) for minute in range(60)]  # never signals
    ok = {"AAPL": NewsDecision(decision="OK", reason="quiet", confidence=0.9)}
    loop, clock = session(tmp_path, flat, news=ok)
    replay(loop, clock, end_of(flat))
    assert loop.broker.closed_trades == 0 and loop.broker.positions() == {}


def test_positions_held_overnight_trip_the_kill_switch_and_still_close(tmp_path: Path) -> None:
    alerts: list[str] = []
    first = calm_day(until=60)  # the session stops at 10:29 with a position open
    loop, clock = session(tmp_path, first, alerts=alerts)
    replay(loop, clock, end_of(first))
    assert set(loop.broker.positions()) == {"AAPL"}

    next_day = calm_day(date(2024, 1, 4))
    loop, clock = session(tmp_path, next_day, alerts=alerts)  # restart from saved state
    replay(loop, clock, end_of(next_day))
    assert loop.risk.kill_switch
    assert "held overnight" in loop.risk.state.kill_switch_reason
    assert any("held overnight" in alert for alert in alerts)
    assert loop.broker.positions() == {}  # the flatten still closed it
    assert [row for row in decisions(tmp_path) if row["decision"] == "ENTER"][1:] == []


def test_a_restart_during_the_day_keeps_the_trade_count(tmp_path: Path) -> None:
    bars = calm_day(until=60)
    loop, clock = session(tmp_path, bars)
    replay(loop, clock, end_of(bars))
    assert loop.risk.state.trades_today == 1
    later = [bar(DAY, minute, 10.02) for minute in range(60, 120)]
    loop, clock = session(tmp_path, later)
    replay(loop, clock, end_of(later))
    assert loop.risk.state.trades_today == 1
    assert not loop.risk.kill_switch


def test_a_bad_bar_alerts_and_keeps_the_position(tmp_path: Path) -> None:
    alerts: list[str] = []
    bars = calm_day(until=40)
    bars[20] = {**bars[20], "low": bars[20]["close"] + 1}  # low above close
    loop, clock = session(tmp_path, bars, alerts=alerts)
    replay(loop, clock, end_of(bars))
    assert set(loop.broker.positions()) == {"AAPL"}
    assert any("could not manage AAPL" in alert for alert in alerts)


def test_a_missing_bar_before_the_entry_skips_it(tmp_path: Path) -> None:
    bars = calm_day(until=40)
    del bars[6]  # the 09:36 entry bar is missing
    loop, clock = session(tmp_path, bars)
    replay(loop, clock, end_of(bars))
    assert "missing bar before the entry" in [row["reason"] for row in decisions(tmp_path)]


def test_no_trading_on_a_market_holiday(tmp_path: Path) -> None:
    bars = calm_day(date(2024, 12, 25), until=60)
    loop, clock = session(tmp_path, bars)
    replay(loop, clock, end_of(bars))
    assert loop.broker.closed_trades == 0 and loop.broker.positions() == {}
    assert "not a trading day" in decisions(tmp_path)[0]["reason"]


def test_crash_is_logged_as_crash(tmp_path: Path) -> None:
    crash = [bar(DAY, minute, close) for minute, close in enumerate([10, 9.8, 9.6, 9.45, 9.3])]
    crash += [bar(DAY, minute, 9.35) for minute in range(5, 30)]
    loop, clock = session(tmp_path, crash, spec=make_spec(("CALM_TREND", "SIDEWAYS", "JUMPY")))
    replay(loop, clock, end_of(crash))
    assert "CRASH regime blocks new entries" in [row["reason"] for row in decisions(tmp_path)]


@pytest.mark.parametrize(
    "spec", [make_spec(timeframe="5min"), make_spec(side="short")], ids=["timeframe", "short"]
)
def test_unsuitable_strategies_are_refused_at_start(tmp_path: Path, spec: StrategySpec) -> None:
    with pytest.raises(ValueError):
        session(tmp_path, calm_day(until=10), spec=spec)


def test_a_session_starts_with_the_kill_switch_alerted(tmp_path: Path) -> None:
    alerts: list[str] = []
    bars = calm_day(until=10)
    loop, _ = session(tmp_path, bars)
    loop.risk.trip_kill_switch("test")
    session(tmp_path, bars, alerts=alerts)
    assert any("kill switch on" in alert for alert in alerts)


# --- A fill that cannot be saved ------------------------------------------------------------


class FailingStore:
    def save(self, broker: PaperBroker) -> None:
        raise PermissionError(13, "Access is denied")


def test_a_fill_that_cannot_be_saved_is_kept_and_trips_the_kill_switch() -> None:
    alerts: list[str] = []
    broker = PaperBroker(1000, slippage_bps=0)
    risk = RiskEngine()
    executor = TradeExecutor(broker, risk, FeeModel(), alert=alerts.append)
    broker._store = FailingStore()  # type: ignore[assignment]
    result = executor.enter(
        "AAPL",
        entry_price=100,
        stop_price=96,
        take_profit=110,
        when=datetime(2024, 1, 3, 10, 0, tzinfo=ET),
        data_age_seconds=0,
        halted=False,
        regime="CALM_TREND",
    )
    assert result is not None and result["quantity"] > 0  # the fill is reported
    assert set(broker.positions()) == {"AAPL"}
    assert risk.kill_switch and "could not be saved" in risk.state.kill_switch_reason
    assert alerts and "Kill switch on" in alerts[0]
    # Exits still work, and their fill is kept even though the save fails again.
    closed = executor.manage_bar("AAPL", {"open": 95, "high": 95, "low": 94, "close": 95})
    assert closed is not None and broker.positions() == {}


# --- CLI -----------------------------------------------------------------------------------


def test_cli_paper_replay_runs_the_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    specs = tmp_path / "specs"
    specs.mkdir()
    (specs / "loop-test.yaml").write_text(
        json.dumps(make_spec().model_dump(mode="json")), encoding="utf-8"
    )
    csv = tmp_path / "bars.csv"
    rows = ["timestamp,symbol,open,high,low,close,volume"]
    for row in calm_day(until=390):
        rows.append(
            f"{row['timestamp'].isoformat()},AAPL,{row['open']},{row['high']},{row['low']},"
            f"{row['close']},{row['volume']}"
        )
    csv.write_text("\n".join(rows) + "\n", encoding="utf-8")
    monkeypatch.setattr(main, "eligible_strategies", lambda mode: ["loop-test"])
    monkeypatch.setattr(main, "SPECS_DIR", specs)
    state = tmp_path / "state"
    code = main.main(["paper", "--replay", str(csv), "--symbol", "AAPL", "--state-dir", str(state)])
    assert code == 0
    output = json.loads(capsys.readouterr().out)
    assert output["closed_trades"] == 1 and output["kill_switch"] is False
    assert (state / "decisions.jsonl").exists() and (state / "paper_state.json").exists()


def test_cli_paper_without_a_feed_still_refuses(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "eligible_strategies", lambda mode: ["loop-test"])
    with pytest.raises(RuntimeError, match="no orders were submitted"):
        main.main(["paper"])

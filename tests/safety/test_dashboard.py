"""ROADMAP 18: the dashboard is local, sends no telemetry, is read-only
except the kill switch (behind a confirmation), and shows the real state."""

from __future__ import annotations

import json
import tomllib
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from streamlit.testing.v1 import AppTest

from tests.safety.test_paper_loop import DAY, calm_day, end_of, replay, session
from trading_bot import main
from trading_bot.clock import FakeClock
from trading_bot.dashboard.view import build_view, signed_money
from trading_bot.market import ET
from trading_bot.risk.state import RiskStateStore

ROOT = Path(__file__).parents[2]
APP = ROOT / "trading_bot/dashboard/app.py"


# --- Local only, no telemetry -----------------------------------------------------------------


def test_streamlit_config_is_local_and_sends_no_usage_stats() -> None:
    config = tomllib.loads((ROOT / ".streamlit/config.toml").read_text(encoding="utf-8"))
    assert config["server"]["address"] == "127.0.0.1"
    assert config["server"]["headless"] is True
    assert config["server"]["enableXsrfProtection"] is True
    assert config["browser"]["gatherUsageStats"] is False


def test_the_launcher_always_passes_local_and_no_telemetry_flags() -> None:
    command = main.dashboard_command(8501)
    flags = dict(zip(command[5::2], command[6::2], strict=True))
    assert command[1:4] == ["-m", "streamlit", "run"]
    assert flags["--server.address"] == "127.0.0.1"
    assert flags["--browser.gatherUsageStats"] == "false"
    assert flags["--server.headless"] == "true"
    for port in (80, 0, 70000):
        with pytest.raises(ValueError):
            main.dashboard_command(port)


def test_cli_dashboard_runs_the_fixed_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict[str, Any]] = []

    class Done:
        returncode = 0

    def run(command: list[str], env: dict[str, str], check: bool) -> Done:
        calls.append({"command": command, "env": env})
        return Done()

    monkeypatch.setattr(main.subprocess, "run", run)
    assert main.main(["dashboard", "--state-dir", str(tmp_path), "--port", "8600"]) == 0
    [call] = calls
    assert call["command"] == main.dashboard_command(8600)
    assert call["env"]["OKJ_STATE_DIR"] == str(tmp_path)
    assert call["env"]["OKJ_MODE"] == "PAPER"
    assert main.main(["dashboard", "--port", "22"]) == 2


# --- The view shows the real state ------------------------------------------------------------


def paper_day(tmp_path: Path, until: int = 390) -> Path:
    bars = calm_day(until=until)
    loop, clock = session(tmp_path, bars)
    replay(loop, clock, end_of(bars))
    return tmp_path / "state"


def at(hour: int, minute: int) -> FakeClock:
    return FakeClock(datetime(DAY.year, DAY.month, DAY.day, hour, minute, tzinfo=ET))


def test_view_matches_the_paper_account(tmp_path: Path) -> None:
    state = paper_day(tmp_path)
    paper = json.loads((state / "paper_state.json").read_text(encoding="utf-8"))
    view = build_view(state, at(16, 30))
    assert float(view.net_pnl_today) == pytest.approx(float(paper["daily_pnl"]))
    assert view.equity is not None and float(view.equity) == pytest.approx(float(paper["cash"]))
    assert view.positions == {}
    assert view.status == "Market closed"
    assert view.decisions and view.decisions[0]["decision"] in {"EXIT", "PREMARKET"}
    assert len(view.equity_curve) == 1
    assert view.errors == []


def test_stale_data_is_shown_not_hidden(tmp_path: Path) -> None:
    state = paper_day(tmp_path, until=60)  # the last bar is 10:29, complete at 10:30
    assert (state / "heartbeat.json").exists()
    view = build_view(state, at(11, 0))
    assert view.stale and view.status == "No recent activity"
    assert view.last_update_et is not None
    fresh = build_view(state, at(10, 31))
    assert not fresh.stale and fresh.status == "Running"


def test_kill_switch_and_open_positions_are_shown(tmp_path: Path) -> None:
    state = paper_day(tmp_path, until=60)
    store = RiskStateStore(state / "risk_state.json")
    risk = store.load()
    risk.kill_switch, risk.kill_switch_reason = True, "drawdown"
    store.save(risk)
    view = build_view(state, at(10, 31))
    assert view.status == "Kill switch active" and view.kill_switch_reason == "drawdown"
    assert set(view.positions) == {"AAPL"}
    assert "Kill switch is ON: drawdown" in view.alerts


def test_empty_state_explains_what_to_do(tmp_path: Path) -> None:
    view = build_view(tmp_path / "nothing", at(10, 0))
    assert view.equity is None and view.net_pnl_today == 0
    assert any("Start a paper session first" in error for error in view.errors)


def test_loss_limit_usage_and_drawdown(tmp_path: Path) -> None:
    state = paper_day(tmp_path)
    paper_path = state / "paper_state.json"
    paper = json.loads(paper_path.read_text(encoding="utf-8"))
    paper["daily_pnl"] = "-10"
    paper_path.write_text(json.dumps(paper), encoding="utf-8")
    risk_store = RiskStateStore(state / "risk_state.json")
    risk = risk_store.load()
    risk.peak_equity = float(paper["cash"]) * 1.25
    risk_store.save(risk)
    view = build_view(state, at(16, 30))
    assert view.daily_loss_limit is not None
    assert view.loss_limit_used == pytest.approx(10 / float(view.daily_loss_limit))
    assert view.drawdown == pytest.approx(0.2)


def test_money_signs_never_rely_on_color() -> None:
    from decimal import Decimal

    assert signed_money(Decimal("1.234")) == "+$1.23"
    assert signed_money(Decimal("-1.235")) == "−$1.24"
    assert signed_money(Decimal(0)) == "$0.00"


# --- The page: read-only except the kill switch ----------------------------------------------


def page(state: Path, monkeypatch: pytest.MonkeyPatch, mode: str = "PAPER") -> AppTest:
    monkeypatch.setenv("OKJ_STATE_DIR", str(state))
    monkeypatch.setenv("OKJ_MODE", mode)
    app = AppTest.from_file(str(APP), default_timeout=30)
    app.run()
    assert not app.exception
    return app


def test_the_only_control_is_the_kill_switch_behind_a_confirmation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = paper_day(tmp_path)
    app = page(state, monkeypatch)
    assert [button.label for button in app.button] == ["Stop trading now"]
    assert [box.label for box in app.checkbox] == ["I want to stop all new trades now"]
    for kind in ("text_input", "number_input", "selectbox", "slider", "radio", "toggle"):
        assert len(getattr(app, kind)) == 0, kind
    # Without the confirmation the button is disabled; a user can't press it
    # (AppTest refuses to click a disabled widget, as a browser would).
    assert app.button[0].disabled
    assert not RiskStateStore(state / "risk_state.json").load().kill_switch


def test_confirmed_kill_switch_turns_on_and_persists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = paper_day(tmp_path)
    app = page(state, monkeypatch)
    app.checkbox[0].check().run()
    app.button[0].click().run()
    saved = RiskStateStore(state / "risk_state.json").load()
    assert saved.kill_switch and saved.kill_switch_reason == "kill switch set from the dashboard"
    # Once on, the page offers no way to turn it off.
    again = page(state, monkeypatch)
    assert len(again.button) == 0 and len(again.checkbox) == 0


def test_live_mode_is_unmistakable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = paper_day(tmp_path)
    live = page(state, monkeypatch, mode="LIVE")
    assert any("LIVE" in item.value for item in live.markdown)
    paper = page(state, monkeypatch)
    assert not any("LIVE" in item.value for item in paper.markdown)


def test_untrusted_text_is_never_rendered_as_markdown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = paper_day(tmp_path)
    log = state / "decisions.jsonl"
    evil = "**click** <img src=x onerror=alert(1)> [here](http://evil.example)"
    row = {
        "time": (datetime.now(ET) - timedelta(minutes=1)).isoformat(),
        "decision_id": "x",
        "symbol": "AAPL",
        "decision": "SKIP",
        "reason": evil,
        "inputs": {},
        "outcome": "no order",
    }
    with log.open("a", encoding="utf-8") as file:
        file.write(json.dumps(row) + "\n")
    app = page(state, monkeypatch)
    assert not any(evil in item.value for item in app.markdown)

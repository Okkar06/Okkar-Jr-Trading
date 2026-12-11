"""ROADMAP 17: the end-of-day review is built from real paper state."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from tests.safety.test_paper_loop import DAY, calm_day, end_of, replay, session
from trading_bot import main
from trading_bot.review.report import build_review, render, write_review


def run_session(tmp_path: Path, until: int = 390) -> Path:
    bars = calm_day(until=until)
    loop, clock = session(tmp_path, bars)
    replay(loop, clock, end_of(bars))
    return tmp_path / "state"


def test_review_matches_the_paper_account_to_the_cent(tmp_path: Path) -> None:
    state = run_session(tmp_path)
    review = build_review(state, DAY)
    assert len(review.trades) == 1
    trade = review.trades[0]
    assert (trade.symbol, trade.strategy, trade.exit_reason) == ("AAPL", "loop-test", "flatten")
    assert trade.entry_time == "09:36" and trade.exit_time.startswith("15:5")
    paper = json.loads((state / "paper_state.json").read_text(encoding="utf-8"))
    assert review.net_pnl.quantize(Decimal("0.01")) == Decimal(paper["daily_pnl"]).quantize(
        Decimal("0.01")
    )
    assert review.fees == Decimal(paper["total_fees"])
    assert review.issues == []
    assert review.strategy_results() == {"loop-test": review.net_pnl}


def test_review_lists_skips_with_reasons(tmp_path: Path) -> None:
    bars = calm_day(until=60)
    loop, clock = session(tmp_path, bars, halted={"AAPL": None})
    replay(loop, clock, end_of(bars))
    review = build_review(tmp_path / "state", DAY)
    assert review.trades == []
    assert review.skips["halt status unknown"] >= 1


def test_review_reports_open_positions_kill_switch_and_alerts(tmp_path: Path) -> None:
    bars = calm_day(until=40)
    bars[20] = {**bars[20], "low": bars[20]["close"] + 1}  # a bad bar: an ALERT
    loop, clock = session(tmp_path, bars)
    replay(loop, clock, end_of(bars))
    loop.risk.trip_kill_switch("manual test")
    review = build_review(tmp_path / "state", DAY)
    assert review.open_positions == {"AAPL": pytest.approx(review.open_positions["AAPL"])}
    text = " ".join(review.issues)
    assert "could not manage AAPL" in text
    assert "Kill switch is ON: manual test" in text
    assert "Positions still open after the session: AAPL." in text
    assert "AAPL was entered and never exited in the log." in text


def test_a_tampered_log_disagrees_with_the_paper_account(tmp_path: Path) -> None:
    state = run_session(tmp_path)
    log = state / "decisions.jsonl"
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    for row in rows:
        if row["decision"] == "EXIT":
            row["inputs"]["fill_price"] = 999.0
    log.write_text(
        "\n".join(json.dumps(row) for row in rows) + "\nnot json\n[1, 2]\n", encoding="utf-8"
    )
    review = build_review(state, DAY)
    text = " ".join(review.issues)
    assert "does not match the decision log" in text
    assert "2 decision log line(s) could not be read" in text


def test_review_of_a_day_without_records(tmp_path: Path) -> None:
    review = build_review(tmp_path / "missing", date(2024, 1, 5))
    assert review.trades == [] and review.net_pnl == 0
    assert "No decision log" in review.issues[0]
    assert "Nothing recorded." not in render(review)


def test_rendered_review_shows_units_signs_and_et_times(tmp_path: Path) -> None:
    state = run_session(tmp_path)
    text = render(build_review(state, DAY))
    assert "# End-of-day review: Wednesday 03 January 2024 (New York)" in text
    assert "- Net P&L after fees: " in text and ("+$" in text or "-$" in text)
    assert "| Time (ET) |" in text and "| 09:36-15:5" in text
    assert "## Skipped entries" in text and "## What went wrong" in text
    path = write_review(tmp_path / "out" / "review.md", build_review(state, DAY))
    assert path.read_text(encoding="utf-8") == text


def test_cli_review_writes_markdown_or_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    state = run_session(tmp_path)
    out = tmp_path / "review.md"
    assert (
        main.main(
            ["review", "--date", "2024-01-03", "--state-dir", str(state), "--output", str(out)]
        )
        == 0
    )
    assert out.exists()
    capsys.readouterr()  # drop the printed path
    assert main.main(["review", "--date", "2024-01-03", "--state-dir", str(state), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["trades"] == 1 and data["date"] == "2024-01-03"
    assert main.main(["review", "--date", "03/01/2024"]) == 2

"""ROADMAP 16 (SAFETY): stages, deposit ledger, promotion report.

Report only (never moves money or changes stages), drawdown as a fraction,
Decimal money, and a test for every criterion at its boundary.
"""

from __future__ import annotations

import ast
import sqlite3
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from trading_bot import main
from trading_bot.stages.config import load_stages
from trading_bot.stages.ledger import StageLedger
from trading_bot.stages.promotion import promotion_report

ROOT = Path(__file__).parents[2]
RULES = load_stages().promotion


def passing(**overrides: Any) -> dict[str, Any]:
    """Inputs that pass every criterion exactly at its limit."""
    inputs: dict[str, Any] = {
        "trading_days": RULES.min_trading_days,
        "trades": RULES.min_trades,
        "net_pnl": "0.01",
        "max_drawdown": RULES.max_drawdown_pct,
        "risk_violations": 0,
        "recent_daily_pnl": ["0"],
        "in_drawdown": False,
        "current_stage_index": 0,
    }
    inputs.update(overrides)
    return inputs


def failed(report: dict[str, Any]) -> list[str]:
    return [name for name, ok in report["criteria"].items() if not ok]


def test_every_criterion_passes_at_its_limit() -> None:
    report = promotion_report(**passing())
    assert report["result"] == "PASS"
    assert report["recommendation"] == "NEXT STEP ONLY: Stage 2"
    assert report["action"].startswith("report only")


@pytest.mark.parametrize(
    ("change", "criterion"),
    [
        ({"trading_days": RULES.min_trading_days - 1}, "minimum trading days"),
        ({"trades": RULES.min_trades - 1}, "minimum trades"),
        ({"net_pnl": "0"}, "net profit after fees"),
        ({"net_pnl": "-0.01"}, "net profit after fees"),
        (
            {"max_drawdown": Decimal(str(RULES.max_drawdown_pct)) + Decimal("0.0001")},
            "maximum drawdown",
        ),
        ({"risk_violations": 1}, "no risk-engine violations"),
    ],
)
def test_each_criterion_fails_just_past_its_limit(change: dict[str, Any], criterion: str) -> None:
    report = promotion_report(**passing(**change))
    assert report["result"] == "FAIL"
    assert failed(report) == [criterion]
    assert report["recommendation"] == "DO NOT ADD FUNDS: current stage criteria failed"


def test_drawdown_is_a_fraction_not_a_percent() -> None:
    """AUDIT #22: 0.2 used to mean 0.2% and pass. Now 0.2 is 20% and fails
    (the limit is 15%), and a percent-style 20 is refused outright."""
    assert failed(promotion_report(**passing(max_drawdown=0.2))) == ["maximum drawdown"]
    for value in (20, 1.5, -0.01, "nan", "inf"):
        with pytest.raises(ValueError):
            promotion_report(**passing(max_drawdown=value))


@pytest.mark.parametrize(
    ("live", "paper", "ok"),
    [
        ("95", "100", True),  # exactly 5% worse
        ("94.99", "100", False),
        ("-105", "-100", True),  # a loss within 5% of the paper loss
        ("-105.01", "-100", False),
        ("0", "0", True),
    ],
)
def test_live_must_stay_within_the_paper_tolerance(live: str, paper: str, ok: bool) -> None:
    report = promotion_report(**passing(live_pnl=live, paper_pnl=paper))
    assert report["criteria"]["live performance within paper tolerance"] is ok


def test_live_and_paper_pnl_come_together() -> None:
    with pytest.raises(ValueError):
        promotion_report(**passing(live_pnl="1"))
    with pytest.raises(ValueError):
        promotion_report(**passing(paper_pnl="1"))


def test_money_is_exact() -> None:
    # 0.1 + 0.2 - 0.3 is not exactly 0 in floats; here it must be 0, not "profit".
    report = promotion_report(**passing(net_pnl=Decimal("0.1") + Decimal("0.2") - Decimal("0.3")))
    assert failed(report) == ["net profit after fees"]
    days = ["0.1", "0.2", "-0.3"]
    assert promotion_report(**passing(recent_daily_pnl=days))["recommendation"].startswith(
        "NEXT STEP"
    )


def test_recent_losses_block_adding_funds_over_the_configured_window_only() -> None:
    window = RULES.recent_loss_days
    losing = ["-1"] * window
    report = promotion_report(**passing(recent_daily_pnl=losing))
    assert report["result"] == "PASS" and report["recommendation"] == "DO NOT ADD FUNDS"
    # An old loss outside the window does not count.
    old_loss = ["-100"] + ["1"] * window
    assert promotion_report(**passing(recent_daily_pnl=old_loss))["recommendation"].startswith(
        "NEXT STEP"
    )


def test_drawdown_now_blocks_adding_funds() -> None:
    report = promotion_report(**passing(in_drawdown=True))
    assert report["recommendation"] == "DO NOT ADD FUNDS"
    assert "in drawdown" in report["reasons"][-1]


def test_stage_bounds_and_the_last_stage() -> None:
    stages = load_stages().stages
    last = len(stages) - 1 + len(load_stages().later_live_steps)
    assert promotion_report(**passing(current_stage_index=last))["recommendation"] == (
        "No next stage configured"
    )
    for index in (-1, last + 1, True):
        with pytest.raises(ValueError):
            promotion_report(**passing(current_stage_index=index))


@pytest.mark.parametrize(
    "change",
    [
        {"trading_days": -1},
        {"trades": 2.5},
        {"risk_violations": True},
        {"net_pnl": "abc"},
        {"net_pnl": float("nan")},
        {"net_pnl": True},
        {"recent_daily_pnl": ["1", "inf"]},
        {"in_drawdown": "no"},
    ],
)
def test_invalid_inputs_give_no_report(change: dict[str, Any]) -> None:
    with pytest.raises((ValueError, TypeError)):
        promotion_report(**passing(**change))


# --- Report only ------------------------------------------------------------------------------


def test_the_stages_package_never_writes_files_or_changes_state() -> None:
    """Source scan: no file writes, deletes, network or subprocess in the
    stages package (the ledger writes only its own sqlite records)."""
    banned_calls = {"write_text", "write_bytes", "unlink", "rename", "replace", "rmtree", "system"}
    banned_imports = {"subprocess", "socket", "http", "urllib", "shutil", "requests"}
    for path in sorted((ROOT / "trading_bot/stages").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute):
                assert node.attr not in banned_calls, f"{path.name}: {node.attr}"
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [alias.name for alias in node.names] + [getattr(node, "module", "") or ""]
                assert not banned_imports & {name.split(".")[0] for name in names}, path.name
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "open":
                pytest.fail(f"{path.name} opens a file directly")


def test_the_report_leaves_every_config_file_unchanged() -> None:
    config = ROOT / "trading_bot/config"
    before = {path.name: path.read_bytes() for path in config.glob("*.yaml")}
    promotion_report(**passing())
    promotion_report(**passing(in_drawdown=True, live_pnl="1", paper_pnl="1"))
    assert {path.name: path.read_bytes() for path in config.glob("*.yaml")} == before


def test_cli_promotion_report_uses_a_fraction_and_refuses_bad_input(
    capsys: pytest.CaptureFixture[str],
) -> None:
    args = ["promotion_report", "--trading-days", "40", "--trades", "50", "--net-pnl", "1"]
    assert main.main([*args, "--max-drawdown", "0.15"]) == 0
    assert main.main([*args, "--max-drawdown", "15"]) == 2
    assert "fraction" in capsys.readouterr().err


# --- Deposit ledger -------------------------------------------------------------------------


def test_ledger_amounts_are_exact(tmp_path: Path) -> None:
    ledger = StageLedger(tmp_path / "ledger.sqlite")
    for _ in range(10):
        ledger.transaction("deposit", "0.1", "2024-01-02")
    ledger.transaction("withdrawal", "0.3", "2024-01-03")
    assert ledger.external_cash_flow() == Decimal("0.7")


@pytest.mark.parametrize(
    ("kind", "amount", "day"),
    [
        ("transfer", "1", "2024-01-02"),
        ("deposit", "0", "2024-01-02"),
        ("deposit", "-5", "2024-01-02"),
        ("deposit", "nan", "2024-01-02"),
        ("deposit", True, "2024-01-02"),
        ("deposit", "1", "02/01/2024"),
        ("deposit", "1", "yesterday"),
    ],
)
def test_ledger_refuses_bad_transactions(tmp_path: Path, kind: str, amount: Any, day: str) -> None:
    ledger = StageLedger(tmp_path / "ledger.sqlite")
    with pytest.raises((ValueError, TypeError)):
        ledger.transaction(kind, amount, day)
    assert ledger.external_cash_flow() == 0


@pytest.mark.parametrize(
    "change",
    [
        {"max_drawdown": "15"},
        {"end_date": "2023-12-31"},
        {"trades": -1},
        {"fees": "-1"},
        {"result": "PROMOTED"},
        {"stage": " "},
    ],
)
def test_stage_history_is_validated(tmp_path: Path, change: dict[str, Any]) -> None:
    record: dict[str, Any] = {
        "stage": "Stage 1",
        "start_date": "2024-01-01",
        "end_date": "2024-03-01",
        "trades": 60,
        "net_pnl": "12.34",
        "fees": "5.10",
        "max_drawdown": "0.08",
        "strategies": "opening-range-breakout",
        "result": "PASS",
    }
    ledger = StageLedger(tmp_path / "ledger.sqlite")
    ledger.record_stage(**record)
    with pytest.raises((ValueError, TypeError)):
        ledger.record_stage(**{**record, **change})
    [row] = ledger.stage_history()
    assert row["net_pnl"] == Decimal("12.34") and row["max_drawdown"] == Decimal("0.08")


def test_an_old_float_ledger_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "old.sqlite"
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE transactions (id INTEGER PRIMARY KEY, kind TEXT, amount REAL, created_at TEXT)"
    )
    db.commit()
    db.close()
    with pytest.raises(ValueError, match="old float ledger schema"):
        StageLedger(path)


def test_the_ledger_never_holds_its_file_open(tmp_path: Path) -> None:
    path = tmp_path / "ledger.sqlite"
    ledger = StageLedger(path)
    ledger.transaction("deposit", "10", "2024-01-02")
    path.rename(tmp_path / "moved.sqlite")  # fails on Windows if a connection is open

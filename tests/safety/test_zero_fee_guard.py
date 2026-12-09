"""Red line: all P&L is net of fees. While the fee config is an all-zero
placeholder, results ignore fees, so validation must refuse to run (it would
also burn the once-per-version holdout) and backtests need an explicit opt-in
that is shown in the output.

See docs/handoff/009-zero-fee-guard.md (ROADMAP 0.8).
"""

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from trading_bot import main
from trading_bot.fees import FeeModel, TigerFeeModel
from trading_bot.intake import pipeline

ROOT = Path(__file__).parents[2]
SPEC = ROOT / "trading_bot/strategies/specs/opening_range_breakout.yaml"
CSV = ROOT / "tests/fixtures/sample_bars.csv"
REAL_FEES = FeeModel(minimum_per_order_usd=1.0, per_share_usd=0.005)


# --- Detecting the placeholder ------------------------------------------------------


def test_all_zero_fee_model_is_unconfigured() -> None:
    assert FeeModel().is_unconfigured is True
    assert FeeModel(profit_to_fee_multiple=5).is_unconfigured is True


@pytest.mark.parametrize(
    "values",
    [
        {"minimum_per_order_usd": 0.99},
        {"per_share_usd": 0.005},
        {"regulatory_per_share_usd": 0.0001},
    ],
)
def test_any_nonzero_cost_counts_as_configured(values: dict[str, float]) -> None:
    assert FeeModel(**values).is_unconfigured is False


def test_checked_in_fee_config_is_the_tiger_schedule() -> None:
    # ROADMAP 5 replaced the zero placeholder with the real Tiger schedule (this
    # test used to assert the placeholder, as a reminder to revisit the guard).
    model = main._fee_model()
    assert isinstance(model, TigerFeeModel)
    assert model.is_unconfigured is False


@pytest.fixture
def zero_fee_config(monkeypatch: pytest.MonkeyPatch) -> None:
    """The guard is about an all-zero fee config; supply one explicitly now that
    the checked-in config holds real fees (ROADMAP 5)."""
    monkeypatch.setattr(main, "_fee_model", FeeModel)


# --- validate_strategy refuses zero fees and does not burn the holdout -----------------


@pytest.fixture
def intake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    specs = tmp_path / "specs"
    specs.mkdir()
    (specs / "opening-range-breakout.yaml").write_text(SPEC.read_text(encoding="utf-8"))
    registry = tmp_path / "registry.yaml"
    registry.write_text(yaml.safe_dump({"strategies": {}}))
    monkeypatch.setattr(pipeline, "SPECS_DIR", specs)
    monkeypatch.setattr(pipeline, "REGISTRY", registry)
    return registry


def test_validation_refuses_zero_fees_without_recording_holdout(intake: Path) -> None:
    before = intake.read_text()
    with pytest.raises(ValueError, match="fees are not configured"):
        pipeline.validate_strategy("opening-range-breakout", [], fees=FeeModel())
    assert intake.read_text() == before


def test_validation_default_fee_model_is_refused(intake: Path) -> None:
    with pytest.raises(ValueError, match="fees are not configured"):
        pipeline.validate_strategy("opening-range-breakout", [])


def test_validation_with_real_fees_passes_the_guard(intake: Path) -> None:
    # Gets past the fee guard and stops at the next check (not enough dates).
    with pytest.raises(ValueError, match="five distinct trading dates"):
        pipeline.validate_strategy("opening-range-breakout", [], fees=REAL_FEES)


# --- CLI ---------------------------------------------------------------------------------


def backtest_args(*extra: str) -> list[str]:
    return ["backtest", "--spec", str(SPEC), "--csv", str(CSV), "--symbol", "AAPL", *extra]


@pytest.mark.usefixtures("zero_fee_config")
def test_cli_backtest_refuses_zero_fees(capsys: pytest.CaptureFixture[str]) -> None:
    assert main.main(backtest_args()) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "fees are not configured" in captured.err
    assert "--allow-zero-fees" in captured.err


@pytest.mark.usefixtures("zero_fee_config")
def test_cli_backtest_zero_fees_needs_explicit_opt_in_and_says_so(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main.main(backtest_args("--allow-zero-fees")) == 0
    report: dict[str, Any] = json.loads(capsys.readouterr().out)
    assert report["fees_configured"] is False
    assert "zero" in report["warning"].lower()


def test_cli_backtest_with_real_fees_reports_configured(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(main, "_fee_model", lambda: REAL_FEES)
    assert main.main(backtest_args()) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["fees_configured"] is True
    assert "warning" not in report


@pytest.mark.usefixtures("zero_fee_config")
def test_cli_validate_refuses_zero_fees_and_has_no_override(
    intake: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = intake.read_text()
    args = ["validate-strategy", "opening-range-breakout", "--csv", str(CSV)]
    assert main.main(args) == 2
    assert "fees are not configured" in capsys.readouterr().err
    assert intake.read_text() == before
    with pytest.raises(SystemExit):
        main.build_parser().parse_args([*args, "--allow-zero-fees"])

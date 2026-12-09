"""Red lines: all P&L is net of fees, and the bot never changes stages itself.
Per-stage fee rule (human decision, 2026-12-08): paper stages need profit of
at least 1x the round-trip fees so the bot trades at Stage 1; live stages keep
the 2x rule, and a live stage below 2x is rejected outright.

See docs/handoff/011-stage-fee-rules.md.
"""

import copy
import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from trading_bot import main
from trading_bot.fees import FeeModel, TigerFeeModel
from trading_bot.stages.config import (
    LIVE_MIN_PROFIT_TO_FEE_MULTIPLE,
    StagesConfig,
    find_stage,
    load_stages,
)

ROOT = Path(__file__).parents[2]
STAGES_FILE = ROOT / "trading_bot/config/stages.yaml"
RAW: dict[str, Any] = yaml.safe_load(STAGES_FILE.read_text(encoding="utf-8"))
TIGER = TigerFeeModel.from_yaml(ROOT / "trading_bot/config/fees.yaml")
SPEC = ROOT / "trading_bot/strategies/specs/opening_range_breakout.yaml"
CSV = ROOT / "tests/fixtures/sample_bars.csv"


# --- The checked-in stages -------------------------------------------------------------


def test_checked_in_stages_match_the_human_decision() -> None:
    stages = {stage.name: stage for stage in load_stages().stages}
    assert stages["Stage 1"].mode == "paper"
    assert stages["Stage 1"].starting_equity == 1000
    assert stages["Stage 1"].profit_to_fee_multiple == 1.0
    assert stages["Stage 2"].mode == "paper"
    assert stages["Stage 2"].starting_equity == 2000
    assert stages["Stage 2"].profit_to_fee_multiple == 1.0
    for name in ("Stage 3", "Stage 4", "Stage 5"):
        assert stages[name].mode == "live"
        assert stages[name].profit_to_fee_multiple == 2.0


def test_every_live_stage_keeps_at_least_the_2x_rule() -> None:
    assert LIVE_MIN_PROFIT_TO_FEE_MULTIPLE == 2.0
    for stage in load_stages().stages:
        if stage.mode == "live":
            assert stage.profit_to_fee_multiple >= LIVE_MIN_PROFIT_TO_FEE_MULTIPLE


# --- Schema: a live stage can never be loosened by accident -----------------------------


def with_stage(index: int, **changes: Any) -> dict[str, Any]:
    raw = copy.deepcopy(RAW)
    raw["stages"][index].update(changes)
    return raw


@pytest.mark.parametrize("multiple", [1.99, 1.0, 0.0])
def test_live_stage_below_2x_is_rejected(multiple: float) -> None:
    with pytest.raises(ValueError, match="live"):
        StagesConfig.model_validate(with_stage(2, profit_to_fee_multiple=multiple))


@pytest.mark.parametrize(
    "raw",
    [
        with_stage(0, profit_to_fee_multiple=-1),
        with_stage(0, starting_equity=0),
        with_stage(0, mode="demo"),
        with_stage(0, surprise=True),
        {**copy.deepcopy(RAW), "unexpected": 1},
        with_stage(1, name="Stage 1"),  # duplicate name
    ],
)
def test_invalid_stage_config_is_rejected(raw: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        StagesConfig.model_validate(raw)


def test_missing_multiple_is_rejected() -> None:
    raw = copy.deepcopy(RAW)
    del raw["stages"][0]["profit_to_fee_multiple"]
    with pytest.raises(ValueError):
        StagesConfig.model_validate(raw)


def test_unknown_stage_name_is_an_error() -> None:
    with pytest.raises(ValueError, match="Unknown stage"):
        find_stage(load_stages(), "Stage 9")


# --- The fee rule follows the stage ------------------------------------------------------


def test_one_x_rule_needs_profit_to_cover_the_round_trip() -> None:
    paper = TIGER.with_profit_multiple(1.0)
    # 1 @ $50: round trip 2.17 + 2.18 = 4.35
    assert paper.profitable_after_fees(4.36, 1, entry_price=50) is True
    assert paper.profitable_after_fees(4.34, 1, entry_price=50) is False
    # the base model (2x) is unchanged
    assert TIGER.profit_to_fee_multiple == 2.0
    assert TIGER.profitable_after_fees(4.36, 1, entry_price=50) is False


def test_simple_fee_model_supports_stage_multiple() -> None:
    model = FeeModel(minimum_per_order_usd=1).with_profit_multiple(1.0)
    assert model.profit_to_fee_multiple == 1.0
    assert model.minimum_per_order_usd == 1


@pytest.mark.parametrize("bad", [-0.5, float("nan"), float("inf")])
def test_invalid_multiple_is_rejected(bad: float) -> None:
    with pytest.raises(ValueError):
        TIGER.with_profit_multiple(bad)
    with pytest.raises(ValueError):
        FeeModel().with_profit_multiple(bad)


# --- CLI: backtest and validation run under an explicit stage ------------------------------


def backtest(*extra: str) -> list[str]:
    return ["backtest", "--spec", str(SPEC), "--csv", str(CSV), "--symbol", "AAPL", *extra]


def test_cli_backtest_defaults_to_stage_1(capsys: pytest.CaptureFixture[str]) -> None:
    assert main.main(backtest()) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["stage"] == "Stage 1"
    assert report["stage_mode"] == "paper"
    assert report["profit_to_fee_multiple"] == 1.0
    assert report["initial_equity"] == 1000


def test_cli_backtest_live_stage_uses_2x(capsys: pytest.CaptureFixture[str]) -> None:
    assert main.main(backtest("--stage", "Stage 3")) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["stage"] == "Stage 3"
    assert report["stage_mode"] == "live"
    assert report["profit_to_fee_multiple"] == 2.0
    assert report["initial_equity"] == 100


def test_cli_starting_equity_override_keeps_stage_fee_rule(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main.main(backtest("--starting-equity", "250")) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["initial_equity"] == 250
    assert report["profit_to_fee_multiple"] == 1.0


def test_cli_unknown_stage_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    assert main.main(backtest("--stage", "Stage 9")) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Unknown stage" in captured.err


def test_cli_validate_accepts_stage_option() -> None:
    args = main.build_parser().parse_args(
        ["validate-strategy", "x", "--csv", str(CSV), "--stage", "Stage 3"]
    )
    assert args.stage == "Stage 3"

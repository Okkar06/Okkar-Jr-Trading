"""ROADMAP 11: rolling walk-forward, the walk-forward pass rule, and the
holdout locked per spec content hash."""

from __future__ import annotations

import copy
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
import yaml
from pydantic import ValidationError

from trading_bot.config.loaders import BacktestConfig, WalkForwardConfig, load_backtest
from trading_bot.fees import FeeModel
from trading_bot.intake import pipeline
from trading_bot.intake.pipeline import walk_forward_windows
from trading_bot.market import is_trading_day

ET = ZoneInfo("America/New_York")
FEES = FeeModel(minimum_per_order_usd=0.01)
SPEC: dict[str, Any] = {
    "name": "wf-test",
    "version": "1",
    "description": "test",
    "source": {"tool": "manual"},
    "timeframe": "1min",
    "universe": "default",
    "allowed_regimes": ["CALM_TREND", "SIDEWAYS"],
    "indicators": [{"id": "ma", "type": "SMA", "params": {"period": 2}}],
    "entry": [{"left": "close", "operator": ">", "right": "ma"}],
    "exit": {
        "stop_loss": {"type": "percent", "value": 0.01},
        "take_profit": {"type": "percent", "value": 0.005},
    },
    "side": "long",
}


def trading_days(count: int, start: date = date(2024, 1, 2)) -> list[date]:
    days, day = [], start
    while len(days) < count:
        if is_trading_day(day):
            days.append(day)
        day += timedelta(days=1)
    return days


def day_bars(day: date, *, winning: bool) -> list[dict[str, Any]]:
    """A quiet signal at 09:40, then the price gaps through the target
    (winning) or the stop (losing). 40 one-minute bars."""
    path = [10.0] * 10 + [10.02, 10.03]  # signal at 09:40, entry at 09:41's open
    path += [10.2] * 28 if winning else [9.8] * 28  # gap through target or stop
    bars = []
    for minute, close in enumerate(path):
        stamp = datetime(day.year, day.month, day.day, 9, 30, tzinfo=ET) + timedelta(minutes=minute)
        bars.append(
            {
                "timestamp": stamp,
                "open": close,
                "high": close + 0.001,
                "low": close - 0.001,
                "close": close,
                "volume": 1000,
            }
        )
    return bars


def dataset(days: list[date], losing_days: set[date] = frozenset()) -> list[dict[str, Any]]:
    bars = []
    for day in days:
        bars += day_bars(day, winning=day not in losing_days)
    return bars


@pytest.fixture
def intake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    specs = tmp_path / "specs"
    specs.mkdir()
    (specs / "wf-test.yaml").write_text(yaml.safe_dump(SPEC), encoding="utf-8")
    registry = tmp_path / "registry.yaml"
    registry.write_text(yaml.safe_dump({"strategies": {}}), encoding="utf-8")
    monkeypatch.setattr(pipeline, "REGISTRY", registry)
    monkeypatch.setattr(pipeline, "SPECS_DIR", specs)
    return registry


def small_config(**walk: Any) -> BacktestConfig:
    settings = {"train_days": 4, "test_days": 2, "step_days": 2, "min_profitable_test_windows": 0.5}
    settings.update(walk)
    return BacktestConfig(
        holdout_fraction=0.2,
        walk_forward=WalkForwardConfig(**settings),
        min_trades=1,
        max_fee_skipped_pct=50,
    )


# --- Windows -------------------------------------------------------------------------------


def test_the_approved_windows_are_configured() -> None:
    config = load_backtest()
    assert (config.walk_forward.train_days, config.walk_forward.test_days) == (20, 5)
    assert config.walk_forward.step_days == 5
    assert config.walk_forward.min_profitable_test_windows == 0.5
    assert (config.min_trades, config.max_fee_skipped_pct, config.holdout_fraction) == (50, 50, 0.2)


def test_windows_roll_forward_and_test_always_follows_train() -> None:
    dates = trading_days(37)
    windows = walk_forward_windows(dates, load_backtest().walk_forward)
    assert len(windows) == 3  # starts at 0, 5, 10; 15 + 25 > 37
    for index, (train, test) in enumerate(windows):
        assert len(train) == 20 and len(test) == 5
        assert train[0] == dates[5 * index]
        assert max(train) < min(test)
        assert dates.index(test[0]) == dates.index(train[-1]) + 1


def test_too_few_dates_give_no_window() -> None:
    assert walk_forward_windows(trading_days(24), load_backtest().walk_forward) == []


@pytest.mark.parametrize(
    "change",
    [
        {"holdout_fraction": 1},
        {"holdout_fraction": 0},
        {"min_trades": 0},
        {"max_fee_skipped_pct": 101},
        {"unknown": 1},
        {
            "walk_forward": {
                "train_days": 0,
                "test_days": 5,
                "step_days": 5,
                "min_profitable_test_windows": 0.5,
            }
        },
        {
            "walk_forward": {
                "train_days": 20,
                "test_days": 5,
                "step_days": 5,
                "min_profitable_test_windows": 1.5,
            }
        },
        {
            "walk_forward": {
                "train_days": "20",
                "test_days": 5,
                "step_days": 5,
                "min_profitable_test_windows": 0.5,
            }
        },
    ],
)
def test_backtest_config_is_strict(change: dict[str, Any]) -> None:
    raw = load_backtest().model_dump()
    raw.update(change)
    with pytest.raises(ValidationError):
        BacktestConfig.model_validate(raw)


# --- Validation ----------------------------------------------------------------------------


def test_validation_reports_out_of_sample_windows_and_passes_when_they_profit(intake: Path) -> None:
    result = pipeline.validate_strategy(
        "wf-test", dataset(trading_days(12)), fees=FEES, starting_equity=1000, config=small_config()
    )
    assert result["status"] == "BACKTEST_PASS", result["reasons"]
    windows = result["walk_forward"]
    assert len(windows) == 2  # 9 dates before the holdout: windows at 0 and 2
    assert all(window["test_net_return_pct"] > 0 for window in windows)
    assert all(window["train_end"] < window["test_start"] for window in windows)


def test_validation_rejects_when_most_test_windows_lose(intake: Path) -> None:
    days = trading_days(12)
    losing = set(days[4:9])  # every test date of both windows loses
    result = pipeline.validate_strategy(
        "wf-test", dataset(days, losing), fees=FEES, starting_equity=1000, config=small_config()
    )
    assert result["status"] == "REJECTED"
    assert "only 0 of 2 walk-forward test windows are profitable after fees" in result["reasons"]


def test_validation_rejects_without_any_walk_forward_window(intake: Path) -> None:
    result = pipeline.validate_strategy(
        "wf-test", dataset(trading_days(6)), fees=FEES, starting_equity=1000, config=small_config()
    )
    assert result["status"] == "REJECTED"
    assert any("not enough dates for a walk-forward window" in r for r in result["reasons"])


def holdout_uses(registry: Path) -> list[dict[str, Any]]:
    data = yaml.safe_load(registry.read_text(encoding="utf-8"))
    uses: list[dict[str, Any]] = data["strategies"]["wf-test"]["holdout_uses"]
    return uses


def test_holdout_use_records_content_hash_dates_and_data(intake: Path) -> None:
    days = trading_days(12)
    pipeline.validate_strategy(
        "wf-test", dataset(days), fees=FEES, starting_equity=1000, config=small_config()
    )
    [use] = holdout_uses(intake)
    assert use["version"] == "1"
    assert len(use["content_sha256"]) == 64 and len(use["data_sha256"]) == 64
    assert len(use["rules_sha256"]) == 64
    assert (use["period_start"], use["period_end"]) == (str(days[9]), str(days[11]))


def write_spec(intake: Path, spec: dict[str, Any]) -> None:
    (intake.parent / "specs" / "wf-test.yaml").write_text(yaml.safe_dump(spec), encoding="utf-8")


def test_holdout_is_locked_per_content_even_after_a_version_bump(intake: Path) -> None:
    bars = dataset(trading_days(12))
    run = {"fees": FEES, "starting_equity": 1000, "config": small_config()}
    pipeline.validate_strategy("wf-test", bars, **run)
    with pytest.raises(ValueError, match="already been used"):
        pipeline.validate_strategy("wf-test", bars, **run)
    bumped = {**SPEC, "version": "2"}  # same rules, new version number
    write_spec(intake, bumped)
    with pytest.raises(ValueError, match="already been used"):
        pipeline.validate_strategy("wf-test", bars, **run)
    changed = copy.deepcopy(bumped)
    changed["exit"]["take_profit"]["value"] = 0.006  # new rules and new version
    write_spec(intake, changed)
    pipeline.validate_strategy("wf-test", bars, **run)
    assert [use["version"] for use in holdout_uses(intake)] == ["1", "2"]


def test_changed_content_with_the_same_version_is_still_locked(intake: Path) -> None:
    bars = dataset(trading_days(12))
    run = {"fees": FEES, "starting_equity": 1000, "config": small_config()}
    pipeline.validate_strategy("wf-test", bars, **run)
    changed = copy.deepcopy(SPEC)
    changed["exit"]["take_profit"]["value"] = 0.006
    write_spec(intake, changed)
    with pytest.raises(ValueError, match="already been used"):
        pipeline.validate_strategy("wf-test", bars, **run)


def test_trading_dates_are_new_york_dates(intake: Path) -> None:
    # 5 New York dates whose after-hours bars cross UTC midnight: still 5
    # dates, so this gets past the date check (and is rejected for no window).
    days = trading_days(5)
    bars = dataset(days)
    for day in days:
        stamp = datetime(day.year, day.month, day.day, 19, 30, tzinfo=ET)
        bars.append({**bars[-1], "timestamp": stamp})
    bars.sort(key=lambda item: item["timestamp"])
    assert len({item["timestamp"].astimezone(ZoneInfo("UTC")).date() for item in bars}) > 5
    result = pipeline.validate_strategy(
        "wf-test", bars, fees=FEES, starting_equity=1000, config=small_config()
    )
    assert result["locked_holdout"] is not None
    [use] = holdout_uses(intake)
    assert use["period_start"] == use["period_end"] == str(days[4])


def test_parameter_variants_run_on_every_walk_forward_window(intake: Path) -> None:
    spec = {**SPEC, "params_ranges": {"ma": {"period": {"min": 2, "max": 3, "step": 1}}}}
    write_spec(intake, spec)
    result = pipeline.validate_strategy(
        "wf-test", dataset(trading_days(12)), fees=FEES, starting_equity=1000, config=small_config()
    )
    robustness = result["parameter_robustness"]
    assert [entry["value"] for entry in robustness] == [2, 3]
    assert all(len(entry["test_window_net_return_pct"]) == 2 for entry in robustness)


def test_invalid_parameter_range_is_refused(intake: Path) -> None:
    spec = {**SPEC, "params_ranges": {"ma": {"period": {"min": 3, "max": 2, "step": 1}}}}
    write_spec(intake, spec)
    with pytest.raises(ValueError, match="Invalid parameter range"):
        pipeline.validate_strategy(
            "wf-test",
            dataset(trading_days(12)),
            fees=FEES,
            starting_equity=1000,
            config=small_config(),
        )

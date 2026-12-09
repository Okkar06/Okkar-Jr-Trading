"""ROADMAP 2: strict config loading, secrets as SecretStr, one source of defaults."""

import inspect
import logging
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import SecretStr, ValidationError

from tests.unit.test_ai_client import install_openai_stub
from trading_bot.ai.client import LLMClient
from trading_bot.backtest.engine import run_backtest
from trading_bot.config.loaders import (
    RISK_LIMITS_FILE,
    RiskLimitsConfig,
    load_risk_limits,
    load_universe,
)
from trading_bot.config.settings import Settings
from trading_bot.execution.engine import TradeExecutor
from trading_bot.risk.engine import RiskEngine, RiskLimits
from trading_bot.universe import load_fractional_live_symbols


def write(tmp_path: Path, data: Any, name: str = "config.yaml") -> Path:
    path = tmp_path / name
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def risk_data(**overrides: Any) -> dict[str, Any]:
    data = yaml.safe_load(RISK_LIMITS_FILE.read_text(encoding="utf-8"))
    data.update(overrides)
    return data


# --- risk_limits.yaml -------------------------------------------------------------------


def test_risk_limits_yaml_is_the_source_of_the_code_defaults() -> None:
    config = load_risk_limits()
    limits = RiskLimits()
    for field in RiskLimits.__dataclass_fields__:
        assert getattr(limits, field) == getattr(config, field)
    assert RiskEngine().limits == limits


def test_other_defaults_come_from_config_not_literals() -> None:
    config, settings = load_risk_limits(), Settings()
    stale = inspect.signature(RiskEngine.assess_entry).parameters["data_stale_seconds"]
    assert stale.default == config.data_stale_seconds
    jumpy = inspect.signature(RiskEngine.apply_regime_sizing).parameters["jumpy_factor"]
    assert jumpy.default == config.jumpy_size_factor
    executor = inspect.signature(TradeExecutor.__init__).parameters
    assert executor["jumpy_size_factor"].default == config.jumpy_size_factor
    assert executor["max_trades_per_day"].default == settings.max_trades_per_day
    assert executor["precision"].default == settings.fractional_precision
    assert executor["fractional_min_order_value"].default == settings.fractional_min_order_value
    backtest = inspect.signature(run_backtest).parameters
    assert backtest["risk_fraction"].default == config.risk_per_trade_pct
    assert backtest["max_position_fraction"].default == config.max_stock_exposure_pct
    assert backtest["fractional_precision"].default == settings.fractional_precision
    assert "jumpy_size_factor" not in Settings.model_fields  # no second copy


@pytest.mark.parametrize(
    "overrides",
    [
        {"unknown_limit": 1},
        {"risk_per_trade_pct": "0.01"},
        {"risk_per_trade_pct": True},
        {"risk_per_trade_pct": 0},
        {"daily_loss_limit_pct": 1.5},
        {"max_drawdown_pct": float("nan")},
        {"max_open_positions": 2.5},
        {"max_open_positions": 0},
        {"short_margin_minimum": -1},
        {"data_stale_seconds": 0},
        {"jumpy_size_factor": 2},
    ],
)
def test_invalid_risk_limits_file_is_rejected(tmp_path: Path, overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        load_risk_limits(write(tmp_path, risk_data(**overrides)))


def test_missing_risk_limit_is_rejected(tmp_path: Path) -> None:
    data = risk_data()
    del data["max_total_exposure_pct"]
    with pytest.raises(ValidationError, match="max_total_exposure_pct"):
        load_risk_limits(write(tmp_path, data))


def test_risk_limits_config_is_frozen() -> None:
    with pytest.raises(ValidationError):
        load_risk_limits().risk_per_trade_pct = 0.5  # type: ignore[misc]
    assert isinstance(load_risk_limits(), RiskLimitsConfig)


# --- universe.yaml ----------------------------------------------------------------------


def test_universe_yaml_loads() -> None:
    universe = load_universe()
    assert "AAPL" in universe.symbols and "BRK.B" in universe.symbols
    assert universe.fractional_live_symbols == []
    assert load_fractional_live_symbols() == frozenset()


@pytest.mark.parametrize(
    "data",
    [
        {"symbols": ["AAPL"], "fractional_live_symbols": [], "extra": 1},
        {"symbols": [], "fractional_live_symbols": []},
        {"symbols": ["AAPL", "AAPL"], "fractional_live_symbols": []},
        {"symbols": ["aapl"], "fractional_live_symbols": []},
        {"symbols": ["../etc"], "fractional_live_symbols": []},
        {"symbols": ["AAPL"], "fractional_live_symbols": ["TSLA"]},
        {"symbols": ["AAPL"]},
        {"symbols": "AAPL", "fractional_live_symbols": []},
    ],
)
def test_invalid_universe_file_is_rejected(tmp_path: Path, data: dict[str, Any]) -> None:
    path = write(tmp_path, data)
    with pytest.raises(ValidationError):
        load_universe(path)
    with pytest.raises(ValidationError):
        load_fractional_live_symbols(path)


# --- Secrets ----------------------------------------------------------------------------


def test_secrets_are_secretstr_and_never_shown(tmp_path: Path, monkeypatch: Any) -> None:
    for name in ("OPENAI_API_KEY", "TIGER_PAPER_ACCOUNT", "TIGER_LIVE_ACCOUNT"):
        monkeypatch.delenv(name, raising=False)
    env = tmp_path / "test.env"
    env.write_text(
        "OPENAI_API_KEY=sk-test-not-real\nTIGER_PAPER_ACCOUNT=paper-123\nTIGER_LIVE_ACCOUNT=\n",
        encoding="utf-8",
    )
    settings = Settings.from_env(env)
    assert isinstance(settings.openai_api_key, SecretStr)
    assert settings.openai_api_key.get_secret_value() == "sk-test-not-real"
    assert settings.tiger_paper_account is not None
    assert settings.tiger_live_account is None  # empty means missing
    for text in (repr(settings), str(settings), settings.model_dump_json()):
        assert "sk-test-not-real" not in text
        assert "paper-123" not in text


def test_paper_and_live_accounts_are_separate_in_env_example() -> None:
    example = (Path(__file__).parents[2] / ".env.example").read_text(encoding="utf-8")
    entries = dict(
        line.split("=", 1) for line in example.splitlines() if "=" in line and line[0] != "#"
    )
    assert {"TIGER_PAPER_ACCOUNT", "TIGER_LIVE_ACCOUNT"} <= set(entries)
    assert "TIGER_ACCOUNT" not in entries
    for key, value in entries.items():
        if key.endswith(("_KEY", "_ID", "_ACCOUNT", "_PATH")):
            assert value == "", f"{key} must be empty in .env.example"


def test_llm_client_uses_a_secret_key_without_logging_it(
    monkeypatch: Any, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    captured: dict[str, Any] = {}
    install_openai_stub(
        monkeypatch, '{"decision":"OK","reason":"fine","confidence":0.9}', captured=captured
    )
    caplog.set_level(logging.DEBUG)
    result = LLMClient(api_key=SecretStr("sk-passed-in")).news_check("AAPL", ["h"])
    assert result.decision == "OK"
    assert captured["client"]["api_key"] == "sk-passed-in"
    assert "sk-passed-in" not in caplog.text


def test_llm_client_with_empty_key_fails_closed(monkeypatch: Any) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "   ")
    install_openai_stub(monkeypatch, '{"decision":"OK","reason":"x","confidence":1}')
    assert LLMClient().news_check("AAPL", ["h"]).decision == "SKIP"
    assert LLMClient(api_key=SecretStr("")).news_check("AAPL", ["h"]).decision == "SKIP"

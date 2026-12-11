"""Strict loaders for the YAML config files (ROADMAP item 2).

Every YAML config has one pydantic schema here or next to its owner:
  - risk_limits.yaml -> RiskLimitsConfig (this module)
  - universe.yaml    -> UniverseConfig (this module)
  - regime.yaml      -> RegimeConfig (this module)
  - backtest.yaml    -> BacktestConfig (this module)
  - llm.yaml         -> LLMConfig (this module)
  - fees.yaml        -> trading_bot.fees.TigerFeeConfig
  - stages.yaml      -> trading_bot.stages.config.StagesConfig
Unknown keys, missing keys and wrong types are errors (fail closed): a bad
config file stops the bot instead of silently falling back to a default.
The YAML files are the single source of these values; code takes its defaults
from them instead of repeating the literals.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from trading_bot.config.settings import ROOT, load_yaml

CONFIG_DIR = ROOT / "trading_bot/config"
RISK_LIMITS_FILE = CONFIG_DIR / "risk_limits.yaml"
UNIVERSE_FILE = CONFIG_DIR / "universe.yaml"
REGIME_FILE = CONFIG_DIR / "regime.yaml"
BACKTEST_FILE = CONFIG_DIR / "backtest.yaml"
LLM_FILE = CONFIG_DIR / "llm.yaml"

# The only hosts the advisory LLM may be called on (security skill: network).
ALLOWED_LLM_HOSTS = frozenset({"api.openai.com", "api.x.ai"})

Fraction = Annotated[float, Field(gt=0, le=1, allow_inf_nan=False)]
_SYMBOL = re.compile(r"^[A-Z][A-Z0-9]{0,9}(\.[A-Z])?$")


class _Strict(BaseModel):
    # strict: no "0.01" strings or booleans where numbers belong.
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class RiskLimitsConfig(_Strict):
    risk_per_trade_pct: Fraction
    daily_loss_limit_pct: Fraction
    max_drawdown_pct: Fraction
    max_open_positions: int = Field(ge=1)
    max_stock_exposure_pct: Fraction
    max_total_exposure_pct: Fraction
    short_margin_minimum: float = Field(ge=0, allow_inf_nan=False)
    data_stale_seconds: float = Field(gt=0, allow_inf_nan=False)
    jumpy_size_factor: Fraction


class UniverseConfig(_Strict):
    symbols: list[str] = Field(min_length=1)
    # Fractional-eligible on Tiger, confirmed by the human (live uses only these).
    fractional_live_symbols: list[str]

    @field_validator("symbols", "fractional_live_symbols")
    @classmethod
    def _valid_symbols(cls, values: list[str]) -> list[str]:
        bad = [value for value in values if not _SYMBOL.match(value)]
        if bad:
            raise ValueError(f"invalid symbols (use upper case tickers): {bad}")
        if len(set(values)) != len(values):
            raise ValueError("duplicate symbols")
        return values

    @model_validator(mode="after")
    def _fractional_subset(self) -> UniverseConfig:
        unknown = sorted(set(self.fractional_live_symbols) - set(self.symbols))
        if unknown:
            raise ValueError(f"fractional_live_symbols not in symbols: {unknown}")
        return self


class RegimeConfig(_Strict):
    min_bars: int = Field(ge=2)
    crash_change: float = Field(gt=-1, lt=0, allow_inf_nan=False)
    jump_return: Fraction
    sideways_band: float = Field(ge=0, lt=1, allow_inf_nan=False)

    @model_validator(mode="after")
    def _ordered(self) -> RegimeConfig:
        if self.sideways_band >= -self.crash_change:
            raise ValueError("sideways_band must be smaller than the crash move")
        return self


class WalkForwardConfig(_Strict):
    train_days: int = Field(ge=1)
    test_days: int = Field(ge=1)
    step_days: int = Field(ge=1)
    min_profitable_test_windows: float = Field(ge=0, le=1, allow_inf_nan=False)


class BacktestConfig(_Strict):
    holdout_fraction: float = Field(gt=0, lt=1, allow_inf_nan=False)
    walk_forward: WalkForwardConfig
    min_trades: int = Field(ge=1)
    max_fee_skipped_pct: float = Field(ge=0, le=100, allow_inf_nan=False)


class LLMProviderConfig(_Strict):
    base_url: str
    model: str = Field(min_length=1, max_length=100)

    @field_validator("base_url")
    @classmethod
    def _allowlisted_https(cls, value: str) -> str:
        parsed = urlsplit(value)
        if parsed.scheme != "https" or parsed.hostname not in ALLOWED_LLM_HOSTS:
            raise ValueError(f"LLM base_url must be https on {sorted(ALLOWED_LLM_HOSTS)}")
        if parsed.username or parsed.password or parsed.port not in (None, 443):
            raise ValueError("LLM base_url must not carry credentials or a custom port")
        return value


class LLMConfig(_Strict):
    providers: dict[str, LLMProviderConfig]
    timeout_seconds: float = Field(gt=0, le=60, allow_inf_nan=False)
    max_headlines: int = Field(ge=1, le=50)
    max_headline_chars: int = Field(ge=20, le=2000)
    max_reason_chars: int = Field(ge=20, le=2000)


def load_llm(path: str | Path = LLM_FILE) -> LLMConfig:
    return LLMConfig.model_validate(load_yaml(path))


def load_backtest(path: str | Path = BACKTEST_FILE) -> BacktestConfig:
    return BacktestConfig.model_validate(load_yaml(path))


def load_regime(path: str | Path = REGIME_FILE) -> RegimeConfig:
    return RegimeConfig.model_validate(load_yaml(path))


def load_risk_limits(path: str | Path = RISK_LIMITS_FILE) -> RiskLimitsConfig:
    return RiskLimitsConfig.model_validate(load_yaml(path))


def load_universe(path: str | Path = UNIVERSE_FILE) -> UniverseConfig:
    return UniverseConfig.model_validate(load_yaml(path))

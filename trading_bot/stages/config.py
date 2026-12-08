"""Strict loader for trading_bot/config/stages.yaml.

Each stage carries its own fee rule (profit_to_fee_multiple): paper stages may
use 1x so the bot trades at small sizes, but a live stage below
LIVE_MIN_PROFIT_TO_FEE_MULTIPLE is rejected. The bot only reads stages; it
never changes them or moves between them.
"""

from __future__ import annotations

from math import isfinite
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from trading_bot.config.settings import ROOT

STAGES_FILE = ROOT / "trading_bot/config/stages.yaml"

# Real money never trades with a weaker fee hurdle than this (trading-safety).
LIVE_MIN_PROFIT_TO_FEE_MULTIPLE = 2.0


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Stage(_Strict):
    name: str = Field(min_length=1)
    mode: Literal["paper", "live"]
    starting_equity: float = Field(gt=0)
    profit_to_fee_multiple: float = Field(ge=0)

    @model_validator(mode="after")
    def live_keeps_the_fee_rule(self) -> Stage:
        if not isfinite(self.starting_equity) or not isfinite(self.profit_to_fee_multiple):
            raise ValueError(f"{self.name}: values must be finite")
        if self.mode == "live" and self.profit_to_fee_multiple < LIVE_MIN_PROFIT_TO_FEE_MULTIPLE:
            raise ValueError(
                f"{self.name}: a live stage needs profit_to_fee_multiple >= "
                f"{LIVE_MIN_PROFIT_TO_FEE_MULTIPLE}, got {self.profit_to_fee_multiple}"
            )
        return self


class PromotionRules(_Strict):
    min_trading_days: int = Field(ge=0)
    min_trades: int = Field(ge=0)
    max_drawdown_pct: float = Field(ge=0, le=1)
    live_paper_tolerance_pct: float = Field(ge=0, le=1)
    recent_loss_days: int = Field(ge=1)
    shorts_paper_stage_passed: bool


class StagesConfig(_Strict):
    stages: list[Stage] = Field(min_length=1)
    later_live_steps: list[float] = Field(default_factory=list)
    short_margin_minimum: float = Field(ge=0)
    promotion: PromotionRules

    @model_validator(mode="after")
    def unique_names(self) -> StagesConfig:
        names = [stage.name for stage in self.stages]
        if len(names) != len(set(names)):
            raise ValueError("Stage names must be unique")
        return self


def load_stages(path: str | Path = STAGES_FILE) -> StagesConfig:
    """Load and validate stages.yaml. Invalid config raises ValueError (pydantic's
    ValidationError is a ValueError subclass)."""
    with Path(path).open(encoding="utf-8") as file:
        return StagesConfig.model_validate(yaml.safe_load(file))


def find_stage(config: StagesConfig, name: str) -> Stage:
    for stage in config.stages:
        if stage.name == name:
            return stage
    known = ", ".join(stage.name for stage in config.stages)
    raise ValueError(f"Unknown stage {name!r}; configured stages: {known}")

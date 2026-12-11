from __future__ import annotations

import os
from datetime import time
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    live_trading: bool = False
    allow_shorts: bool = False
    fractional_shares: bool = True
    # Tiger fractional step 0.00001 share (confirmed 2026-12-08).
    fractional_precision: int = Field(default=5, ge=0, le=8)
    fractional_min_order_value: float = Field(default=1.0, ge=0)
    fractional_order_types: list[str] = ["market"]
    # Daily flatten time (New York). Early-close days flatten earlier (below).
    flatten_time: time = time(15, 50)
    # On early-close days, flatten this many minutes before the bell instead.
    # market.flatten_due and the executor/backtest take their defaults from here.
    flatten_minutes_before_close: int = Field(default=10, ge=1, le=120)
    no_entry_minutes_after_open: int = Field(default=5, ge=0)
    no_entry_minutes_before_close: int = Field(default=30, ge=0)
    max_trades_per_day: int = Field(default=3, ge=1)
    # jumpy_size_factor lives in risk_limits.yaml (single source, ROADMAP 2).
    llm_provider: str = "openai"
    settled_cash_only: bool = True
    # Persisted kill switch, peak equity and trade count (ROADMAP 7b; gitignored).
    risk_state_path: str = "data/risk_state.json"

    # Secrets (ROADMAP 2): SecretStr never shows the value in repr, str or logs.
    # Empty values in .env count as missing (None). Paper and live use separate
    # Tiger accounts; the live one is only for the guarded live mode (item 20).
    openai_api_key: SecretStr | None = None
    xai_api_key: SecretStr | None = None
    tiger_id: SecretStr | None = None
    tiger_paper_account: SecretStr | None = None
    tiger_live_account: SecretStr | None = None
    tiger_private_key_path: str | None = None
    # Whether Tiger's bar `time` marks the bar's open or close (ROADMAP 19).
    # Unset = Tiger bars stay disabled until the human has verified it.
    tiger_bar_time: Literal["open", "close"] | None = None
    # Telegram alerts (ROADMAP 14): the bot token and the one chat it answers.
    telegram_bot_token: SecretStr | None = None
    telegram_chat_id: SecretStr | None = None

    @field_validator("flatten_time")
    @classmethod
    def _flatten_in_session(cls, value: time) -> time:
        if value.tzinfo is not None or not time(9, 30) < value <= time(16):
            raise ValueError("flatten_time must be a New York time after 09:30 and by 16:00")
        return value

    @field_validator(
        "openai_api_key",
        "xai_api_key",
        "tiger_id",
        "tiger_paper_account",
        "tiger_live_account",
        "tiger_private_key_path",
        "tiger_bar_time",
        "telegram_bot_token",
        "telegram_chat_id",
        mode="before",
    )
    @classmethod
    def _empty_is_missing(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @classmethod
    def from_env(cls, env_file: Path | None = None) -> Settings:
        values: dict[str, Any] = {}
        path = env_file or ROOT / ".env"
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, value = line.split("=", 1)
                    os.environ.setdefault(key.strip(), value.strip().strip("\"'"))
        for field in cls.model_fields:
            env_key = field.upper()
            if env_key in os.environ:
                values[field] = os.environ[env_key]
        return cls.model_validate(values)


def load_yaml(path: str | Path) -> dict[str, Any]:
    with Path(path).open(encoding="utf-8") as file:
        result = yaml.safe_load(file) or {}
    if not isinstance(result, dict):
        # Callers rely on ValueError for every invalid-config case.
        raise ValueError(f"Expected a YAML mapping in {path}")  # noqa: TRY004
    return result

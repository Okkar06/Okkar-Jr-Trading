from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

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
    flatten_time: str = "15:50"
    # On early-close days, flatten this many minutes before the bell instead.
    # Wired into the trading loop with the rest of these settings (ROADMAP 2-3).
    flatten_minutes_before_close: int = Field(default=10, ge=1, le=120)
    no_entry_minutes_after_open: int = Field(default=5, ge=0)
    no_entry_minutes_before_close: int = Field(default=30, ge=0)
    max_trades_per_day: int = Field(default=3, ge=1)
    jumpy_size_factor: float = Field(default=0.5, gt=0, le=1)
    llm_provider: str = "openai"
    settled_cash_only: bool = True
    # Persisted kill switch, peak equity and trade count (ROADMAP 7b; gitignored).
    risk_state_path: str = "data/risk_state.json"

    @classmethod
    def from_env(cls, env_file: Path | None = None) -> Settings:
        values: dict[str, Any] = {}
        path = env_file or ROOT / ".env"
        if path.exists():
            for line in path.read_text().splitlines():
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

"""Strategy registry schema and lifecycle rules (ROADMAP 12).

trading_bot/strategies/registry.yaml lists every imported strategy:

    strategies:
      <name>:                 # a safe slug (STRATEGY_NAME_PATTERN)
        version: "1"
        status: CANDIDATE     # see Status
        reason: "..."
        content_sha256: <64 hex>   # spec_fingerprint of the reviewed spec
        holdout_uses: [...]   # every use of the locked holdout (never removed)

Lifecycle:
  CANDIDATE      imported or changed; validation required (set by the bot)
  BACKTEST_PASS  validation passed (set by the bot); not yet approved
  REJECTED       validation failed (set by the bot)
  PAPER_APPROVED approved for paper trading: a manual edit by the human only
  LIVE_APPROVED  approved for live trading: a manual edit by the human only

Fail closed: a registry that does not match the schema is refused as a
whole (nothing is eligible to trade), and the bot never writes an approved
status unless that exact approval (same version and content hash) was already
in the file, put there by the human.
"""

from __future__ import annotations

import re
from enum import StrEnum
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from trading_bot.atomic_file import atomic_write_text
from trading_bot.strategies.spec_engine import STRATEGY_NAME_PATTERN

SHA256_PATTERN = r"^[0-9a-f]{64}$"


class Status(StrEnum):
    CANDIDATE = "CANDIDATE"
    BACKTEST_PASS = "BACKTEST_PASS"
    REJECTED = "REJECTED"
    PAPER_APPROVED = "PAPER_APPROVED"
    LIVE_APPROVED = "LIVE_APPROVED"


HUMAN_ONLY = frozenset({Status.PAPER_APPROVED, Status.LIVE_APPROVED})


class RegistryError(ValueError):
    """The registry file cannot be trusted."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class HoldoutUse(_Strict):
    version: str
    content_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    rules_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    period_start: str | None = None
    period_end: str | None = None
    data_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)


class RegistryEntry(_Strict):
    version: str
    status: Status = Field(strict=False)  # a YAML string, checked against the enum
    reason: str = ""
    content_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    holdout_uses: list[HoldoutUse] = Field(default_factory=list)


class Registry(_Strict):
    strategies: dict[str, RegistryEntry] = Field(default_factory=dict)

    @field_validator("strategies")
    @classmethod
    def _safe_names(cls, strategies: dict[str, RegistryEntry]) -> dict[str, RegistryEntry]:
        for name in strategies:
            if not re.fullmatch(STRATEGY_NAME_PATTERN, name):
                raise ValueError(f"invalid strategy name {name!r} in the registry")
        return strategies


def parse(raw: Any) -> dict[str, Any]:
    """The validated registry as plain data. Raises RegistryError."""
    if raw is None:
        raw = {"strategies": {}}
    try:
        registry = Registry.model_validate(raw)
    except (ValidationError, ValueError, TypeError) as error:
        raise RegistryError(f"strategy registry is invalid: {error}") from error
    dumped: dict[str, Any] = registry.model_dump(mode="json", exclude_none=True)
    return dumped


def read(path: Path) -> dict[str, Any]:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise RegistryError(
            f"strategy registry {path} is unreadable ({type(error).__name__})"
        ) from error
    return parse(raw)


def check_bot_write(before: dict[str, Any], after: dict[str, Any]) -> None:
    """Refuse any write that would create or change an approval. An approved
    entry may only be written back exactly as the human left it (status,
    version and content hash unchanged)."""
    old = before.get("strategies", {})
    for name, entry in after.get("strategies", {}).items():
        if entry.get("status") not in HUMAN_ONLY:
            continue
        previous = old.get(name)
        unchanged = previous is not None and all(
            previous.get(key) == entry.get(key) for key in ("status", "version", "content_sha256")
        )
        if not unchanged:
            raise PermissionError(
                f"Only the human can approve strategies: refusing to write "
                f"{entry.get('status')} for {name!r}"
            )


def write(path: Path, before: dict[str, Any], after: dict[str, Any]) -> None:
    """Validate, check the lifecycle rules, then write atomically."""
    validated = parse(after)
    check_bot_write(before, validated)
    atomic_write_text(path, yaml.safe_dump(validated, sort_keys=False))

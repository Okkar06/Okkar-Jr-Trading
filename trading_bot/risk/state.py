"""Persisted risk state: kill switch, peak equity and today's trade count.

Red lines: fail closed, and the bot never relaxes risk by itself. The state is
written atomically to a small JSON file (default data/risk_state.json,
gitignored) on every change, and read at startup:
  - no file yet: a fresh state (first run);
  - unreadable, corrupt or invalid file: the kill switch starts ON, with the
    reason recorded, so a damaged state can never silently re-enable trading.
Only the human resets the kill switch: `trading-bot reset-kill-switch --confirm`.

See docs/handoff/014-persisted-risk-state.md (ROADMAP 7b).
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass
from math import isfinite
from pathlib import Path
from typing import Any

DEFAULT_STATE_PATH = Path("data/risk_state.json")


@dataclass
class RiskState:
    kill_switch: bool = False
    kill_switch_reason: str = ""
    peak_equity: float = 0.0
    trades_today: int = 0
    trading_date: str | None = None

    @classmethod
    def from_mapping(cls, raw: Any) -> RiskState:
        if not isinstance(raw, dict) or set(raw) != set(cls.__dataclass_fields__):
            raise ValueError("risk state must have exactly the expected keys")
        state = cls(**raw)
        if not isinstance(state.kill_switch, bool) or not isinstance(state.kill_switch_reason, str):
            raise TypeError("invalid kill switch fields")
        if (
            isinstance(state.peak_equity, bool)
            or not isinstance(state.peak_equity, (int, float))
            or not isfinite(state.peak_equity)
            or state.peak_equity < 0
        ):
            raise ValueError("invalid peak equity")
        if (
            isinstance(state.trades_today, bool)
            or not isinstance(state.trades_today, int)
            or state.trades_today < 0
        ):
            raise ValueError("invalid trade count")
        if state.trading_date is not None and not isinstance(state.trading_date, str):
            raise ValueError("invalid trading date")
        state.peak_equity = float(state.peak_equity)
        return state


class RiskStateStore:
    """Reads and atomically writes RiskState as JSON."""

    def __init__(self, path: str | Path = DEFAULT_STATE_PATH) -> None:
        self.path = Path(path)

    def load(self) -> RiskState:
        if not self.path.exists():
            return RiskState()
        try:
            return RiskState.from_mapping(json.loads(self.path.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError) as error:
            return RiskState(
                kill_switch=True,
                kill_switch_reason=(
                    f"risk state file {self.path} unreadable ({type(error).__name__}); "
                    "failing closed"
                ),
            )

    def save(self, state: RiskState) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(asdict(state), indent=2, sort_keys=True)
        handle, temp_name = tempfile.mkstemp(
            dir=self.path.parent, prefix=f".{self.path.name}.", suffix=".tmp"
        )
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                file.write(payload)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temp_name, self.path)  # atomic on the same filesystem
        except BaseException:
            Path(temp_name).unlink(missing_ok=True)
            raise

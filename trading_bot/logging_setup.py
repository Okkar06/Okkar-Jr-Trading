"""Decision logging.

DecisionLogger sends each decision to the `trading_bot.decisions` logger as
one JSON object. JsonlDecisionLog (ROADMAP 13) also appends it to a JSON-lines
file, one object per line, with the time (from the injected clock) and a
decision_id: the ApprovedOrder's id when there is one, otherwise a new id,
so every line can be referred to.
"""

from __future__ import annotations

import json
import logging
import uuid
from pathlib import Path
from typing import Any

from trading_bot.clock import Clock


class DecisionLogger:
    def __init__(self, logger: logging.Logger | None = None):
        self.logger = logger or logging.getLogger("trading_bot.decisions")

    def log(self, *, symbol: str, decision: str, reason: str, inputs: dict, outcome: str) -> None:
        self.logger.info(
            json.dumps(
                {
                    "symbol": symbol,
                    "decision": decision,
                    "reason": reason,
                    "inputs": inputs,
                    "outcome": outcome,
                },
                default=str,
                sort_keys=True,
            )
        )


class JsonlDecisionLog(DecisionLogger):
    """Appends every decision to `path` as one JSON line."""

    def __init__(self, path: str | Path, clock: Clock, logger: logging.Logger | None = None):
        super().__init__(logger)
        self.path = Path(path)
        self.clock = clock

    def log(self, *, symbol: str, decision: str, reason: str, inputs: dict, outcome: str) -> None:
        super().log(symbol=symbol, decision=decision, reason=reason, inputs=inputs, outcome=outcome)
        record: dict[str, Any] = {
            "time": self.clock.now().isoformat(),
            "decision_id": str(inputs.get("decision_id") or uuid.uuid4().hex),
            "symbol": symbol,
            "decision": decision,
            "reason": reason,
            "inputs": inputs,
            "outcome": outcome,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(record, default=str, sort_keys=True) + "\n")

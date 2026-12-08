import json
import logging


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

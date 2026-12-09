from __future__ import annotations

import json
import logging
import os
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError


class NewsDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["OK", "SKIP"]
    reason: str
    confidence: float = Field(ge=0, le=1)


class LLMClient:
    def __init__(
        self, provider: str = "openai", timeout: float = 10.0, api_key: SecretStr | None = None
    ):
        self.provider = provider.lower()
        self.timeout = timeout
        # Pass Settings.openai_api_key / xai_api_key. Without one, the key is read
        # from the environment at call time. Kept as SecretStr until the SDK call.
        self._api_key = api_key

    def _key(self) -> SecretStr | None:
        if self._api_key is not None:
            return self._api_key
        raw = os.getenv("XAI_API_KEY" if self.provider == "xai" else "OPENAI_API_KEY")
        return SecretStr(raw) if raw and raw.strip() else None

    def news_check(self, symbol: str, headlines: list[str]) -> NewsDecision:
        try:
            from openai import OpenAI

            key = self._key()
            if key is None or not key.get_secret_value():
                raise RuntimeError("LLM API key is missing")
            base_url: str | None = None
            if self.provider == "xai":
                base_url = "https://api.x.ai/v1"
            elif self.provider != "openai":
                raise ValueError(f"Unknown LLM provider: {self.provider}")
            from pathlib import Path

            prompt = (Path(__file__).parent / "prompts/news_check.txt").read_text(encoding="utf-8")
            client = OpenAI(
                api_key=key.get_secret_value(),
                timeout=self.timeout,
                max_retries=0,
                base_url=base_url,
            )
            response = client.chat.completions.create(
                model="grok-2-latest" if self.provider == "xai" else "gpt-4o-mini",
                messages=[
                    {"role": "system", "content": prompt},
                    {
                        "role": "user",
                        "content": json.dumps({"symbol": symbol, "headlines": headlines}),
                    },
                ],
                response_format={"type": "json_object"},
            )
            result = response.choices[0].message.content
            if result is None:
                raise ValueError("LLM returned an empty response")
            decision = NewsDecision.model_validate_json(result)
            if decision.decision == "SKIP":
                logging.getLogger("trading_bot.ai").info(
                    "LLM advised SKIP for %s: %s", symbol, decision.reason
                )
            return decision
        except (
            ImportError,
            RuntimeError,
            ValueError,
            ValidationError,
            TypeError,
            IndexError,
            AttributeError,
        ) as error:
            logging.getLogger("trading_bot.ai").warning(
                "News check failed for %s (%s)", symbol, type(error).__name__
            )
            return NewsDecision(
                decision="SKIP", reason="LLM unavailable or response invalid", confidence=0
            )
        # Fail closed: any unexpected error from the SDK or network means SKIP.
        except Exception as error:  # noqa: BLE001
            logging.getLogger("trading_bot.ai").warning(
                "News check failed for %s (%s)", symbol, type(error).__name__
            )
            return NewsDecision(decision="SKIP", reason="LLM request failed", confidence=0)

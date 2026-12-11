"""Advisory LLM news check (ROADMAP 15).

The LLM sees only a symbol and a few cleaned headlines, and may only answer
{"decision": "OK" | "SKIP", "reason": ..., "confidence": 0..1}. Plain code
decides every trade; the paper loop uses the answer only to block a signal.

Fail closed: a missing key, an unknown provider, a network or SDK error, an
invalid symbol, or any answer that is not exactly that schema gives SKIP.
Model, host (HTTPS, allowlisted), timeout and input limits come from
trading_bot/config/llm.yaml. Headlines are untrusted: non-text items are
dropped, control characters removed, and each is cut to a maximum length.
"""

from __future__ import annotations

import json
import logging
import os
import re
import unicodedata
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from trading_bot.config.loaders import LLMConfig, load_llm

_log = logging.getLogger("trading_bot.ai")
_PROMPT = Path(__file__).parent / "prompts/news_check.txt"
_SYMBOL = re.compile(r"^[A-Z][A-Z0-9]{0,9}(\.[A-Z])?$")
_KEY_ENV = {"openai": "OPENAI_API_KEY", "xai": "XAI_API_KEY"}


class NewsDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    decision: Literal["OK", "SKIP"]
    reason: str
    confidence: float = Field(ge=0, le=1)


def skip(reason: str) -> NewsDecision:
    return NewsDecision(decision="SKIP", reason=reason, confidence=0.0)


def clean_headlines(headlines: Iterable[Any], *, limit: int, max_chars: int) -> list[str]:
    """At most `limit` text headlines, control characters removed, whitespace
    collapsed, each cut to `max_chars`. Anything that is not text is dropped."""
    cleaned: list[str] = []
    for item in headlines:
        if len(cleaned) >= limit:
            break
        if not isinstance(item, str):
            continue
        text = "".join(
            " " if unicodedata.category(char) in ("Cc", "Cf", "Zl", "Zp") else char for char in item
        )
        text = " ".join(text.split())[:max_chars]
        if text:
            cleaned.append(text)
    return cleaned


class LLMClient:
    def __init__(
        self,
        provider: str = "openai",
        timeout: float | None = None,
        api_key: SecretStr | None = None,
        config: LLMConfig | None = None,
    ):
        self.config = config or load_llm()
        self.provider = provider.lower()
        self.timeout = self.config.timeout_seconds if timeout is None else timeout
        if not 0 < self.timeout <= 60:
            raise ValueError("LLM timeout must be between 0 and 60 seconds")
        # Pass Settings.openai_api_key / xai_api_key. Without one, the key is read
        # from the environment at call time. Kept as SecretStr until the SDK call.
        self._api_key = api_key

    def _key(self) -> SecretStr | None:
        if self._api_key is not None:
            return self._api_key
        raw = os.getenv(_KEY_ENV.get(self.provider, "OPENAI_API_KEY"))
        return SecretStr(raw) if raw and raw.strip() else None

    def news_check(self, symbol: str, headlines: Iterable[Any]) -> NewsDecision:
        if not isinstance(symbol, str) or not _SYMBOL.fullmatch(symbol):
            return skip("invalid symbol")
        provider = self.config.providers.get(self.provider)
        if provider is None:
            _log.warning("News check skipped: unknown LLM provider %r", self.provider)
            return skip("LLM unavailable or response invalid")
        cleaned = clean_headlines(
            headlines, limit=self.config.max_headlines, max_chars=self.config.max_headline_chars
        )
        try:
            from openai import OpenAI

            key = self._key()
            if key is None or not key.get_secret_value():
                raise RuntimeError("LLM API key is missing")
            client = OpenAI(
                api_key=key.get_secret_value(),
                timeout=self.timeout,
                max_retries=0,
                base_url=provider.base_url,
            )
            response = client.chat.completions.create(
                model=provider.model,
                messages=[
                    {"role": "system", "content": _PROMPT.read_text(encoding="utf-8")},
                    {
                        "role": "user",
                        "content": json.dumps({"symbol": symbol, "headlines": cleaned}),
                    },
                ],
                response_format={"type": "json_object"},
            )
            result = response.choices[0].message.content
            if result is None:
                raise ValueError("LLM returned an empty response")
            decision = NewsDecision.model_validate_json(result)
            if len(decision.reason) > self.config.max_reason_chars:
                raise ValueError("LLM reason is too long")
        except (
            ImportError,
            RuntimeError,
            ValueError,
            ValidationError,
            TypeError,
            IndexError,
            AttributeError,
        ) as error:
            _log.warning("News check failed for %s (%s)", symbol, type(error).__name__)
            return skip("LLM unavailable or response invalid")
        # Fail closed: any unexpected error from the SDK or network means SKIP.
        except Exception as error:  # noqa: BLE001
            _log.warning("News check failed for %s (%s)", symbol, type(error).__name__)
            return skip("LLM request failed")
        if decision.decision == "SKIP":
            _log.info("LLM advised SKIP for %s: %s", symbol, decision.reason)
        return decision

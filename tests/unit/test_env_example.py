"""`.env.example` must load cleanly through the real settings parser, list
every secret the bot reads, and ship with live trading off."""

from __future__ import annotations

from pathlib import Path

import pytest

from trading_bot.config.settings import Settings

ROOT = Path(__file__).parents[2]
SECRETS = {
    "TIGER_ID",
    "TIGER_PAPER_ACCOUNT",
    "TIGER_LIVE_ACCOUNT",
    "TIGER_PRIVATE_KEY_PATH",
    "TIGER_BAR_TIME",
    "OPENAI_API_KEY",
    "XAI_API_KEY",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_CHAT_ID",
}


def test_env_example_loads_and_is_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    settings = Settings.from_env(env_file=ROOT / ".env.example")
    assert settings.live_trading is False and settings.allow_shorts is False
    assert settings.tiger_id is None and settings.tiger_bar_time is None


def test_env_example_lists_every_secret() -> None:
    keys = {
        line.split("=", 1)[0].strip()
        for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
        if "=" in line and not line.lstrip().startswith("#")
    }
    assert keys >= SECRETS
    assert {key.lower() for key in keys} <= set(Settings.model_fields)

import sys
from types import ModuleType, SimpleNamespace

import pytest

from trading_bot.ai.client import LLMClient


def install_openai_stub(monkeypatch, response_content, *, error=None, captured=None):
    module = ModuleType("openai")

    class FakeOpenAI:
        def __init__(self, **kwargs):
            if captured is not None:
                captured["client"] = kwargs
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create_completion))

        def create_completion(self, **kwargs):
            if captured is not None:
                captured["request"] = kwargs
            if error is not None:
                raise error
            message = SimpleNamespace(content=response_content)
            return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    module.OpenAI = FakeOpenAI
    monkeypatch.setitem(sys.modules, "openai", module)


def test_news_check_uses_bounded_openai_client_and_strict_response(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-token")
    captured = {}
    install_openai_stub(
        monkeypatch,
        '{"decision":"OK","reason":"No material risk","confidence":0.8}',
        captured=captured,
    )

    result = LLMClient(timeout=3.5).news_check("AAPL", ["sample headline"])

    assert result.decision == "OK"
    assert result.confidence == 0.8
    assert captured["client"]["timeout"] == 3.5
    assert captured["client"]["max_retries"] == 0
    assert captured["request"]["model"] == "gpt-4o-mini"
    assert captured["request"]["response_format"] == {"type": "json_object"}


def test_xai_news_check_uses_configured_host_and_model(monkeypatch):
    monkeypatch.setenv("XAI_API_KEY", "test-token")
    captured = {}
    install_openai_stub(
        monkeypatch,
        '{"decision":"SKIP","reason":"Risk headline","confidence":1}',
        captured=captured,
    )

    result = LLMClient(provider="xai").news_check("AAPL", ["sample headline"])

    assert result.decision == "SKIP"
    assert captured["client"]["base_url"] == "https://api.x.ai/v1"
    assert captured["request"]["model"] == "grok-2-latest"


@pytest.mark.parametrize(
    "content",
    [
        None,
        "not-json",
        '{"decision":"BUY","reason":"invalid action","confidence":1}',
        '{"decision":"OK","reason":"extra","confidence":1,"order":true}',
    ],
)
def test_news_check_fails_closed_on_invalid_responses(monkeypatch, content):
    monkeypatch.setenv("OPENAI_API_KEY", "test-token")
    install_openai_stub(monkeypatch, content)

    result = LLMClient().news_check("AAPL", ["sample headline"])

    assert result.decision == "SKIP"
    assert result.confidence == 0


def test_news_check_fails_closed_on_provider_and_sdk_errors(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-token")
    assert LLMClient(provider="unknown").news_check("AAPL", []).decision == "SKIP"

    install_openai_stub(monkeypatch, None, error=OSError("network unavailable"))
    result = LLMClient().news_check("AAPL", [])
    assert result.decision == "SKIP"
    assert result.reason == "LLM request failed"

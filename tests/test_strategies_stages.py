from datetime import datetime, timedelta
from pathlib import Path

import pytest

from trading_bot.ai.client import LLMClient
from trading_bot.stages.ledger import StageLedger
from trading_bot.stages.promotion import promotion_report
from trading_bot.strategies.custom.example_stub import ExampleStrategy
from trading_bot.strategies.spec_engine import StrategySpec, load_spec, signal

ROOT = Path(__file__).parents[1]


def base_spec():
    return {
        "name": "sample",
        "version": "1",
        "description": "test",
        "source": {"tool": "manual", "external_results": "UNTRUSTED"},
        "timeframe": "1min",
        "universe": "default",
        "allowed_regimes": ["CALM_TREND"],
        "indicators": [{"id": "average", "type": "SMA", "params": {"period": 2}}],
        "entry": [{"left": "close", "operator": ">", "right": "average"}],
        "exit": {
            "stop_loss": {"type": "percent", "value": 0.01},
            "take_profit": {"type": "r_multiple", "value": 2},
        },
        "side": "long",
    }


def test_spec_rejects_unknown_key_indicator_universe_and_disabled_short(tmp_path):
    config = base_spec()
    config["unexpected"] = True
    with pytest.raises(ValueError):
        StrategySpec.model_validate(config)
    config = base_spec()
    config["indicators"][0]["type"] = "MAGIC"
    with pytest.raises(ValueError):
        StrategySpec.model_validate(config)
    config = base_spec()
    config["universe"] = ["NOT-IN-UNIVERSE"]
    path = tmp_path / "spec.yaml"
    import yaml

    path.write_text(yaml.safe_dump(config))
    with pytest.raises(ValueError, match="subset"):
        load_spec(path, {"AAPL"})
    config = base_spec()
    config["side"] = "short"
    path.write_text(yaml.safe_dump(config))
    with pytest.raises(ValueError, match="ALLOW_SHORTS"):
        load_spec(path, {"AAPL"})


def test_yaml_and_python_signals_only_use_provided_history():
    spec = StrategySpec.model_validate(base_spec())
    start = datetime(2024, 1, 2, 14, 30)
    history = [
        {
            "timestamp": start + timedelta(minutes=i),
            "open": close,
            "high": close,
            "low": close,
            "close": close,
            "volume": 100,
        }
        for i, close in enumerate([10, 10, 12])
    ]
    assert signal(spec, history[:2]) is False
    assert signal(spec, history) is True
    strategy = ExampleStrategy()
    assert strategy.signal("AAPL", history[:2]) is False


def test_deposits_are_separate_from_trading_pnl(tmp_path):
    ledger = StageLedger(tmp_path / "stage.sqlite")
    ledger.transaction("deposit", 500, "2024-01-01")
    ledger.transaction("withdrawal", 20, "2024-01-02")
    assert ledger.external_cash_flow() == 480
    assert ledger.db.execute("SELECT COUNT(*) FROM stage_history").fetchone()[0] == 0


def test_promotion_fails_missing_criteria_and_blocks_funds_in_drawdown():
    failed = promotion_report(
        trading_days=0,
        trades=0,
        net_pnl=-1,
        max_drawdown_pct=20,
        risk_violations=1,
        recent_daily_pnl=[-1],
        in_drawdown=True,
    )
    assert failed["result"] == "FAIL"
    assert failed["recommendation"] == "DO NOT ADD FUNDS"
    passed = promotion_report(
        trading_days=50,
        trades=60,
        net_pnl=100,
        max_drawdown_pct=5,
        risk_violations=0,
        recent_daily_pnl=[1],
        in_drawdown=False,
        current_stage_index=0,
    )
    assert passed["result"] == "PASS"
    assert passed["next_stage"] == "Stage 2"
    assert passed["recommendation"] == "NEXT STEP ONLY: Stage 2"


def test_invalid_llm_response_fails_safe_to_skip(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    answer = LLMClient().news_check("AAPL", ["headline"])
    assert answer.decision == "SKIP"

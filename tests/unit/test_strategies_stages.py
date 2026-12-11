from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from trading_bot.ai.client import LLMClient
from trading_bot.stages.ledger import StageLedger
from trading_bot.stages.promotion import promotion_report
from trading_bot.strategies.custom.example_stub import ExampleStrategy
from trading_bot.strategies.spec_engine import StrategySpec, load_spec, signal

ROOT = Path(__file__).parents[2]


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
    start = datetime(2024, 1, 2, 14, 30, tzinfo=UTC)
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
    assert ledger.stage_history() == []


def test_stage_ledger_validates_and_records_transactions(tmp_path):
    ledger = StageLedger(tmp_path / "ledger.sqlite")
    for kind, amount in [("transfer", 10), ("deposit", 0), ("withdrawal", -1)]:
        with pytest.raises(ValueError):
            ledger.transaction(kind, amount, "2024-01-01")

    # Since ROADMAP 16 drawdown is a fraction (0.02 = 2%) and money is Decimal.
    ledger.record_stage("paper", "2024-01-01", "2024-01-31", 12, 4.5, 1.5, 0.02, "sample", "PASS")
    [row] = ledger.stage_history()
    assert (row["stage"], row["trades"], row["net_pnl"], row["fees"], row["result"]) == (
        "paper",
        12,
        4.5,
        1.5,
        "PASS",
    )
    assert ledger.external_cash_flow() == 0


def test_promotion_fails_missing_criteria_and_blocks_funds_in_drawdown():
    failed = promotion_report(
        trading_days=0,
        trades=0,
        net_pnl=-1,
        max_drawdown=0.2,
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
        max_drawdown=0.05,
        risk_violations=0,
        recent_daily_pnl=[1],
        in_drawdown=False,
        current_stage_index=0,
    )
    assert passed["result"] == "PASS"
    assert passed["next_stage"] == "Stage 2"
    assert passed["recommendation"] == "NEXT STEP ONLY: Stage 2"


def test_promotion_checks_live_performance_recent_losses_and_bad_inputs():
    live_mismatch = promotion_report(
        trading_days=50,
        trades=60,
        net_pnl=100,
        max_drawdown=0.05,
        risk_violations=0,
        recent_daily_pnl=[1],
        in_drawdown=False,
        live_pnl=50,
        paper_pnl=100,
    )
    assert live_mismatch["criteria"]["live performance within paper tolerance"] is False
    assert live_mismatch["result"] == "FAIL"

    recent_loss = promotion_report(
        trading_days=50,
        trades=60,
        net_pnl=100,
        max_drawdown=0.05,
        risk_violations=0,
        recent_daily_pnl=[-1, -1, -1],
        in_drawdown=False,
    )
    assert recent_loss["result"] == "PASS"
    assert recent_loss["recommendation"] == "DO NOT ADD FUNDS"

    with pytest.raises(ValueError, match="finite"):
        promotion_report(
            trading_days=50,
            trades=60,
            net_pnl=float("nan"),
            max_drawdown=0.05,
            risk_violations=0,
            recent_daily_pnl=[],
            in_drawdown=False,
        )
    with pytest.raises(ValueError, match="outside"):
        promotion_report(
            trading_days=50,
            trades=60,
            net_pnl=100,
            max_drawdown=0.05,
            risk_violations=0,
            recent_daily_pnl=[],
            in_drawdown=False,
            current_stage_index=999,
        )


def test_invalid_llm_response_fails_safe_to_skip(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    answer = LLMClient().news_check("AAPL", ["headline"])
    assert answer.decision == "SKIP"

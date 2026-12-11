import pytest
import yaml

from trading_bot import main
from trading_bot.intake import pipeline
from trading_bot.intake.pipeline import eligible_strategies
from trading_bot.strategies.spec_engine import StrategySpec, spec_fingerprint


def test_live_requires_both_guards(monkeypatch):
    monkeypatch.setenv("LIVE_TRADING", "false")
    with pytest.raises(RuntimeError, match="LIVE_TRADING"):
        main.main(["live", "--confirm-live"])
    monkeypatch.setenv("LIVE_TRADING", "true")
    with pytest.raises(RuntimeError, match="LIVE_TRADING"):
        main.main(["live"])


def test_strategy_version_change_resets_status(tmp_path, monkeypatch):
    spec = {
        "name": "candidate-test",
        "version": "2",
        "description": "test",
        "source": {"tool": "manual"},
        "timeframe": "1min",
        "universe": "default",
        "allowed_regimes": ["CALM_TREND"],
        "indicators": [{"id": "ma", "type": "SMA", "params": {"period": 2}}],
        "entry": [{"left": "close", "operator": ">", "right": "ma"}],
        "exit": {
            "stop_loss": {"type": "percent", "value": 0.01},
            "take_profit": {"type": "percent", "value": 0.02},
        },
        "side": "long",
    }
    spec_path = tmp_path / "candidate.yaml"
    spec_path.write_text(yaml.safe_dump(spec))
    registry_path = tmp_path / "registry.yaml"
    registry_path.write_text(
        yaml.safe_dump(
            {
                "strategies": {
                    "candidate-test": {
                        "version": "1",
                        "status": "LIVE_APPROVED",
                        "holdout_uses": [],
                    }
                }
            }
        )
    )
    specs_dir = tmp_path / "specs"
    monkeypatch.setattr(pipeline, "REGISTRY", registry_path)
    monkeypatch.setattr(pipeline, "SPECS_DIR", specs_dir)
    pipeline.import_strategy(spec_path)
    entry = yaml.safe_load(registry_path.read_text())["strategies"]["candidate-test"]
    assert entry["status"] == "CANDIDATE"
    assert entry["holdout_uses"] == []


def test_paper_and_live_strategy_approval_threshold(tmp_path, monkeypatch):
    # Since ROADMAP 0.7, eligibility also requires the spec file on disk to match
    # the approved content fingerprint, so the setup writes real specs.
    specs_dir = tmp_path / "specs"
    specs_dir.mkdir()
    fingerprints = {}
    for name in ("candidate", "paper", "live"):
        spec = {
            "name": name,
            "version": "1",
            "description": "test",
            "source": {"tool": "manual"},
            "timeframe": "1min",
            "universe": "default",
            "allowed_regimes": ["CALM_TREND"],
            "indicators": [{"id": "ma", "type": "SMA", "params": {"period": 2}}],
            "entry": [{"left": "close", "operator": ">", "right": "ma"}],
            "exit": {
                "stop_loss": {"type": "percent", "value": 0.01},
                "take_profit": {"type": "percent", "value": 0.02},
            },
            "side": "long",
        }
        (specs_dir / f"{name}.yaml").write_text(yaml.safe_dump(spec))
        fingerprints[name] = spec_fingerprint(StrategySpec.model_validate(spec))
    registry = tmp_path / "registry.yaml"
    registry.write_text(
        yaml.safe_dump(
            {
                "strategies": {
                    # Since ROADMAP 12 the registry schema requires a version.
                    "candidate": {
                        "version": "1",
                        "status": "CANDIDATE",
                        "content_sha256": fingerprints["candidate"],
                    },
                    "paper": {
                        "version": "1",
                        "status": "PAPER_APPROVED",
                        "content_sha256": fingerprints["paper"],
                    },
                    "live": {
                        "version": "1",
                        "status": "LIVE_APPROVED",
                        "content_sha256": fingerprints["live"],
                    },
                }
            }
        )
    )
    monkeypatch.setattr(pipeline, "REGISTRY", registry)
    monkeypatch.setattr(pipeline, "SPECS_DIR", specs_dir)
    assert set(eligible_strategies("paper")) == {"paper", "live"}
    assert eligible_strategies("live") == ["live"]


def test_locked_holdout_cannot_be_used_twice(tmp_path, monkeypatch):
    spec = {
        "name": "locked",
        "version": "1",
        "description": "test",
        "source": {"tool": "manual"},
        "timeframe": "1min",
        "universe": "default",
        "allowed_regimes": ["CALM_TREND"],
        "indicators": [{"id": "ma", "type": "SMA", "params": {"period": 2}}],
        "entry": [{"left": "close", "operator": ">", "right": "ma"}],
        "exit": {
            "stop_loss": {"type": "percent", "value": 0.01},
            "take_profit": {"type": "percent", "value": 0.02},
        },
        "side": "long",
    }
    registry = tmp_path / "registry.yaml"
    registry.write_text(
        yaml.safe_dump(
            {
                "strategies": {
                    "locked": {
                        "version": "1",
                        "status": "REJECTED",
                        "holdout_uses": [{"version": "1"}],
                    }
                }
            }
        )
    )
    specs_dir = tmp_path / "specs"
    specs_dir.mkdir()
    (specs_dir / "locked.yaml").write_text(yaml.safe_dump(spec))
    monkeypatch.setattr(pipeline, "REGISTRY", registry)
    monkeypatch.setattr(pipeline, "SPECS_DIR", specs_dir)
    with pytest.raises(ValueError, match="already been used"):
        pipeline.validate_strategy("locked", [])

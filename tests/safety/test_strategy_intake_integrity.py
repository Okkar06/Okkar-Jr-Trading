"""Red lines: the bot never promotes strategies, and untrusted strategy specs
must not escape their directory. An approval belongs to the exact rules that
were reviewed: changed content without a version bump loses it.

See docs/handoff/007-strategy-intake-integrity.md (ROADMAP 0.7).
"""

from pathlib import Path
from typing import Any

import pytest
import yaml

from trading_bot.intake import pipeline
from trading_bot.strategies.spec_engine import StrategySpec, spec_fingerprint


def spec_dict(name: str = "safe-name", version: str = "1", **overrides: Any) -> dict[str, Any]:
    spec: dict[str, Any] = {
        "name": name,
        "version": version,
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
    spec.update(overrides)
    return spec


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    specs_dir = tmp_path / "repo" / "specs"
    registry = tmp_path / "repo" / "registry.yaml"
    registry.parent.mkdir(parents=True)
    registry.write_text(yaml.safe_dump({"strategies": {}}))
    monkeypatch.setattr(pipeline, "REGISTRY", registry)
    monkeypatch.setattr(pipeline, "SPECS_DIR", specs_dir)
    return tmp_path


def write(path: Path, spec: dict[str, Any]) -> Path:
    path.write_text(yaml.safe_dump(spec, sort_keys=False))
    return path


def registry() -> dict[str, Any]:
    return yaml.safe_load(pipeline.REGISTRY.read_text())["strategies"]


def approve(name: str, status: str = "PAPER_APPROVED") -> None:
    """Simulate the human's manual registry edit."""
    data = yaml.safe_load(pipeline.REGISTRY.read_text())
    data["strategies"][name]["status"] = status
    pipeline.REGISTRY.write_text(yaml.safe_dump(data, sort_keys=False))


# --- Strategy names cannot escape the specs directory ---------------------------------

BAD_NAMES = ["../../escape", "a/b", "a\\b", "UPPER", "-leading", "", "x" * 65, "a b", "a.b"]


@pytest.mark.parametrize("name", BAD_NAMES)
def test_spec_name_must_be_a_safe_slug(name: str) -> None:
    with pytest.raises(ValueError):
        StrategySpec.model_validate(spec_dict(name=name))


@pytest.mark.parametrize("name", ["safe-name", "a", "orb-5m-v2", "x" * 64])
def test_safe_names_are_accepted(name: str) -> None:
    assert StrategySpec.model_validate(spec_dict(name=name)).name == name


def test_import_with_traversal_name_writes_nothing(workspace: Path) -> None:
    source = write(workspace / "evil.yaml", spec_dict(name="../../escape"))
    with pytest.raises(ValueError):
        pipeline.import_strategy(source)
    assert not (workspace / "escape.yaml").exists()
    assert not pipeline.SPECS_DIR.exists() or list(pipeline.SPECS_DIR.iterdir()) == []
    assert registry() == {}


@pytest.mark.parametrize("name", ["../../escape", "a/b", "UPPER", ""])
def test_validate_rejects_unsafe_name_before_reading_files(workspace: Path, name: str) -> None:
    with pytest.raises(ValueError, match="strategy name"):
        pipeline.validate_strategy(name, [])


# --- Approvals are tied to the exact reviewed content ---------------------------------


def test_import_records_a_content_fingerprint(workspace: Path) -> None:
    source = write(workspace / "s.yaml", spec_dict())
    entry = pipeline.import_strategy(source)
    expected = spec_fingerprint(StrategySpec.model_validate(spec_dict()))
    assert entry["content_sha256"] == expected


def test_changed_content_same_version_resets_approval_and_keeps_holdout(
    workspace: Path,
) -> None:
    source = write(workspace / "s.yaml", spec_dict())
    pipeline.import_strategy(source)
    approve("safe-name", "LIVE_APPROVED")
    data = yaml.safe_load(pipeline.REGISTRY.read_text())
    data["strategies"]["safe-name"]["holdout_uses"] = [{"version": "1"}]
    pipeline.REGISTRY.write_text(yaml.safe_dump(data))

    changed = spec_dict(
        exit={
            "stop_loss": {"type": "percent", "value": 0.05},
            "take_profit": {"type": "percent", "value": 0.02},
        }
    )
    pipeline.import_strategy(write(workspace / "s.yaml", changed))

    entry = registry()["safe-name"]
    assert entry["status"] == "CANDIDATE"
    assert "content changed without a version bump" in entry["reason"]
    assert entry["holdout_uses"] == [{"version": "1"}]
    assert pipeline.eligible_strategies("paper") == []


def test_formatting_only_change_keeps_approval(workspace: Path) -> None:
    source = write(workspace / "s.yaml", spec_dict())
    pipeline.import_strategy(source)
    approve("safe-name")
    source.write_text("# reviewed by me\n" + yaml.safe_dump(spec_dict(), sort_keys=True))
    pipeline.import_strategy(source)
    assert registry()["safe-name"]["status"] == "PAPER_APPROVED"
    assert pipeline.eligible_strategies("paper") == ["safe-name"]


def test_version_bump_still_resets_to_candidate(workspace: Path) -> None:
    pipeline.import_strategy(write(workspace / "s.yaml", spec_dict()))
    approve("safe-name")
    pipeline.import_strategy(write(workspace / "s.yaml", spec_dict(version="2")))
    entry = registry()["safe-name"]
    assert entry["status"] == "CANDIDATE"
    assert entry["version"] == "2"


def test_reimporting_the_stored_spec_file_does_not_crash(workspace: Path) -> None:
    pipeline.import_strategy(write(workspace / "s.yaml", spec_dict()))
    stored = pipeline.SPECS_DIR / "safe-name.yaml"
    assert pipeline.import_strategy(stored)["status"] == "CANDIDATE"


# --- Eligibility is checked against the file on disk at use time ----------------------


def test_direct_edit_of_approved_spec_file_makes_it_ineligible(workspace: Path) -> None:
    pipeline.import_strategy(write(workspace / "s.yaml", spec_dict()))
    approve("safe-name", "LIVE_APPROVED")
    assert pipeline.eligible_strategies("live") == ["safe-name"]

    stored = pipeline.SPECS_DIR / "safe-name.yaml"
    edited = spec_dict(entry=[{"left": "close", "operator": "<", "right": "ma"}])
    write(stored, edited)

    assert pipeline.eligible_strategies("live") == []
    assert pipeline.eligible_strategies("paper") == []


def test_deleted_spec_file_is_not_eligible(workspace: Path) -> None:
    pipeline.import_strategy(write(workspace / "s.yaml", spec_dict()))
    approve("safe-name")
    (pipeline.SPECS_DIR / "safe-name.yaml").unlink()
    assert pipeline.eligible_strategies("paper") == []


def test_approval_without_fingerprint_is_not_eligible(workspace: Path) -> None:
    pipeline.import_strategy(write(workspace / "s.yaml", spec_dict()))
    data = yaml.safe_load(pipeline.REGISTRY.read_text())
    data["strategies"]["safe-name"]["status"] = "PAPER_APPROVED"
    del data["strategies"]["safe-name"]["content_sha256"]
    pipeline.REGISTRY.write_text(yaml.safe_dump(data))
    assert pipeline.eligible_strategies("paper") == []


def test_unparseable_spec_file_is_not_eligible(workspace: Path) -> None:
    pipeline.import_strategy(write(workspace / "s.yaml", spec_dict()))
    approve("safe-name")
    (pipeline.SPECS_DIR / "safe-name.yaml").write_text("name: [unclosed")
    assert pipeline.eligible_strategies("paper") == []


def test_unsafe_name_in_registry_is_not_eligible(workspace: Path) -> None:
    data = {"strategies": {"../../escape": {"status": "LIVE_APPROVED", "content_sha256": "x"}}}
    pipeline.REGISTRY.write_text(yaml.safe_dump(data))
    assert pipeline.eligible_strategies("live") == []

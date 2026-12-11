"""ROADMAP 12 (red line: the bot never promotes strategies).

The registry has a strict schema; an invalid registry makes nothing eligible;
approvals are manual edits only; a version change keeps the holdout record.
"""

from __future__ import annotations

import ast
import copy
from pathlib import Path
from typing import Any

import pytest
import yaml

from trading_bot import main
from trading_bot.fees import FeeModel
from trading_bot.intake import pipeline
from trading_bot.intake import registry as registry_file
from trading_bot.intake.registry import RegistryError, check_bot_write
from trading_bot.strategies.spec_engine import StrategySpec, rules_fingerprint

ROOT = Path(__file__).parents[2]
HASH = "a" * 64


def spec_dict(version: str = "1", **overrides: Any) -> dict[str, Any]:
    spec: dict[str, Any] = {
        "name": "life",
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
    registry = tmp_path / "registry.yaml"
    registry.write_text(yaml.safe_dump({"strategies": {}}), encoding="utf-8")
    monkeypatch.setattr(pipeline, "REGISTRY", registry)
    monkeypatch.setattr(pipeline, "SPECS_DIR", tmp_path / "specs")
    return tmp_path


def import_spec(workspace: Path, spec: dict[str, Any]) -> dict[str, Any]:
    source = workspace / "source.yaml"
    source.write_text(yaml.safe_dump(spec), encoding="utf-8")
    return pipeline.import_strategy(source)


def human_edit(workspace: Path, **changes: Any) -> None:
    path = workspace / "registry.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["strategies"]["life"].update(changes)
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


def entry(status: str = "CANDIDATE", version: str = "1", content: str = HASH) -> dict[str, Any]:
    return {"version": version, "status": status, "content_sha256": content}


# --- Approvals are manual edits only --------------------------------------------------------


@pytest.mark.parametrize("status", ["PAPER_APPROVED", "LIVE_APPROVED"])
def test_the_bot_cannot_create_an_approval(status: str) -> None:
    before = {"strategies": {"life": entry("BACKTEST_PASS")}}
    after = {"strategies": {"life": entry(status)}}
    with pytest.raises(PermissionError, match="Only the human"):
        check_bot_write(before, after)
    with pytest.raises(PermissionError):
        check_bot_write({"strategies": {}}, after)  # a brand-new approved entry


@pytest.mark.parametrize(
    "change", [{"version": "2"}, {"content": "b" * 64}, {"status": "LIVE_APPROVED"}]
)
def test_the_bot_cannot_change_an_approval(change: dict[str, str]) -> None:
    before = {"strategies": {"life": entry("PAPER_APPROVED")}}
    after = {"strategies": {"life": entry(**{"status": "PAPER_APPROVED", **change})}}
    with pytest.raises(PermissionError):
        check_bot_write(before, after)


def test_an_unchanged_human_approval_can_be_written_back() -> None:
    before = {"strategies": {"life": entry("LIVE_APPROVED")}}
    check_bot_write(before, copy.deepcopy(before))


def test_the_bot_may_withdraw_an_approval() -> None:
    before = {"strategies": {"life": entry("LIVE_APPROVED")}}
    check_bot_write(before, {"strategies": {"life": entry("CANDIDATE", version="2")}})


def test_a_refused_write_leaves_the_file_unchanged(workspace: Path) -> None:
    path = workspace / "registry.yaml"
    before = registry_file.read(path)
    original = path.read_text(encoding="utf-8")
    with pytest.raises(PermissionError):
        registry_file.write(path, before, {"strategies": {"life": entry("LIVE_APPROVED")}})
    assert path.read_text(encoding="utf-8") == original


def test_no_bot_code_writes_an_approved_status() -> None:
    """Source scan: the approved status strings appear only in the registry
    module's Status enum; nothing else in trading_bot/ can spell them."""
    offenders = []
    for path in sorted((ROOT / "trading_bot").rglob("*.py")):
        if path.name == "registry.py" and path.parent.name == "intake":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            text = node.value if isinstance(node, ast.Constant) else None
            if isinstance(text, str) and ("PAPER_APPROVED" in text or "LIVE_APPROVED" in text):
                offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert offenders == []


def test_import_keeps_a_human_approval_only_for_identical_content(workspace: Path) -> None:
    import_spec(workspace, spec_dict())
    human_edit(workspace, status="LIVE_APPROVED")
    assert import_spec(workspace, spec_dict())["status"] == "LIVE_APPROVED"
    assert pipeline.eligible_strategies("live") == ["life"]
    assert import_spec(workspace, spec_dict(version="2"))["status"] == "CANDIDATE"
    assert pipeline.eligible_strategies("paper") == []


# --- A version change keeps the holdout record ------------------------------------------------


def test_a_version_bump_on_import_keeps_every_holdout_use(workspace: Path) -> None:
    import_spec(workspace, spec_dict())
    use = {"version": "1", "rules_sha256": HASH}
    human_edit(workspace, holdout_uses=[use])
    item = import_spec(workspace, spec_dict(version="2"))
    assert item["status"] == "CANDIDATE"
    assert item["holdout_uses"] == [use]


def test_reimporting_the_same_rules_as_a_new_version_cannot_reuse_the_holdout(
    workspace: Path,
) -> None:
    import_spec(workspace, spec_dict())
    rules = rules_fingerprint(StrategySpec.model_validate(spec_dict()))
    human_edit(workspace, holdout_uses=[{"version": "1", "rules_sha256": rules}])
    import_spec(workspace, spec_dict(version="2", description="reworded"))
    with pytest.raises(ValueError, match="already been used"):
        pipeline.validate_strategy("life", [], fees=FeeModel(minimum_per_order_usd=1))


# --- Strict schema: an untrusted registry makes nothing eligible ------------------------------


def valid_registry() -> dict[str, Any]:
    return {
        "strategies": {
            "life": {
                "version": "1",
                "status": "LIVE_APPROVED",
                "reason": "",
                "content_sha256": HASH,
                "holdout_uses": [{"version": "1", "rules_sha256": HASH}],
            }
        }
    }


@pytest.mark.parametrize(
    "corrupt",
    [
        lambda r: r["strategies"]["life"].update(status="APPROVED"),
        lambda r: r["strategies"]["life"].update(status="live_approved"),
        lambda r: r["strategies"]["life"].update(version=1),
        lambda r: r["strategies"]["life"].update(content_sha256="x"),
        lambda r: r["strategies"]["life"].update(extra=True),
        lambda r: r["strategies"]["life"].pop("status"),
        lambda r: r["strategies"]["life"]["holdout_uses"].append({"when": "today"}),
        lambda r: r["strategies"]["life"].update(holdout_uses={"version": "1"}),
        lambda r: r["strategies"].update({"../escape": r["strategies"]["life"]}),
        lambda r: r.update(extra={}),
        lambda r: r.update(strategies=[]),
    ],
)
def test_invalid_registry_is_refused(corrupt: Any) -> None:
    raw = valid_registry()
    registry_file.parse(copy.deepcopy(raw))  # the baseline is valid
    corrupt(raw)
    with pytest.raises(RegistryError):
        registry_file.parse(raw)


@pytest.mark.parametrize("content", ["strategies: [unclosed", "- a list", "strategies: 5"])
def test_an_invalid_registry_file_makes_nothing_eligible_and_blocks_writes(
    workspace: Path, content: str
) -> None:
    import_spec(workspace, spec_dict())
    human_edit(workspace, status="LIVE_APPROVED")
    assert pipeline.eligible_strategies("live") == ["life"]
    path = workspace / "registry.yaml"
    path.write_text(content, encoding="utf-8")
    assert pipeline.eligible_strategies("live") == []
    assert pipeline.eligible_strategies("paper") == []
    with pytest.raises(RegistryError):
        import_spec(workspace, spec_dict())
    assert path.read_text(encoding="utf-8") == content  # never overwritten


def test_list_strategies_refuses_an_invalid_registry(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = workspace / "registry.yaml"
    path.write_text("strategies: {bad name: {}}", encoding="utf-8")
    monkeypatch.setattr(main, "REGISTRY", path)
    assert main.main(["list-strategies"]) == 2
    assert "Refused" in capsys.readouterr().err


def test_list_strategies_prints_a_valid_registry(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import_spec(workspace, spec_dict())
    monkeypatch.setattr(main, "REGISTRY", workspace / "registry.yaml")
    assert main.main(["list-strategies"]) == 0
    assert "life: 1 CANDIDATE" in capsys.readouterr().out


def test_the_shipped_registry_is_valid() -> None:
    registry_file.read(ROOT / "trading_bot/strategies/registry.yaml")

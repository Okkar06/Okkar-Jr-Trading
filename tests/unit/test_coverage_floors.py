"""The CI coverage-floor checker (ROADMAP item 1) fails when a safety area drops."""

import json
from pathlib import Path
from typing import Any

from scripts.check_coverage_floors import FLOORS, check, group_coverage, main


def file_summary(covered: int, statements: int, branches: int = 0, hit: int = 0) -> Any:
    return {
        "summary": {
            "covered_lines": covered,
            "num_statements": statements,
            "covered_branches": hit,
            "num_branches": branches,
        }
    }


def full_report() -> dict[str, Any]:
    return {
        "files": {
            prefix + ("x.py" if prefix.endswith("/") else ""): file_summary(10, 10)
            for prefix in FLOORS
        }
    }


def test_safety_areas_have_90_percent_floors() -> None:
    for area in ("risk/", "execution/", "stages/", "fees.py", "sizing.py"):
        assert FLOORS[f"trading_bot/{area}"] >= 90.0


def test_group_coverage_combines_files_and_branches() -> None:
    data = {
        "files": {
            "trading_bot\\risk\\a.py": file_summary(8, 10, branches=10, hit=10),
            "trading_bot/risk/b.py": file_summary(0, 0),
            "trading_bot/other.py": file_summary(0, 50),
        }
    }
    assert group_coverage(data, "trading_bot/risk/") == 90.0
    assert group_coverage(data, "trading_bot/stages/") is None


def test_check_passes_when_every_area_meets_its_floor() -> None:
    assert check(full_report()) == []


def test_check_fails_on_a_low_or_missing_area() -> None:
    data = full_report()
    data["files"]["trading_bot/fees.py"] = file_summary(89, 100)
    del data["files"]["trading_bot/stages/x.py"]
    failures = check(data)
    assert any("fees.py: 89.00%" in failure for failure in failures)
    assert any("stages/: no coverage data" in failure for failure in failures)


def test_main_exit_code(tmp_path: Path) -> None:
    good = tmp_path / "good.json"
    good.write_text(json.dumps(full_report()), encoding="utf-8")
    assert main(["prog", str(good)]) == 0
    bad_data = full_report()
    bad_data["files"]["trading_bot/risk/x.py"] = file_summary(1, 10)
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(bad_data), encoding="utf-8")
    assert main(["prog", str(bad)]) == 1

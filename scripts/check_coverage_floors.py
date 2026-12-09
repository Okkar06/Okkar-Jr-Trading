"""Enforce per-module coverage floors from a coverage.py JSON report.

Usage (CI runs this after pytest):
    pytest --cov=trading_bot --cov-report=json:coverage.json
    python scripts/check_coverage_floors.py coverage.json

Floors come from the testing-rules skill: >= 90% for the safety-critical areas
(risk/, execution/, stages/, the fee model and sizing). The overall 80% ratchet
is enforced separately by pytest --cov-fail-under. Never lower a floor here.
Coverage per group counts statements plus branches, like coverage.py does.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

FLOORS: dict[str, float] = {
    "trading_bot/risk/": 90.0,
    "trading_bot/execution/": 90.0,
    "trading_bot/stages/": 90.0,
    "trading_bot/fees.py": 90.0,
    "trading_bot/sizing.py": 90.0,
}


def group_coverage(report: dict[str, Any], prefix: str) -> float | None:
    """Combined percent covered for every file under `prefix`, or None if none."""
    found = False
    covered = total = 0
    for name, data in report["files"].items():
        if not name.replace("\\", "/").startswith(prefix):
            continue
        found = True
        summary = data["summary"]
        covered += summary["covered_lines"] + summary.get("covered_branches", 0)
        total += summary["num_statements"] + summary.get("num_branches", 0)
    if not found:
        return None
    return 100.0 * covered / total if total else 100.0


def check(report: dict[str, Any], floors: dict[str, float] = FLOORS) -> list[str]:
    """Return one failure message per group below its floor (or missing)."""
    failures = []
    for prefix, floor in floors.items():
        percent = group_coverage(report, prefix)
        if percent is None:
            failures.append(f"{prefix}: no coverage data (floor {floor:.0f}%)")
        elif percent < floor:
            failures.append(f"{prefix}: {percent:.2f}% is below the {floor:.0f}% floor")
    return failures


def main(argv: list[str]) -> int:
    path = Path(argv[1] if len(argv) > 1 else "coverage.json")
    report = json.loads(path.read_text(encoding="utf-8"))
    for prefix, floor in FLOORS.items():
        percent = group_coverage(report, prefix)
        shown = "missing" if percent is None else f"{percent:.2f}%"
        print(f"{prefix:<28} {shown:>8}  (floor {floor:.0f}%)")
    failures = check(report)
    for failure in failures:
        print(f"FAIL {failure}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

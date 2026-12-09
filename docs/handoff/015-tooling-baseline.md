# 015 - Tooling, CI, pre-commit and test layout (ROADMAP 1)

## Summary
- **CI actions pinned to full commit SHAs** (with the tag in a comment):
  - `actions/checkout` v7.0.1;
  - `actions/setup-python` v7.1.0;
  - `gitleaks/gitleaks-action` v3.0.0.

  Dependabot (the github-actions ecosystem, already configured) proposes updates.
- **Per-module coverage floors are enforced.** A new CI step runs `scripts/check_coverage_floors.py` on the pytest JSON report. It requires **90% for `risk/`, `execution/`, `stages/`, `fees.py` and `sizing.py`** (statements plus branches, per area). The overall 80% ratchet is unchanged.
- **Pre-commit revisions are frozen to SHAs**, with the same versions as before: ruff v0.17.6, gitleaks v8.21.2 and pre-commit-hooks v5.0.0. The hooks are installed locally and run on every file.
- **Test layout moved** to `tests/unit/`, `tests/integration/`, `tests/safety/` and `tests/fixtures/`. The move is pure (`git mv`), with path fixes only.
- **New fail-closed sizing tests** brought `sizing.py` from 87.5% to 100%. Bad inputs size to zero or raise an error.

Not a safety item. No trading logic changed.

## Branch
`chore/tooling-baseline`, stacked on `feat/persisted-risk-state` (7b).

## Files changed
- `.github/workflows/ci.yml`: SHA-pinned actions; the pytest step also writes `coverage.json`; a new "Per-module coverage floors" step.
- `scripts/check_coverage_floors.py` (new): `FLOORS`, `group_coverage`, `check` and `main`. An area with no coverage data also fails.
- `.pre-commit-config.yaml`: SHA-frozen revisions; the header explains `pre-commit autoupdate --freeze` and `pre-commit install`.
- `.gitignore`: `coverage.json`.
- Tests:
  - Moved to `tests/unit/`: `test_ai_client`, `test_backtest_execution`, `test_data_regime_review`, `test_strategies_stages` and `test_trading_core`.
  - Moved to `tests/integration/`: `test_cli_intake` (CLI plus files on disk).
  - `tests/data/sample_bars.csv` → `tests/fixtures/sample_bars.csv`.
  - **Path-only edits, no assertion changes:** `tests/unit/test_strategies_stages.py` (`parents[1]` → `parents[2]`), and the CSV path constant in `tests/safety/test_stage_fee_rules.py` and `tests/safety/test_zero_fee_guard.py`.
  - New: `tests/unit/test_coverage_floors.py` (5 tests) and `tests/safety/test_sizing_inputs_fail_closed.py` (17 tests: non-finite or out-of-range inputs, bad step, precision or size factor, and a fee that never fits the cash).
- Docs:
  - `CLAUDE.md` (commands, fixture path);
  - `.claude/skills/testing-rules/SKILL.md` (layout, floors, check list);
  - `docs/ROADMAP.md` (1 → in review).

## How to test
```
pytest -q --cov=trading_bot --cov-report=json:coverage.json --cov-fail-under=80
python scripts/check_coverage_floors.py coverage.json
pre-commit run --all-files
ruff check . && ruff format --check . && mypy trading_bot
bandit -r trading_bot -ll && pip-audit && gitleaks dir . --redact=100 --no-banner
```

## Check results
- ruff check: PASS
- ruff format --check: PASS (108 files)
- mypy trading_bot: PASS (49 files)
- pytest: PASS, 359 passed (337 + 22 new). Coverage 85.70% overall.
- Per-module floors: PASS. risk 95.21%, execution 95.25%, stages 96.80%, fees.py 95.49%, sizing.py 100%.
- pre-commit run --all-files: PASS (all 9 hooks). The first run's end-of-file-fixer added a final newline to `.gitignore` and `docs/fees/tiger_fee_questions.txt`; nothing else changed.
- bandit -ll: PASS
- pip-audit: PASS (no known vulnerabilities)
- gitleaks `dir .`: no leaks found

## Safety-critical?
No. The CI gate got stricter: there are new floors, and nothing was relaxed.
The safety-test edits only update file paths after the move; the new safety
tests only add coverage.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs
- [x] New inputs validated; YAML safe_load; no eval/exec/pickle (the script reads only the local coverage JSON)
- [x] Network calls have timeouts and use allowlisted hosts (n/a)
- [x] Logs mask sensitive values (n/a)
- [x] New dependencies justified and pip-audit clean (none)
- [x] bandit and gitleaks clean; actions and hooks pinned to SHAs

## Known limitations / TODOs
- On this Windows machine, pre-commit's first environment build failed in virtualenv's shared wheel cache ("Access is denied"). The workaround is setting `VIRTUALENV_OVERRIDE_APP_DATA` to a private folder for the first run.
- Required status checks (`checks` + `secrets`) must be set in GitHub branch protection by the human; that can't be done from the repo.

## Commits
- `chore(ci): pin actions, enforce per-module coverage floors, split test layout`, the commit that adds this file.

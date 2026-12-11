# 025 - SAFETY-CRITICAL CHANGE: strict strategy registry, approvals are manual only (ROADMAP 12)

The human pre-approved the plans for items 12-20 on 2026-12-11 ("the rest of the items I approved all"). The plan was:
- a strict registry schema, where an invalid registry makes nothing eligible;
- a write guard so the bot can never create or change an approval;
- a version change keeps the holdout record;
- atomic writes.

## Summary
- **Strict registry schema** (`trading_bot/intake/registry.py`):
  - names must be safe slugs, and the status one of `CANDIDATE`, `BACKTEST_PASS`, `REJECTED`, `PAPER_APPROVED`, `LIVE_APPROVED`;
  - `version` is a string, and hashes are 64 hex characters;
  - holdout uses have exact keys, and unknown keys are rejected.

  An invalid registry raises `RegistryError`. Then `eligible_strategies` returns nothing (logged), import and validation refuse, the file is never overwritten, and `list-strategies` exits 2.
- **Approvals are manual edits only.** Every bot write goes through `check_bot_write`, which refuses a `PAPER_APPROVED` or `LIVE_APPROVED` entry unless the same status, version and content hash were already in the file. The bot may withdraw an approval (back to `CANDIDATE`) but can never create, upgrade or carry one onto new content. A source-scan test checks that no code outside the registry module contains the approved status strings.
- **Bug fixed: a version bump erased the holdout record.** `import_strategy` used to set `holdout_uses: []` when the version changed. Re-importing the same rules under a new version then let validation spend the locked holdout again, getting round item 11's rules lock. Every holdout use is now kept.
- **Content changes reset status**, as before: a new version or new content gives `CANDIDATE`; formatting-only changes keep the approval.
- **Atomic writes:** the registry is written with `atomic_write_text`, including the Windows retry from handoff 022.

## Branch
`feat/registry-lifecycle`, stacked on `chore/merge-rule` → `feat/backtester` → `fix/atomic-write-retry`. None are merged yet.

## Files changed
- New: `trading_bot/intake/registry.py`.
- `trading_bot/intake/pipeline.py`: validated read and guarded write; holdout uses are kept on a version change; `eligible_strategies` fails closed.
- `trading_bot/main.py`: `list-strategies` uses the validated registry.
- New tests: `tests/safety/test_registry_lifecycle.py` (29).
- `tests/integration/test_cli_intake.py`: the eligibility fixture entries gain `"version": "1"`, which the schema now requires. Integration test; its assertions are unchanged.
- `ARCHITECTURE.md` and `docs/ROADMAP.md` (12 → in review).

## Why
ROADMAP 12: lifecycle states validated, approvals manual only, content changes reset status, registry schema validated. It also fixes the holdout loophole found while starting this item.

## How to test
```
pytest -q tests/safety/test_registry_lifecycle.py tests/safety/test_strategy_intake_integrity.py tests/integration/test_cli_intake.py
pytest -q --cov=trading_bot --cov-report=json:coverage.json --cov-fail-under=80
python scripts/check_coverage_floors.py coverage.json
ruff check . && ruff format --check . && mypy trading_bot && pre-commit run --all-files
bandit -r trading_bot -ll && pip-audit && gitleaks dir . --redact=100 --no-banner
```
Revert test: `git stash push -- trading_bot/intake/pipeline.py` makes 6 of the 29 lifecycle tests fail. Restore with `git stash pop`.

## Check results
- ruff check: PASS
- ruff format --check: PASS
- mypy trading_bot: PASS (56 files)
- pytest: PASS, 638 passed (609 + 29). Coverage 95.82%; `intake/registry.py` 97.6%, `intake/pipeline.py` 93.0%.
- Per-module floors: PASS. risk 96.54%, execution 97.91%, stages 96.80%, fees.py 95.49%, sizing.py 100%.
- Revert test: fails as expected.
- bandit -ll: PASS
- pip-audit: PASS
- gitleaks `dir .`: no leaks found
- pre-commit run --all-files: PASS

## Safety-critical?
**Yes** (strategy lifecycle and promotion). What could go wrong, and what covers it:
- **The bot promotes a strategy.** Covered by `test_the_bot_cannot_create_an_approval`, `test_the_bot_cannot_change_an_approval`, `test_a_refused_write_leaves_the_file_unchanged` and `test_no_bot_code_writes_an_approved_status`.
- **A corrupt or hand-mangled registry makes something eligible.** Covered by 11 schema cases plus 3 unreadable files. Nothing is eligible, and the file is never overwritten.
- **The holdout is reused by re-importing as a new version.** Covered by `test_a_version_bump_on_import_keeps_every_holdout_use` and `test_reimporting_the_same_rules_as_a_new_version_cannot_reuse_the_holdout`.
- **An approval survives a rule change.** Covered by `test_import_keeps_a_human_approval_only_for_identical_content`, plus the existing ROADMAP 0.7 safety tests, all unchanged and passing.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs
- [x] New inputs validated (strict schema, YAML safe_load); no eval/exec/pickle
- [x] Network calls have timeouts and use allowlisted hosts (no network)
- [x] Logs mask sensitive values (a registry error message contains only names and field errors)
- [x] New dependencies justified and pip-audit clean (none added)
- [x] bandit and gitleaks clean

## Known limitations / TODOs
- `version` must be a quoted string in YAML. An unquoted `version: 1` makes the registry invalid (fail closed); the error says which field.
- **No evidence check for approvals.** The schema can't tell whether the human approved a strategy that never passed validation. That remains the human's responsibility; the bot only reports.
- **Merging is still blocked.** `.claude/settings.json` still denies `git merge` and `git push origin main`, so these branches wait for the human (see the session notes).

## Commits
- `feat(intake): strict registry schema, approvals manual only, keep holdout record`, the commit that adds this file.

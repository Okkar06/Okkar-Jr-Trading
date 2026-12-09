# 022 - SAFETY-CRITICAL CHANGE: retry a briefly locked state file on Windows

The human approved this on 2026-12-09 ("yes"), after handoff 021 proposed it.

## Summary
- `atomic_write_text` (`trading_bot/atomic_file.py`) saves the risk state (kill switch, peak equity) and the paper account. It now retries the final `os.replace` when it raises `PermissionError`:
  - up to 5 attempts, with 0.1 s between them (about 0.4 s in all);
  - this is the Windows "access denied" that occurs while another process (antivirus, the indexer, a backup tool) briefly holds the target. It was seen once in the test suite (handoff 021).
- **Fail closed is unchanged.** If the file is still locked after the last attempt, the error is raised, so the caller never believes the state was saved. Other errors (disk full, for example) are not retried.
- **No partial files.** The target keeps its old content, and the temporary file is always removed.
- **The kill switch stays on in memory** even when its save fails, as before.

## Branch
`fix/atomic-write-retry`, from `main` after `feat/spec-engine` was merged.

## Files changed
- `trading_bot/atomic_file.py`: `_replace_with_retry`, `REPLACE_ATTEMPTS`, `REPLACE_PAUSE_SECONDS`; optional `attempts`, `pause` and `sleep` arguments (`sleep` is injectable for tests).
- New: `tests/safety/test_atomic_file.py` (6 tests).
- No existing test changed.

## Why
Handoff 021, known limitations: `test_paper_state.py` failed once with `PermissionError: [WinError 5]` from `os.replace`. On a real Windows machine the same race could make a kill-switch or paper-state save raise.

## How to test
```
pytest -q tests/safety/test_atomic_file.py
pytest -q --cov=trading_bot --cov-report=json:coverage.json --cov-fail-under=80
python scripts/check_coverage_floors.py coverage.json
ruff check . && ruff format --check . && mypy trading_bot && pre-commit run --all-files
bandit -r trading_bot -ll && pip-audit && gitleaks dir . --redact=100 --no-banner
```
Revert test: `git stash push -- trading_bot/atomic_file.py` makes all 6 tests fail. Restore with `git stash pop`.

## Check results
- ruff check: PASS
- ruff format --check: PASS
- mypy trading_bot: PASS
- pytest: PASS, 578 passed (572 + 6 new). Coverage 92.87%.
- Per-module floors: PASS. risk 96.54%, execution 97.90%, stages 96.80%, fees.py 95.49%, sizing.py 100%.
- Revert test: fails as expected.
- bandit -ll: PASS
- pip-audit: PASS
- gitleaks `dir .`: no leaks found
- pre-commit run --all-files: PASS

## Safety-critical?
**Yes.** This is the save path for the kill switch and the paper account. What could go wrong, and what covers it:
- **A save looks successful when it wasn't.** `test_a_file_that_stays_locked_raises_and_keeps_the_old_state` and `test_kill_switch_save_failure_is_not_silent` check that the error is raised and that the kill switch stays on in memory.
- **A retry writes a half file or leaves temporary files.** Every test checks that no `.tmp` file is left; the old content is kept on failure.
- **Real failures get hidden by retries.** `test_other_errors_are_not_retried`.
- **The kill switch is lost to a brief lock.** `test_kill_switch_is_saved_through_a_brief_lock`.
- No limits, fees or stage values changed.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs
- [x] Inputs validated (`attempts` >= 1); no eval/exec/pickle
- [x] Network calls have timeouts and use allowlisted hosts (no network)
- [x] Logs mask sensitive values (n/a)
- [x] New dependencies justified and pip-audit clean (none added)
- [x] bandit and gitleaks clean

## Known limitations / TODOs
- A save blocks for up to about 0.4 s while it retries. That is fine for once-per-bar saves.
- When a save finally fails, the exception reaches the caller. The loop (item 13) must alert on it and stop new entries.

## Commits
- `fix(state): retry a briefly locked state file before failing closed`, the commit that adds this file.

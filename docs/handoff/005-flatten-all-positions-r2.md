# 005 - Flatten every position even if one fails (r2)

## Summary
This round fixes the blocker from Copilot's review of
[005-flatten-all-positions.md](005-flatten-all-positions.md). `close_all`
accepted `attempts=0` or a negative value. The retry loop then never ran, and
the function reported success: it closed nothing, sent no alert, raised no
`FlattenError` and left the kill switch off. It now refuses a value below 1
with a `ValueError` before touching any position. Nothing has been committed
yet, so both rounds go in together.

## Branch
`fix/flatten-all-positions` (unchanged; from `main` at `dddc69a`)

## Review issues addressed
| Copilot finding | Fix |
|---|---|
| `flatten.py:58-69`: `attempts <= 0` makes `close_all` a silent no-op | `close_all` raises `ValueError("attempts must be at least 1")` before the loop. Regression tests cover `attempts=0` and `attempts=-1`, and check that the close callback is never called. |

No production caller passes `attempts`; they all use the default of 3. So
this guards against a future change, not a live bug.

## Files changed in r2 (in addition to the 005 list)
- `trading_bot/execution/flatten.py`: the `attempts < 1` check, with a comment.
- `tests/safety/test_flatten_all_positions.py`: `test_close_all_rejects_non_positive_attempts` (parametrized over 0 and -1), and the `close_all` import.
- `docs/handoff/005-flatten-all-positions-r2.md`: this file.

## How to test
```
pytest -q tests/safety/test_flatten_all_positions.py
pytest -q --cov=trading_bot --cov-report=term-missing --cov-fail-under=77
ruff check . && ruff format --check . && mypy trading_bot
bandit -r trading_bot -ll && pip-audit
```
Regression check: remove the three-line `if attempts < 1` guard from
`flatten.py` and run `pytest -q tests/safety/test_flatten_all_positions.py`.
Expect 2 failed and 10 passed, which is what I saw before adding the guard.
Put the guard back.

The 005 revert test still applies (stash `execution/engine.py` and
`execution/paper.py`: expect 7 failed, the 3 unchanged-behavior tests
passing, and the 2 new attempts tests passing, because `flatten.py` itself
isn't stashed).

## Check results
- ruff check: PASS
- ruff format --check: PASS (80 files)
- mypy trading_bot: PASS (44 files)
- pytest: PASS, 155 passed. Coverage 77.89%.
- bandit -ll: PASS
- pip-audit: PASS
- gitleaks: NOT RUN (not installed locally)

## Safety-critical?
**Yes: SAFETY-CRITICAL CHANGE.** The added check only rejects an invalid
argument. Valid calls behave exactly as in 005, and the 005 safety section
still applies. With the fix, a misconfigured retry count fails loudly
instead of passing as "all positions closed".

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs
- [x] New inputs validated; YAML safe_load; no eval/exec/pickle (attempts validated)
- [x] Network calls have timeouts and use allowlisted hosts (n/a)
- [x] Logs mask sensitive values (n/a)
- [x] New dependencies justified and pip-audit clean (none)
- [ ] bandit and gitleaks clean: bandit is clean; gitleaks was not run locally

## Suggested commits
Unchanged from 005 (two commits). For commit 1, add these to the staged files:
`docs/handoff/005-flatten-all-positions-r2.md`. Use
`Handoff: docs/handoff/005-flatten-all-positions-r2.md` in both bodies.

## Questions for the human
None.

## Copilot review

**Review passed; commits pushed; PR #11 merged.**

The r1 finding is fixed: `close_all` now rejects non-positive retry counts
before attempting any close, and the new regression cases fail if that guard
is removed. No other changed-file issues found.

Checks:
- `ruff check .`: PASS.
- `ruff format --check .`: PASS (81 files already formatted).
- `mypy trading_bot`: PASS (44 source files).
- `pytest -q tests/safety/test_flatten_all_positions.py`: PASS (12 passed).
- `pytest -q --cov=trading_bot --cov-report=term-missing --cov-fail-under=77`:
  PASS (155 passed, 77.89% overall; execution engine 93%, flatten 96%,
  paper 98%).
- Guard revert test: temporarily removed the `attempts < 1` validation;
  expected 2 failed and 10 passed. Restored the guard and all 12 safety tests
  passed.
- 005 source-revert test: stashed `trading_bot/execution/engine.py` and
  `trading_bot/execution/paper.py`; expected 7 failed and 5 passed. Restored
  the stash and all 12 safety tests passed.
- `bandit -r trading_bot -ll`: PASS (no issues).
- `pip-audit`: PASS, no known vulnerabilities; the local project package was
  not found on PyPI and could not be audited.
- `gitleaks detect --no-banner --redact=100`: PASS (30 commits, about 3.03 MB,
  no leaks). A separate scan of all 10 changed files also found no leaks.
- CodeQL CLI 2.27.6 Python `security-and-quality` suite: completed; scanned
  54/54 Python files and 1/1 GitHub Actions files. Five
  `py/ineffectual-statement` results are on ellipsis-only `Protocol` method
  declarations in unchanged `trading_bot/strategies/base.py`,
  `trading_bot/data/base.py`, and `trading_bot/execution/base.py`; none are
  in 005's changed files. Auto-detection emitted a Python runtime warning,
  but database creation and analysis completed.
- GitHub PR checks `checks` and `secrets`: PASS.
- `git diff --check`: PASS.

Findings: none blocking. The five CodeQL results are unrelated protocol
declarations.

Commits:
- `395219cf4f1efc79a784bda035e92b72609eeb6f` — `fix(execution): flatten every position even when one close fails`
- `dc34ec4ac1e4d7ce189cc92a26eb67fb92b0d3d1` — `docs(copilot): keep copilot to review, test and commit`

Implementation PR: [#11](https://github.com/Okkar06/Okkar-Jr-Trading/pull/11) (merged).
Handoff review follow-up: [#12](https://github.com/Okkar06/Okkar-Jr-Trading/pull/12).

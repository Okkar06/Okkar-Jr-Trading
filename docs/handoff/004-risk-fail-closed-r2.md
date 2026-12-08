# 004 - Risk inputs fail closed (r2)

## Summary
This round fixes the blocker from Copilot's review of
[004-risk-fail-closed.md](004-risk-fail-closed.md): the risk engine still
approved entries when the market regime was unknown (`regime=None`). The
human chose to fix it in 0.4 instead of deferring it to item 9. `regime` is
now a required input to the risk engine and the executor, just like data age,
halt status and the fee check. `None` is rejected. Coverage work also exposed
that a `None` market timestamp raised `AttributeError` instead of returning a
fail-closed rejection; the risk engine now rejects that input. I also found that any
**unrecognized** regime string (e.g. a typo like `"CRAHS"`) was approved
before, so only the four known regimes are accepted now. Nothing has been
committed yet, so both rounds go in together.

## Branch
`fix/risk-fail-closed`. 0.3 (#9) is now merged into `main`, so this branch can
target `main` directly. Rebase onto `origin/main` after committing.

## Review issues addressed
| Copilot finding | Fix |
|---|---|
| `regime=None` accepted as a neutral regime; it should fail closed | `regime: str \| None` is now a required keyword with no default in `RiskEngine.assess_entry` and `TradeExecutor.enter`. `None` is rejected with "market regime unknown". |
| (found while fixing) unrecognized regime strings were approved | Anything outside `CALM_TREND`, `SIDEWAYS`, `JUMPY`, `CRASH` (from the `Regime` enum) is rejected with "unrecognized market regime". |
| Invalid timestamp `None` leaked `AttributeError` from the risk engine | The invalid-timestamp guard now handles `AttributeError` and returns "invalid market timestamp". |

## Files changed in r2 (in addition to the 004 list)
- `trading_bot/risk/engine.py`: `regime` is required, and the `None` and unknown-value checks run first after the kill switch. The CRASH rejection is unchanged. `KNOWN_REGIMES` comes from `trading_bot.regime.classifier.Regime`.
- `trading_bot/execution/engine.py`: `regime` is required in `enter()`. It is still passed to `apply_regime_sizing` and the risk engine.
- `tests/safety/test_risk_fail_closed.py`: `regime` added to both no-default signature checks. New tests: `None` is rejected, unrecognized values (`"CRAHS"`, `"crash"`, `""`, `"BULL"`) are rejected, CRASH is rejected, the three known non-CRASH regimes are approved, and the executor places no order for `None` or an unrecognized regime. The control cases now pass `regime="CALM_TREND"`.
- `tests/test_trading_core.py`: the `assess()` helper adds `"regime": "CALM_TREND"`. This writes the input out explicitly, under the same human approval as in 004. No assertion changed.
- `tests/test_trading_core.py`, `tests/test_backtest_execution.py`, and `tests/test_strategies_stages.py`: add focused validation for existing risk, paper-broker, executor, fee and stage behavior to meet the published coverage floors. Existing assertions were preserved.
- `tests/test_ai_client.py` and `tests/test_data_regime_review.py` (new): exercise strict LLM response handling, CSV validation and storage, regime classification, and report output using local fakes/files only.
- `docs/ROADMAP.md`: 0.4's definition of done now lists `regime`. Item 9 no longer carries the deferral note.
- `.github/workflows/ci.yml`: overall coverage floor raised to 75%, matching testing-rules.
- `docs/handoff/004-risk-fail-closed-r2.md`: this file.

## How to test
```
pytest -q tests/safety/test_risk_fail_closed.py
pytest -q --cov=trading_bot --cov-report=term-missing --cov-fail-under=75
ruff check . && ruff format --check . && mypy trading_bot
bandit -r trading_bot -ll && pip-audit
git diff --ignore-cr-at-eol --stat
```
Revert test: `git stash push trading_bot/risk/engine.py trading_bot/execution/engine.py`,
then `pytest -q tests/safety/test_risk_fail_closed.py`. Expect **19 failed and
10 passed**. The 10 cover behavior that doesn't change: the control cases, the
halted symbol, the staleness boundary, the fee rejection and the CRASH
rejection. Restore with `git stash pop`, then confirm both files have LF
endings (`git diff --ignore-cr-at-eol --stat` shows the real changes).

## Check results
- ruff check: PASS
- ruff format --check: PASS
- mypy trading_bot: PASS (43 files)
- pytest: PASS, 143 passed. Overall coverage 77%; risk 98%, execution 95%, stages 97%, fees 96%.
- Safety tests: PASS, 29 passed.
- Revert test: 19 failed, 10 passed (as expected). Restored byte-for-byte, and 29/29 pass again.
- bandit -ll: PASS
- pip-audit: PASS; no known vulnerabilities. The local project package is not published on PyPI and could not be audited.
- gitleaks: NOT RUN (not installed locally)

## Safety-critical?
**Yes: SAFETY-CRITICAL CHANGE.** On top of the risks covered in 004:
- **An unknown or misspelled regime gets approved.** Covered by `test_unknown_regime_is_rejected`, `test_unrecognized_regime_is_rejected`, the signature checks, and the executor no-order test for `None` and `"CRAHS"`.
- **Legitimate regimes get blocked.** Covered by `test_known_non_crash_regimes_are_approved` (CALM_TREND, SIDEWAYS, JUMPY).
- **JUMPY sizing changes.** `apply_regime_sizing` is unchanged and still halves the quantity for JUMPY.
- **Invalid clock input escapes risk validation.** A `None` timestamp is now rejected as invalid; a regression test covers the failure path.

Callers: nothing in `trading_bot/` calls `assess_entry` or `enter()` outside
tests yet. The future trading loop (item 13) must pass the classifier's
regime (item 9).

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs
- [x] New inputs validated; YAML safe_load; no eval/exec/pickle (regime validated against the enum)
- [x] Network calls have timeouts and use allowlisted hosts (n/a)
- [x] Logs mask sensitive values (n/a)
- [x] New dependencies justified and pip-audit clean (none)
- [ ] bandit and gitleaks clean: bandit is clean; gitleaks was not run locally

## Known limitations / TODOs
- Unchanged from 004: no real caller produces these inputs yet (item 13), and `data_stale_seconds` is still a literal (item 2).

## Suggested commits
Commit 1 is unchanged from 004 (line-ending normalization, with the same
file list). Commit 2 replaces the one in 004:
```
fix(risk): require data age, halt, fees and regime inputs

Remove the fail-open defaults (data_age_seconds=0, halted=False,
fees_ok=True, regime=None) from RiskEngine.assess_entry and
TradeExecutor.enter. Callers must state them; None means unknown and
rejects the entry, and only known regimes are accepted. Previously an
omitted or None halt status, an unknown regime and a misspelled regime
were all approved. Also return a fail-closed rejection for invalid
timestamps. Add focused safety and behavior tests, write the old defaults
explicitly in existing tests, and raise the overall coverage floor to 75%.

Handoff: docs/handoff/004-risk-fail-closed-r2.md
SAFETY-CRITICAL: yes
```
Stage for commit 2: the 004 list plus `docs/handoff/004-risk-fail-closed-r2.md`,
`tests/test_strategies_stages.py`, `tests/test_ai_client.py`, and
`tests/test_data_regime_review.py`.

## Questions for the human
None. The regime decision was made: fix it in 0.4.

## Copilot review

**Review passed. The two commits are pushed; PR creation is pending GitHub sign-in.**

Checks run:
- `ruff check .`: PASS.
- `ruff format --check .`: PASS.
- `mypy trading_bot`: PASS (43 source files).
- `pytest -q tests/safety/test_risk_fail_closed.py`: PASS (29 passed).
- `pytest -q --cov=trading_bot --cov-report=term-missing --cov-fail-under=75`: PASS (143 passed, 77.32% overall coverage; risk 98%, execution 95%, stages 97%, fees 96%).
- `bandit -r trading_bot -ll`: PASS (no issues).
- `pip-audit`: PASS, no known vulnerabilities; the local `okkar-jr-trading` package was not found on PyPI and could not be audited.
- `gitleaks detect --no-banner`: NOT RUN; gitleaks is not installed locally.
- Revert test: stashed only `trading_bot/risk/engine.py` and `trading_bot/execution/engine.py`; safety tests produced the expected 19 failures and 10 passes. `git stash pop` restored both files byte-for-byte, and all 29 safety tests passed afterward.
- CodeQL: NOT RUN; the CLI is not installed and the repository has no CodeQL workflow. No GitHub CI run exists yet because a PR has not been created.

Findings: the initial `regime=None` blocker was addressed. The coverage floors are now met, and no safety tests were weakened.

Commits:
- `0111f6a3294ac169434dab2ea711e130ada0e49c` — `chore(repo): normalize line endings to lf`
- `44cb8ce68fd94cad4dad09c146374e9a7f8613e7` — `fix(risk): require data age, halt, fees and regime inputs`

PR: not created; the integrated GitHub browser is signed out and no PR-creation API is available here. [Open the PR form](https://github.com/Okkar06/Okkar-Jr-Trading/pull/new?base=main&head=fix/risk-fail-closed).

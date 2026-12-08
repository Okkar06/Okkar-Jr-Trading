# 004 - Risk inputs fail closed

## Summary
The risk engine used to assume safe answers for three inputs when a caller
left them out: "data is fresh", "not halted" and "fees are fine". Anyone who
forgot one got an approved order. These inputs are now required. Leaving one
out is an error, and passing `None` (unknown) rejects the trade. While writing
the tests I also found that `halted=None` was **approved** before, because
`None` counts as false. This branch also normalizes line endings: nine files
had been committed with Windows line endings by my 0.1 edits.

## Branch
`fix/risk-fail-closed`, **stacked on `fix/calendar-early-close`** (0.3,
`abef640`, not merged yet). Merge 0.3 first. GitHub then shows only this
branch's changes, or retarget the PR to `main` after 0.3 lands.

## Files changed
Commit 1, line endings only (no content change; `git diff --ignore-cr-at-eol` shows nothing for these):
- `.gitattributes` (new): `* text=auto eol=lf`, so git always stores LF.
- `.pre-commit-config.yaml`: adds a `mixed-line-ending --fix=lf` hook.
- CRLF → LF in `trading_bot/ai/client.py`, `execution/base.py`, `execution/engine.py`, `execution/paper.py`, `execution/tiger.py`, `fees.py`, `risk/engine.py`, `stages/ledger.py`, `stages/promotion.py`. My 0.1 edit script wrote these with Windows line endings.

Commit 2, the 0.4 change (20 lines of real diff):
- `trading_bot/risk/engine.py`: in `assess_entry`, `data_age_seconds: float | None`, `halted: bool | None` and `fees_ok: bool` are now **required keyword arguments with no default**. `None` age → rejected with "market data age unknown". `None` halt status → rejected with "halt status unknown". Both checks run before any other input checks. Order of the existing checks, the 60 s staleness limit and its boundary are unchanged.
- `trading_bot/execution/engine.py`: in `TradeExecutor.enter`, `data_age_seconds` and `halted` are required, and `None` is allowed and passed through to the risk engine, which rejects it. `fees_ok` was already computed and passed by the executor.
- `tests/safety/test_risk_fail_closed.py` (new): 16 tests (see "Safety-critical?").
- `tests/test_trading_core.py`: the `assess()` helper now passes `data_age_seconds=0.0, halted=False, fees_ok=True`, which are exactly the old defaults. No assertion changed. **Approved by the human.**
- `tests/test_backtest_execution.py`: both `executor.enter(...)` calls now pass `data_age_seconds=0, halted=False`, the old defaults. They still reject for their original reasons (outside market hours; CRASH regime), not because an input is unknown. No assertion changed. **Approved by the human.**
- `.github/workflows/ci.yml`: coverage floor raised from 60 to 61 (now 61.60%).
- `docs/ROADMAP.md`: 0.4 → in review. Item 9 now records that an unknown regime (`regime=None`) must fail closed. That was deferred from 0.4, with the human's approval, because it would block all entries until the regime classifier is wired in.

## Why
ROADMAP item 0.4, AUDIT S1 item 4. Plan approved by the human with the
recommended options: include `fees_ok`, defer `regime=None` to item 9, and
add explicit arguments to the existing tests.

## How to test
```
pytest -q tests/safety/test_risk_fail_closed.py
pytest -q --cov=trading_bot --cov-report=term-missing --cov-fail-under=61
ruff check . && ruff format --check . && mypy trading_bot
bandit -r trading_bot -ll && pip-audit
git diff --ignore-cr-at-eol --stat main...    # real changes only, without line endings
```
Revert test: `git stash push trading_bot/risk/engine.py trading_bot/execution/engine.py`,
then `pytest -q tests/safety/test_risk_fail_closed.py`. Expect 10 failed and 6
passed. The 6 cover behavior that doesn't change: the control cases, the
halted symbol, the staleness boundary and the fee rejection. Restore with
`git stash pop`.

## Check results
- ruff check: PASS
- ruff format --check: PASS (73 files)
- mypy trading_bot: PASS (43 files, strict flags on risk/execution)
- pytest: PASS, 70 passed (54 + 16 new). Coverage 61.60% (was 60.21%). risk/engine 79%, execution/engine 52%.
- bandit -ll: PASS
- pip-audit: PASS
- gitleaks: NOT RUN (not installed locally)

## Safety-critical?
**Yes: SAFETY-CRITICAL CHANGE.** What could go wrong, and what covers it:
- **A future change re-adds a convenient default (e.g. `halted=False`).** `test_assess_entry_has_no_default_for_fail_closed_inputs` and `test_executor_enter_has_no_default_for_fail_closed_inputs` check the signatures and fail if that happens. `test_omitting_data_age_cannot_approve` shows that leaving the input out is a `TypeError`, not an approval.
- **Unknown inputs get approved.** `test_unknown_data_age_is_rejected` and `test_unknown_halt_status_is_rejected` cover this. At the executor level, `test_executor_places_no_order_when_inputs_unknown_or_halted` checks that no order is placed, no position exists and the trade count doesn't change.
- **Valid trades get blocked by mistake.** `test_control_case_is_approved` and `test_executor_control_case_places_an_order` show that a fully specified, fresh, unhalted entry is still approved and filled.
- **The staleness rule shifts.** `test_staleness_boundary_is_unchanged` checks that 60.0 s is approved and 60.1 s is rejected.

No safety test was weakened. The two existing test files only had today's
defaults written out explicitly, and their rejections still come from their
original reasons. No risk limit or default value changed.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs
- [x] New inputs validated; YAML safe_load; no eval/exec/pickle (unknown inputs now rejected)
- [x] Network calls have timeouts and use allowlisted hosts (n/a)
- [x] Logs mask sensitive values (n/a)
- [x] New dependencies justified and pip-audit clean (none added)
- [ ] bandit and gitleaks clean: bandit is clean; gitleaks was not run locally

## Design plan
Not applicable.

## Known limitations / TODOs
- `regime=None` and unrecognized regime strings are rejected by the r2 changes; see docs/handoff/004-risk-fail-closed-r2.md.
- No real caller produces `data_age_seconds` or `halted` yet. The trading loop (item 13) must get them from the data feed and broker, never hard-code fresh values.
- `data_stale_seconds` still defaults to 60 in code, duplicating `risk_limits.yaml`. Wiring the config in is item 2.

## Suggested commits
1.
```
chore(repo): normalize line endings to lf

Add .gitattributes (text=auto eol=lf) and a mixed-line-ending pre-commit
hook, and convert nine files that were committed with CRLF endings. No
content change (git diff --ignore-cr-at-eol is empty for them).

Handoff: docs/handoff/004-risk-fail-closed.md
```
Stage: `.gitattributes`, `.pre-commit-config.yaml`, `trading_bot/ai/client.py`,
`trading_bot/execution/base.py`, `trading_bot/execution/paper.py`,
`trading_bot/execution/tiger.py`, `trading_bot/fees.py`,
`trading_bot/stages/ledger.py`, `trading_bot/stages/promotion.py`. Then run
`git add --renormalize .`. `risk/engine.py` and `execution/engine.py` also
change line endings, but they carry the real change too, so they go in
commit 2.

2.
```
Superseded by the updated commit 2 in
docs/handoff/004-risk-fail-closed-r2.md, which also requires a known regime
and raises overall coverage to 75%.
```

## Questions for the human
1. Next is **0.5** (flatten every symbol even if one fails). It's a SAFETY item; I'll bring a plan first.

## Copilot review

### Initial review (superseded by r2)

**BLOCKED — no commit or PR.**

Checks run:
- `ruff check .`: PASS.
- `ruff format --check .`: PASS (74 files).
- `mypy trading_bot`: PASS (43 source files).
- `pytest -q tests/safety/test_risk_fail_closed.py`: PASS (16 passed).
- `pytest -q --cov=trading_bot --cov-report=term-missing --cov-fail-under=61`: PASS (70 passed, 61.60% coverage).
- `bandit -r trading_bot -ll`: PASS (no issues).
- `pip-audit`: PASS, no known vulnerabilities; the local `okkar-jr-trading` package was not found on PyPI and could not be audited.
- `gitleaks detect --no-banner`: NOT RUN; gitleaks is not installed locally.
- Revert test: stashed only `trading_bot/risk/engine.py` and `trading_bot/execution/engine.py`; safety tests produced the expected 10 failures and 6 passes. `git stash pop` restored both files byte-for-byte.

Finding:
- **Safety blocker:** `regime=None` remains accepted as a neutral regime (`RiskEngine.assess_entry` only rejects `"CRASH"`), and this handoff/ROADMAP defer rejecting it to item 9. The trading-safety rules say unknown inputs, including missing data age or halt status, must fail closed. A missing regime is also an unknown risk input; with otherwise valid inputs, it can currently proceed to an order. This conflicts with that rule, even though the handoff says the deferral was approved. Require the entry to reject `regime=None` now, or resolve the governing safety rule before this item can be approved.

No safety tests were weakened. No commit was made.

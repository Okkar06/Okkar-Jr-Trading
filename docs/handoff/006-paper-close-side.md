# 006 - PaperBroker checks the close side

## Summary
`PaperBroker.submit_market_order` checked that a closing order had a position
and wasn't too large, but never checked its direction. A `cover` on a long
position took money out of cash (as if buying) while shrinking the long. A
`sell` on a short did the reverse. Either one left cash, P&L and equity wrong.
The audit reproduced it: closing a $10 long with `cover` left cash at 980
instead of 1000. The broker now refuses a mismatched side before anything
changes. Today's callers (the executor and `close_all`) already pick the
correct side, so this hardens the last line of defense.

## Branch
`fix/paper-close-side`, **stacked on `fix/flatten-all-positions`** (0.5,
`dc34ec4`, pushed but not merged yet). Merge 0.5 first, or retarget this PR
to `main` after it lands.

## Files changed
- `trading_bot/execution/paper.py`: in `submit_market_order`, after the existing "exceeds position" check and before any state change, `sell` on a short raises `ValueError("sell only closes a long position")` and `cover` on a long raises `ValueError("cover only closes a short position")`. Six lines added. Unchanged: fills, slippage, fees, P&L math, partial closes and every correct-side close.
- `tests/safety/test_paper_close_side.py` (new): 5 tests (see "Safety-critical?").
- `docs/AUDIT.md`: records the float-rounding issue in partial closes, which the human deferred to item 6.
- `docs/ROADMAP.md`: 0.6 → in review. Item 6's definition of done now includes the float-rounding fix.

## Why
ROADMAP item 0.6, AUDIT S2 item 16. Plan approved by the human with option
(a): defer the float tolerance to item 6.

## How to test
```
pytest -q tests/safety/test_paper_close_side.py
pytest -q --cov=trading_bot --cov-report=term-missing --cov-fail-under=77
ruff check . && ruff format --check . && mypy trading_bot
bandit -r trading_bot -ll && pip-audit
```
Revert test: `git stash push trading_bot/execution/paper.py`, then
`pytest -q tests/safety/test_paper_close_side.py`. Expect **3 failed and 2
passed**. The 2 are the correct-side round trips, which don't change. Restore
with `git stash pop`.

## Check results
- ruff check: PASS
- ruff format --check: PASS (82 files)
- mypy trading_bot: PASS (44 files)
- pytest: PASS, 160 passed (155 + 5 new). Coverage 78.00%. The ratchet stays at 77 to leave a small margin.
- Revert test: 3 failed, 2 passed (as expected).
- bandit -ll: PASS
- pip-audit: PASS
- gitleaks: NOT RUN (not installed locally)

## Safety-critical?
**Yes: SAFETY-CRITICAL CHANGE** (execution/, P&L accounting). What could go
wrong, and what covers it:
- **A mismatched close corrupts cash and P&L.** Covered by `test_cover_cannot_close_a_long_position` and `test_sell_cannot_close_a_short_position`. Both check that cash, positions, realized and daily P&L, total fees, closed-trade count and last prices are **exactly unchanged** after the refused order.
- **Correct closes break.** Covered by `test_sell_closes_a_long_with_correct_cash` and `test_cover_closes_a_short_with_correct_cash`, with exact cash and net-of-fee P&L. The existing PaperBroker and flatten tests also still pass.
- **A partial position can be closed with the wrong side.** Covered by `test_partial_close_on_the_correct_side_still_works`.

No existing test was changed. No risk limits, fees or stage rules changed.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs
- [x] New inputs validated; YAML safe_load; no eval/exec/pickle (order side validated against position)
- [x] Network calls have timeouts and use allowlisted hosts (n/a)
- [x] Logs mask sensitive values (n/a)
- [x] New dependencies justified and pip-audit clean (none)
- [ ] bandit and gitleaks clean: bandit is clean; gitleaks was not run locally

## Design plan
Not applicable.

## Known limitations / TODOs
- Float rounding in partial closes, deferred to item 6 (see AUDIT "Found later" 0.6).
- `cover` is still allowed when cash is short. That's deliberate: it reduces risk, and refusing it would strand the short. Cash checks for shorts belong to the margin work (item 20).

## Suggested commits
1.
```
fix(execution): reject close orders on the wrong side of a position

PaperBroker now refuses "cover" on a long and "sell" on a short before
touching cash, positions or P&L; previously a mismatched close moved cash
the wrong way. Add red-line tests and record the deferred float-rounding
issue in the audit.

Handoff: docs/handoff/006-paper-close-side.md
SAFETY-CRITICAL: yes
```
Stage: `trading_bot/execution/paper.py`, `tests/safety/test_paper_close_side.py`,
`docs/AUDIT.md`, `docs/ROADMAP.md`, `docs/handoff/006-paper-close-side.md`.

## Questions for the human
1. Next is **0.7**: strategy names must be safe file names (the path traversal from the audit), and an approved strategy loses its approval if its content changes without a version bump. It touches the strategy lifecycle, so I'll bring a plan first.

## Copilot review

**PASS — no blocking safety or security findings.**

Review confirmed that mismatched close sides are rejected before state changes,
correct-side close behavior is unchanged, and no existing safety test was
modified, skipped, or weakened.

Checks:
- Focused safety tests: PASS, 5 passed.
- Revert test: PASS, 3 failed and 2 passed as expected; restored `paper.py`,
  then reran the focused tests: 5 passed.
- Ruff check: PASS.
- Ruff format: PASS, 83 files.
- mypy: PASS, 44 source files.
- Full suite: PASS, 160 passed; 78% overall coverage.
- Bandit: PASS, no issues.
- pip-audit: PASS, no known vulnerabilities; the local project package is
  unpublished and could not be audited from PyPI.
- Gitleaks: PASS, 35 commits scanned; no leaks.
- CodeQL: completed, 55/55 Python files and 1/1 GitHub Actions file scanned.
  Five `py/ineffectual-statement` findings are unchanged `Protocol` ellipses
  in `trading_bot/execution/base.py`, `trading_bot/data/base.py`, and
  `trading_bot/strategies/base.py`; none are in the changed files. Runtime
  detection emitted a non-fatal warning.
- GitHub PR checks `checks` and `secrets`: PASS.
- `git diff --check`: PASS.

Findings: none blocking. Non-blocking documentation note: ROADMAP still marks
0.5 as `in review` even though PR #11 is merged; the branch note above also
predates that merge. I left both outside this review section unchanged.

Commits:
- `2821384fa246ae201ff9d66fc3a5a60da96f4bff` — `fix(execution): reject close orders on the wrong side of a position`
- `34b8f1aa2809792542d0cb1f9f2c3bf800afb587` — `docs(handoff): reflect merged 005 review PR`

Implementation PR: [#13](https://github.com/Okkar06/Okkar-Jr-Trading/pull/13) (merged).
Handoff review follow-up: [#14](https://github.com/Okkar06/Okkar-Jr-Trading/pull/14).

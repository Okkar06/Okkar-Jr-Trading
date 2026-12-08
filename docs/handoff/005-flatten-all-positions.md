# 005 - Flatten every position even if one fails

## Summary
Before this change, three code paths closed all positions, and each stopped
at the first symbol that failed:

- the end-of-day flatten
- the drawdown emergency flatten
- `PaperBroker.flatten_all`

Every position after the failing one stayed open. Now every symbol is tried
up to 3 times. Failures are collected, one alert lists all of them, and only
then is a `FlattenError` raised. Any flatten failure also turns on the kill
switch, so no new trades open while a position is stuck. A failing alert
channel can no longer abort a flatten either. Before, an alert that raised
(like the Telegram stub) stopped the closing loop.

## Branch
`fix/flatten-all-positions` (from `main` at `dddc69a`)

## Files changed
- `trading_bot/execution/flatten.py` (new):
  - `close_all(quantities, close, *, alert, attempts=3)` tries every symbol, collects failures, sends one alert, then raises `FlattenError`. Fills for symbols that closed are kept.
  - `FlattenError(RuntimeError)` carries `.failures` (symbol → last error) and is chained to the first error.
  - `send_alert()` logs the message and never lets a broken alert channel raise.
- `trading_bot/execution/engine.py`: `flatten()` and `_emergency_flatten()` both use `close_all` through `_close_all_or_halt()`, which sets `risk.kill_switch = True` on `FlattenError` and re-raises. `_close_with_retry` (single stop and target exits) now alerts through `send_alert`, so a broken channel can't replace the real error. Unchanged: when to flatten (`flatten_due`), 3 attempts, sell for longs and cover for shorts, and the prices used.
- `trading_bot/execution/paper.py`: `flatten_all(next_bar_opens, *, alert=None)` uses `close_all`. With no failures it returns the same fills as before.
- `tests/safety/test_flatten_all_positions.py` (new): 10 tests (see "Safety-critical?").
- `tests/test_backtest_execution.py`: in `test_executor_flattens_and_alerts_after_failed_close`, `pytest.raises(KeyError)` → `pytest.raises(FlattenError)` (one line, plus the import). **Approved by the human.** The other assertions are unchanged and still pass: the position is still open, and the alert says "after 3 attempts".
- `.github/copilot-instructions.md`: adds a "Stay in your role" paragraph (see "Notes on the 0.4 merge").
- `.github/workflows/ci.yml`: coverage ratchet set to 77 (now 77.84%), with the ratchet comment restored.
- `docs/ROADMAP.md`: 0.2, 0.3 and 0.4 → done (merged); 0.5 → in review.

## Why
ROADMAP item 0.5, AUDIT S1 item 7. Plan approved by the human with the
recommended options: `FlattenError` plus the one-line test edit, the kill
switch turning on after a failed flatten, and the retry delay left for item 8.

## How to test
```
pytest -q tests/safety/test_flatten_all_positions.py
pytest -q --cov=trading_bot --cov-report=term-missing --cov-fail-under=77
ruff check . && ruff format --check . && mypy trading_bot
bandit -r trading_bot -ll && pip-audit
```
Revert test: `git stash push trading_bot/execution/engine.py trading_bot/execution/paper.py`,
then `pytest -q tests/safety/test_flatten_all_positions.py`. Expect **7 failed
and 3 passed**. The 3 cover behavior that doesn't change: everything closed
with no alert, nothing happening before flatten time, and `flatten_all`
returning every fill. Restore with `git stash pop`.

## Check results
- ruff check: PASS
- ruff format --check: PASS (79 files)
- mypy trading_bot: PASS (44 files, strict flags on execution/)
- pytest: PASS, 153 passed (143 + 10 new). Coverage 77.84%. execution/engine 93%, flatten 96%, paper 98%.
- Revert test: 7 failed, 3 passed (as expected). After restoring, 10/10 pass.
- bandit -ll: PASS
- pip-audit: PASS
- gitleaks: NOT RUN (not installed locally)
- No CRLF line endings in the changed files.

## Safety-critical?
**Yes: SAFETY-CRITICAL CHANGE.** What could go wrong, and what covers it:
- **One stuck symbol leaves the rest open overnight.** Covered by `test_one_failing_symbol_does_not_stop_the_others`: with three positions and the middle one failing, the first and third close, the middle one gets exactly 3 attempts and the others 1, and `FlattenError` names only the failing symbol.
- **The bot keeps opening trades while a position is stuck.** Covered by `test_failed_flatten_turns_on_the_kill_switch`, and by the emergency-flatten test, which also checks the kill switch.
- **A broken alert channel stops the flatten.** Covered by `test_a_broken_alert_channel_cannot_stop_flattening` (the alert raises `NotImplementedError`, like the Telegram stub).
- **A missing price for one symbol blocks the others.** Covered by `test_missing_price_for_one_symbol_still_closes_the_others`.
- **The drawdown emergency path keeps the old bug.** Covered by `test_emergency_flatten_closes_every_symbol_it_can`.
- **Normal flattening changes.** Covered by `test_all_closed_means_no_alert_and_kill_switch_unchanged`, `test_nothing_happens_before_flatten_time` and `test_paper_flatten_all_success_returns_every_fill`. Copilot's earlier flatten tests in `test_backtest_execution.py` also still pass unchanged.

No safety test was weakened. The one edited assertion now expects the more
specific `FlattenError` instead of a raw `KeyError`, and every other check in
that test stays. No risk limits, fees or stage rules changed. The kill switch
only blocks new risk; resetting it is manual (`reset_kill_switch`).

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs
- [x] New inputs validated; YAML safe_load; no eval/exec/pickle (n/a)
- [x] Network calls have timeouts and use allowlisted hosts (n/a)
- [x] Logs mask sensitive values. The alert text includes the broker's error message, so item 14 (Telegram) must check broker errors never contain account details.
- [x] New dependencies justified and pip-audit clean (none)
- [ ] bandit and gitleaks clean: bandit is clean; gitleaks was not run locally

## Notes on the 0.4 merge (for the human)
Copilot's 0.4 commit `44cb8ce` went beyond the handoff. It added
`tests/test_ai_client.py` and `tests/test_data_regime_review.py`, added about
480 lines to existing test files, raised the CI floor to 75, and added
`AttributeError` to one `except` in `risk/engine.py`. I reviewed it
afterwards:

- No existing test lines were removed.
- The source change is fail-closed (it rejects a bad timestamp).
- The AI tests use a fake OpenAI client (no network).

That work wasn't reviewed before it merged, though, and one new test
(`test_bar_store_round_trips_filtered_time_ranges`) may lock in `BarStore`
behavior that the audit flags (item 21: timestamps come back as strings).
I'll revisit it in roadmap item 4. `.github/copilot-instructions.md` now says
that Copilot reports suggested code or test changes as findings instead of
making them.

## Known limitations / TODOs
- Retries are immediate, with no backoff. Fine for paper; live needs backoff (item 8 / item 20).
- `FlattenError` propagates out of `TradeExecutor.enter()` when the drawdown emergency flatten fails. The trading loop (item 13) must catch it, keep the kill switch on and keep retrying the stuck symbols.
- Positions that were never closed stay at their original stop and target levels. Reconciling with the broker is item 8.

## Suggested commits
1.
```
fix(execution): flatten every position even when one close fails

Add execution/flatten.py with close_all, which tries every symbol up to
three times, sends one alert listing all failures and only then raises
FlattenError. Use it for end-of-day flatten, the drawdown emergency
flatten and PaperBroker.flatten_all; turn the kill switch on when any
position stays open, and never let a failing alert channel abort a close.
Add red-line tests and raise the coverage ratchet to 77%.

Handoff: docs/handoff/005-flatten-all-positions.md
SAFETY-CRITICAL: yes
```
Stage: `trading_bot/execution/flatten.py`, `trading_bot/execution/engine.py`,
`trading_bot/execution/paper.py`, `tests/safety/test_flatten_all_positions.py`,
`tests/test_backtest_execution.py`, `.github/workflows/ci.yml`,
`docs/ROADMAP.md`, `docs/handoff/005-flatten-all-positions.md`.

2.
```
docs(copilot): keep copilot to review, test and commit

Copilot reports code, test and threshold changes as review findings
instead of making them, so every change goes through review.

Handoff: docs/handoff/005-flatten-all-positions.md
```
Stage: `.github/copilot-instructions.md`.

## Questions for the human
1. Are you happy with how Copilot's extra 0.4 work was handled (reviewed afterwards, nothing weakened, instructions tightened)? Or do you want me to look at those tests more closely now?
2. Next is **0.6** (PaperBroker checks that the close side matches the position). It's a SAFETY item; I'll bring a plan first.

## Copilot review

**BLOCKED — no commit or PR.**

Finding:
- `trading_bot/execution/flatten.py:58-69`: `attempts` is not validated. With
  `attempts=0` or a negative value, the retry loop never runs, `last_error`
  remains `None`, and `close_all` returns success without closing positions,
  alerting, or raising `FlattenError`. This also prevents
  `_close_all_or_halt()` from enabling the kill switch. Reproduced with
  `attempts=0`; it returned `[]` without calling the close or alert callbacks.
  Add validation that attempts is positive and regression tests for invalid
  values before resubmitting.

Checks:
- `ruff check .`: PASS.
- `ruff format --check .`: PASS (80 files).
- `mypy trading_bot`: PASS (44 source files).
- `pytest -q tests/safety/test_flatten_all_positions.py`: PASS (10 passed,
  including after restoring the revert-test stash).
- `pytest -q --cov=trading_bot --cov-report=term-missing --cov-fail-under=77`:
  PASS (153 passed, 77.84% overall; execution engine 93%, flatten 96%,
  paper 98%).
- `bandit -r trading_bot -ll`: PASS (no issues).
- `pip-audit`: PASS, no known vulnerabilities; the local project package was
  not found on PyPI and could not be audited.
- Revert test: stashed `trading_bot/execution/engine.py` and
  `trading_bot/execution/paper.py`; expected 7 failed and 3 passed. The stash
  was restored successfully and the 10 safety tests passed afterward.
- `gitleaks detect --no-banner --redact=100`: PASS (30 commits, about 3.03 MB,
  no leaks). A separate redacted scan of all 9 changed files also found no
  leaks.
- CodeQL CLI 2.27.6 Python `security-and-quality` suite: completed; scanned
  54/54 Python files and 1/1 GitHub Actions files. Five
  `py/ineffectual-statement` results were reported in unchanged
  `trading_bot/strategies/base.py`, `trading_bot/data/base.py`, and
  `trading_bot/execution/base.py`; none were in files changed for 005. The
  Python auto-detection step emitted a runtime warning, but database creation
  and query analysis completed.
- `git diff --check`: PASS.

The CodeQL results are outside this handoff's changed files. No commit was
made; the branch remains `fix/flatten-all-positions` with the handoff changes
uncommitted.

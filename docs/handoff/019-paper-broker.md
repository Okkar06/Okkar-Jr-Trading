# 019 - SAFETY-CRITICAL CHANGE: paper broker exits, ledger, state (ROADMAP 8)

Plan approved by the human on 2026-12-09 ("approved"), before any code.

## Summary
- **One exit rule for paper and backtest** (`trading_bot/execution/exits.py`). Before, the two closed trades differently: paper checked the target first and exited at the next bar's open; the backtest checked the stop first but filled at the stop even after a gap. Now both call the same functions:
  - a bar that **opens past the stop** fills at the open, not at the stop;
  - a bar that **opens past the target** fills at the open (a resting limit fills at the first price that reaches it);
  - a bar that **touches both** exits at the stop;
  - otherwise a touched level fills at its price, and slippage always hurts;
  - the **trailing stop moves after** the bar's exit check, using that bar's high (long) or low (short). The backtester used to move it first, which assumed the high came before the low.
- **Auto-ratcheting trailing stops in paper.** `ApprovedOrder` has a new signed field, `trailing_distance`, so it can't be changed after approval; it must be finite, positive and on an entry. The broker sets the trailing stop at fill time, `TradeExecutor.manage_bar` ratchets it after each bar, and it only ever moves toward profit. `TradeExecutor.enter(trailing_distance=...)` passes it through `RiskEngine.approve_entry`.
- **`manage_bar(symbol, bar)`** now needs a full OHLC bar. A malformed bar raises `ValueError`: nothing is guessed, and the position stays open. The `next_bar_open` argument is gone because stops and targets fill inside the bar, as a resting order would.
- **Decimal ledger.** Cash, realized P&L, total fees and today's P&L are `Decimal`. `cash`, `realized_pnl`, `total_fees` and `daily_pnl` stay float views, so sizing and the risk engine are unchanged. `ledger()` returns the exact values. Each fill price is recorded as a float, and the ledger uses that float's exact decimal, so cash and P&L always agree.
- **Client order ids.** Every fill returns `client_order_id = "okj-" + decision_id`. Executing the same `ApprovedOrder` twice is still refused.
- **Persisted paper account and startup reconciliation** (`trading_bot/execution/paper_state.py`). The ledger (as exact decimal strings) and positions are written atomically to `data/paper_state.json` (gitignored) after every change. `open_paper_broker(store, risk, ...)` restores the file and checks it against the risk state. Any problem turns the kill switch on, with the reason; it is persisted, and only the human resets it. The problems are:
  - the file is corrupt or invalid (strict schema: exact keys, finite positive prices, non-negative cash and fees, version 1). The broker then starts empty, and **the file is never overwritten**;
  - the file is missing although the risk state has history;
  - the file exists but the risk state is fresh (risk state lost);
  - the file has short positions while shorts are disabled.

  Exits still work after a failed reconciliation, so restored positions can be closed. After a clean start the starting equity is recorded at once, so a crash before the first trade doesn't look like a lost risk state.
- The atomic write moved to `trading_bot/atomic_file.py`, shared by the risk state and the paper state (a refactor; same behaviour).

## Branch
`feat/paper-broker`, stacked on `feat/data-layer` (item 4) → `feat/clock-calendar` → ….

## Files changed
- New: `trading_bot/execution/exits.py`, `trading_bot/execution/paper_state.py`, `trading_bot/atomic_file.py`.
- `trading_bot/execution/paper.py`: Decimal ledger, `client_order_id`, `to_decimal`, `Position.trailing_distance`, `Position.direction`, `Position.active_stop()`, `restore`, `attach_store`; `set_trailing_stop` validates input. This also fixes an old bug: a trailing stop of 0 counted as "unset".
- `trading_bot/execution/engine.py`: `manage_bar` uses the shared rule, and `enter` takes `trailing_distance`. Exit reasons (`stop`, `target`, `... (gap at open)`) go to the approved exit order.
- `trading_bot/backtest/engine.py`: the shared rule, and each trade gets an `exit_reason` (`stop`, `target`, `... (gap at open)`, `flatten`, `session end`, `data end`).
- `trading_bot/risk/approval.py` and `trading_bot/risk/engine.py`: the signed `trailing_distance`.
- `trading_bot/risk/state.py`: uses `atomic_write_text`.
- Tests:
  - new: `tests/safety/test_paper_exits.py` (43) and `tests/safety/test_paper_state.py` (31);
  - `tests/order_helpers.py` gains a `trailing_distance` argument;
  - `tests/unit/test_backtest_execution.py`: bars get an `open`, and the `next_bar_open` argument is dropped.
- **A safety test call changed (not weakened):** `tests/safety/test_approved_orders.py::test_executor_entry_and_exit_both_go_through_approved_orders` now passes a full bar (`open` added) and no longer passes the removed `next_bar_open`. Every assertion is unchanged.
- `.gitignore` (paper state files), `ARCHITECTURE.md` (step 5), `docs/ROADMAP.md` (8 → in review).

## Why
ROADMAP 8 DoD; AUDIT (paper exits were optimistic and did not match the
backtester; float money; no restart safety).

## How to test
```
pytest -q tests/safety/test_paper_exits.py tests/safety/test_paper_state.py
pytest -q --cov=trading_bot --cov-report=json:coverage.json --cov-fail-under=80
python scripts/check_coverage_floors.py coverage.json
ruff check . && ruff format --check . && mypy trading_bot && pre-commit run --all-files
bandit -r trading_bot -ll && pip-audit && gitleaks dir . --redact=100 --no-banner
```
Revert test (behavioural): `git stash push -- trading_bot/backtest/engine.py`,
then `pytest -q tests/safety/test_paper_exits.py -k "same_price or share"`.
All 6 fail against the old backtester: every parity scenario, including the gap
fills and the stop-wins case. Restore with `git stash pop`. Reverting all the
source files gives a collection error, because the new modules are missing.

## Check results
- ruff check: PASS
- ruff format --check: PASS
- mypy trading_bot: PASS (54 files)
- pytest: PASS, 489 passed (415 + 74 new). Coverage 89.46%.
- Per-module floors: PASS. risk 95.96%, execution 97.90%, stages 96.80%, fees.py 95.49%, sizing.py 100%.
- Revert test: fails as expected (above).
- bandit -ll: PASS
- pip-audit: PASS (no known vulnerabilities)
- gitleaks `dir .`: no leaks found
- pre-commit run --all-files: PASS
- Backtest CLI smoke test: runs. The sample fixture gives 0 trades both before and after, so it does not show the exit change.

## Safety-critical?
**Yes.** This changes how positions close in paper and backtest, and how the
paper account survives restarts. What could go wrong, and what covers it:
- **Optimistic exits make a strategy look better than it is.** The gap, both-touched and trailing-order rules are covered by `test_exit_rule` (long and short), `test_paper_gap_through_stop_fills_at_the_open_not_the_stop`, `test_paper_bar_touching_stop_and_target_exits_at_the_stop` and `test_paper_trailing_stop_is_set_at_entry_and_ratchets_after_the_bar`.
- **Paper and backtest drift apart again.** `test_paper_and_backtest_share_the_exit_rule` checks they use the same functions. `test_paper_and_backtest_exit_at_the_same_price` (5 scenarios, slippage on) checks they get the same exit price on the same bars.
- **A trailing stop loosens or gets changed after approval.** Covered by `test_trailing_stop_only_moves_toward_profit`, `test_short_trailing_stop_ratchets_down` and `test_trailing_distance_is_part_of_the_signed_order` (an altered field fails the signature; negative, NaN or exit-side distances are refused).
- **A bad bar or level is guessed at.** Covered by `test_malformed_bars_fail_closed` (also through `manage_bar`; the position stays open), `test_invalid_levels_and_distances_fail_closed` and `test_unknown_direction_fails_closed`.
- **Float drift in money.** `test_ledger_is_exact_over_many_trades`: 1,000 orders of 0.1 shares at 10.01 with a 0.01 fee give cash of exactly 990.00 and P&L of exactly -10.00.
- **A replayed order trades twice.** Covered by `test_every_fill_has_a_client_order_id_from_its_decision`.
- **A restart silently resets risk or money.** Covered by the reconciliation tests: corrupt file (4 contents), 18 invalid-field cases, missing paper file, lost risk state, and restored shorts while shorts are off. Each checks that the kill switch is on and survives a reload. `test_corrupt_paper_file_trips_the_kill_switch_and_is_kept` checks that an untrusted file is never overwritten.
- **Positions can't be closed after a failed start.** Covered by `test_exits_still_work_after_a_failed_reconciliation`.
- No limits, fees or stage values changed.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs
- [x] New inputs validated; JSON state is strictly validated; no eval/exec/pickle
- [x] Network calls have timeouts and use allowlisted hosts (no network)
- [x] Logs mask sensitive values (n/a)
- [x] New dependencies justified and pip-audit clean (none added)
- [x] bandit and gitleaks clean

## Known limitations / TODOs
- **Backtest and paper results change.** Gaps through a stop now cost more, and trailing stops trigger later in a bar. Any earlier backtest numbers for a strategy with gaps or trailing stops are out of date; rerun them.
- **The loop (item 13) must:**
  - call `manage_bar` on the entry bar too, as the backtest does;
  - use `open_paper_broker` at startup;
  - pass the strategy's trailing distance to `enter`;
  - alert when `manage_bar` raises on a bad bar.
- **Reconciliation doesn't yet check dates.** Positions restored on a later day (held overnight) aren't flagged, because the broker has no clock. Item 13 should check the saved positions against the session date.
- `TODO(verify tigeropen)`: Tiger's limits on client order ids (length, characters) are unverified. `okj-` plus 32 hex characters is 36 characters.
- The backtest remains long-only. The shared rule supports shorts and paper uses it for shorts, so a short backtest (item 11) can reuse it.

## Commits
- `feat(execution): shared conservative exit rule, decimal paper ledger, persisted paper state`, the commit that adds this file.

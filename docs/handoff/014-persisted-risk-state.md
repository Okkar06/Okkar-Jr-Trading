# 014 - Risk state from the broker, persisted kill switch (ROADMAP 7b)

## Summary
This is the second half of item 7.
- **Risk state now comes from the broker, not the caller.** `TradeExecutor.enter` no longer accepts `daily_pnl` or `exposures`. It reads the open positions (at the last price) and today's **realized plus unrealized** P&L from the broker.
- **New total exposure cap:** 100% of equity across all positions (no leverage).
- **Persisted risk state:** the kill switch, peak equity and today's trade count are stored in `data/risk_state.json` (gitignored) and written atomically, so a restart no longer clears an active kill switch or resets the drawdown peak.
  - A **damaged state file starts with the kill switch on.**
  - **Only the human can turn the kill switch off**, with `trading-bot reset-kill-switch --confirm`. Code that assigns `kill_switch = False` gets an error.

## Branch
`feat/persisted-risk-state`, stacked on `feat/approved-orders` (7a) →
`feat/fee-aware-sizing` → `feat/stage-fee-rules` → `feat/tiger-fee-model`.
Merge in that order.

## Files changed
- `trading_bot/risk/state.py` (new):
  - `RiskState` (kill switch, reason, peak equity, trades today, trading date), with strict validation in `from_mapping`.
  - `RiskStateStore`: `load()` (no file → fresh state; unreadable, corrupt or invalid → kill switch on, with the reason recorded) and `save()` (temp file + fsync + `os.replace`).
- `trading_bot/risk/engine.py`:
  - `RiskLimits.max_total_exposure_pct = 1.00` (validated to be in (0, 1]).
  - `RiskEngine(state_store=None)`: without a store, state lives in memory only (tests, backtests).
  - `kill_switch` is now a property. Setting it on persists it; **setting it off raises `PermissionError`**.
  - New methods: `trip_kill_switch(reason)`, `reset_kill_switch()` (human command only), `record_equity`, `start_trading_day`, `count_trade` and `reset_trade_count`.
  - `assess_entry` adds the total exposure check, and `update_drawdown` records the reason.
- `trading_bot/execution/paper.py`: `exposures()` and `todays_pnl()` (realized today plus unrealized).
- `trading_bot/execution/engine.py`:
  - `enter()` drops `daily_pnl` and `exposures`; it rejects a timezone-naive timestamp, and takes the peak, drawdown, ET trading day and trade count from the persisted state.
  - `trades_today` and `peak_equity` become read-only properties.
  - A failed flatten trips the kill switch with a reason.
- `trading_bot/main.py`: new `reset-kill-switch [--confirm]`. It prints the current reason, refuses without `--confirm` (exit 2), and is the only caller of `reset_kill_switch`.
- `trading_bot/config/settings.py`: `risk_state_path = "data/risk_state.json"` (env `RISK_STATE_PATH`).
- `trading_bot/config/risk_limits.yaml`: `max_total_exposure_pct: 1.00`. The file isn't loaded by code yet (item 2); this keeps it in step with the code default.
- `.gitignore`: `data/risk_state.json` and its temp files.
- `tests/safety/test_risk_state.py` (new): 24 tests (see "Safety-critical?").
- Existing tests, **human-approved** migration: 11 `enter(...)` call sites drop `daily_pnl=0, exposures={}` (9 keyword pairs, 2 dict pairs). **No assertion changed**; the removed lines are exactly those pairs (verified with `git diff -U0 tests | grep '^-'`). Tests that call `assess_entry` directly still pass `daily_pnl`, which is unchanged.
- `ARCHITECTURE.md`: the risk inputs and the persisted state. `docs/ROADMAP.md`: 7 → in review (7a + 7b).

## Why
ROADMAP item 7 and AUDIT S1 items 5 and 6. Plan approved with the recommended
options: total exposure cap 100%; daily loss includes unrealized losses;
reset only by an explicit CLI command; a corrupt state file means the kill
switch is on.

## How to test
```
pytest -q tests/safety/test_risk_state.py tests/safety/test_approved_orders.py
pytest -q --cov=trading_bot --cov-report=term-missing --cov-fail-under=80
ruff check . && ruff format --check . && mypy trading_bot
bandit -r trading_bot -ll && pip-audit && gitleaks dir . --redact=100 --no-banner
trading-bot reset-kill-switch            # prints state; refuses to reset without --confirm
```
Revert test: `git stash push trading_bot/risk/engine.py trading_bot/execution/engine.py trading_bot/execution/paper.py trading_bot/main.py trading_bot/config/settings.py`,
then `pytest -q tests/safety/test_risk_state.py`. Expect **24 failed**. Restore
with `git stash pop`.

## Check results
- ruff check: PASS
- ruff format --check: PASS (104 files)
- mypy trading_bot: PASS (49 files; strict flags on risk and execution)
- pytest: PASS, 337 passed (313 + 24 new). Coverage 85.12%; `risk/engine.py` 99%, `risk/state.py` 92%.
- Revert test: 24 failed (as expected).
- bandit -ll: PASS
- pip-audit: PASS
- gitleaks `dir .`: no leaks found
- CLI: `reset-kill-switch` with no state file prints "Kill switch is already off" and exits 0.

## Safety-critical?
**Yes: SAFETY-CRITICAL CHANGE** (risk engine, kill switch, drawdown). What
could go wrong, and what covers it:
- **A caller fakes the risk state.** Covered by `test_enter_no_longer_accepts_caller_supplied_risk_state`, `test_open_broker_positions_count_toward_the_position_limit` and `test_unrealized_losses_count_toward_the_daily_loss_limit` (-$40 unrealized, $0 realized → no entry).
- **Positions add up past the account.** Covered by `test_total_exposure_above_equity_is_rejected` (600 + 450 > 1000 is refused; 500 + 450 is allowed) and `test_invalid_total_exposure_limit_is_rejected`.
- **A restart clears the kill switch, the drawdown peak or the trade count.** Covered by:
  - `test_kill_switch_survives_a_restart`;
  - `test_peak_equity_survives_a_restart_and_drawdown_uses_it` (restarting at $800 after a $1,000 peak still trips the 15% drawdown);
  - `test_trade_count_survives_a_restart_and_rolls_over_daily`;
  - `test_failed_flatten_kill_switch_is_persisted`.
- **A damaged state file re-enables trading.** Covered by `test_corrupt_state_file_turns_the_kill_switch_on`: invalid JSON, wrong type, missing keys, negative peak, bad count, non-bool switch and an extra key all start with the switch on. `test_missing_state_file_is_a_fresh_start` covers the first run.
- **A crash mid-write corrupts the file.** Covered by `test_state_is_written_atomically_as_valid_json` (temp file + `os.replace`; no leftover temp files).
- **The bot turns the kill switch off by itself.** Covered by `test_the_kill_switch_cannot_be_turned_off_by_assignment`, `test_only_the_cli_command_calls_reset_kill_switch` (a source scan: only `main.py` calls it) and `test_cli_reset_requires_confirm`.

No risk-limit defaults changed except the new total cap of 100%, which you
approved. No fee or stage rules changed.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs (the state file holds no account data and is gitignored)
- [x] New inputs validated; YAML safe_load; no eval/exec/pickle (the state file is strictly validated, and invalid → fail closed)
- [x] Network calls have timeouts and use allowlisted hosts (n/a)
- [x] Logs mask sensitive values (n/a)
- [x] New dependencies justified and pip-audit clean (none)
- [x] bandit and gitleaks clean

## Known limitations / TODOs
- **Deleting `data/risk_state.json` acts as a reset**: no file means a fresh start. That's a manual human action, the same as `reset-kill-switch`, but it skips the confirmation. Tell me if you'd rather a missing file also start with the kill switch on (stricter, but the very first run would then need a reset).
- The trading loop (item 13) must create `RiskEngine(state_store=RiskStateStore(settings.risk_state_path))`. Backtests deliberately use in-memory state.
- `risk_limits.yaml` still isn't loaded by code (item 2).
- `PaperBroker` cash and P&L are still floats (item 8).

## Commits
- `feat(risk): persist kill switch and take risk state from the broker`, the commit that adds this file (see `git log feat/persisted-risk-state`).

## Questions for the human
1. Missing state file: fresh start (current), or kill switch on (stricter)?
2. Five branches are waiting, in order: tiger-fee-model → stage-fee-rules → fee-aware-sizing → approved-orders → persisted-risk-state.
3. Next: item 8 (PaperBroker: Decimal accounting, auto-ratcheting trailing stops, gap fills, conservative same-bar ordering, reconciliation; SAFETY, plan first), or items 1/2 (tooling and config loading, not safety)?

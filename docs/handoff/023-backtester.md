# 023 - SAFETY-CRITICAL CHANGE: backtester on the paper path, walk-forward, rules-locked holdout (ROADMAP 11)

The human approved the plan on 2026-12-11 ("approved"): 20/5/5 walk-forward windows and the new walk-forward reject rule. New price data for the safety-test fixtures was approved on 2026-12-09 (two tests) and 2026-12-11 (the parity test).

## Summary
- **The backtester trades through the paper code** (`trading_bot/backtest/engine.py`). It drives a `TradeExecutor` with an in-memory `PaperBroker` and `RiskEngine`; nothing is written to disk. For each bar:
  1. **New New York date.** A position still open from the previous date closes at that date's last close ("session end"), and the day resets.
  2. **Entry.** A signal on the previous bar enters at this bar's open through `TradeExecutor.enter`, passing:
     - the session regime, `classify(session_closes(...))`;
     - the spec's `allowed_regimes`;
     - data age 0, not halted.
  3. **Exit.** `manage_bar` applies the shared exit rule (on the entry bar too), then the flatten time closes the position.

  At the end of the data, an open position closes at the last close through a reduce-only `ApprovedOrder`.
- **What the backtest now shares with paper:**
  - the sizer and fee model, and the fee hurdle;
  - regimes: CRASH blocks, JUMPY halves the size, and `allowed_regimes` is enforced (AUDIT S2 #11);
  - the entry time window, daily loss limit, per-stock and total exposure caps, trades per day, and the drawdown kill switch;
  - exact Decimal money, and the exit rule.

  The report adds `skipped_by_reason` (refused entries by reason), and each trade records its `regime`. Short specs are refused: the backtester is long-only.
- **Real walk-forward** (`validate_strategy`):
  - **Windows:** rolling, over the New York dates before the holdout: `train_days: 20`, then the next `test_days: 5`, stepping `step_days: 5`. Only complete windows count, and test dates always follow their train dates.
  - **Out-of-sample:** strategies have no fitted parameters, so each test window is an out-of-sample result. Each window reports its train and test net return and its test trades.
  - **New reject rule (approved):** a strategy is rejected when fewer than `min_profitable_test_windows: 0.5` of the test windows are profitable after fees.
  - **No window:** fewer than 25 dates before the holdout also rejects ("not enough dates for a walk-forward window"). That is fail closed: no out-of-sample evidence means no pass. *This is my reading of "fail closed"; say if you want it to only report.*
- **Parameter robustness:**
  - every variant now also runs on every test window (`test_window_net_return_pct`);
  - the existing narrow-range rule is unchanged (judged on the full pre-holdout period).
- **The holdout is locked per set of trading rules:**
  - **New hash:** `rules_fingerprint(spec)` (`spec_engine.py`) hashes the spec without its version, description and source. `spec_fingerprint` includes the version, so on its own it would let a version bump free the holdout; a test caught that.
  - **What refuses:** any earlier use with the same rules hash, the same full content hash, or (older records) the same version.
  - **What is recorded with each use:** the version, the content hash, the rules hash, the ET period, and a SHA-256 of the holdout bars (`data_sha256`).
  - **Changing the version** now keeps the earlier uses on record. Before, it wiped them.
- **Config:** new `trading_bot/config/backtest.yaml` with a strict `BacktestConfig`. It holds the approved walk-forward values and the existing thresholds (`min_trades: 50`, `max_fee_skipped_pct: 50`, `holdout_fraction: 0.2`), which moved out of the code unchanged. The five-date minimum stays in code (`MIN_TRADING_DATES`) because a safety test matches its message.
- **Trading dates are New York dates.** Validation used to use the timestamp's own date.
- **`TradeExecutor.manage_bar`** now returns the exit reason with the fill (`exit_reason`). This is additive; nothing else in execution changed.

## Branch
`feat/backtester`, stacked on `fix/atomic-write-retry` (handoff 022), which is not merged yet.

## Files changed
- `trading_bot/backtest/engine.py` (rewritten loop), `trading_bot/intake/pipeline.py` (walk-forward, holdout lock, ET dates).
- `trading_bot/config/backtest.yaml` (new) and `trading_bot/config/loaders.py` (`BacktestConfig`, `WalkForwardConfig`, `load_backtest`).
- `trading_bot/strategies/spec_engine.py` (`rules_fingerprint`) and `trading_bot/execution/engine.py` (`exit_reason`).
- New tests: `tests/safety/test_backtest_paper_path.py` (11) and `tests/unit/test_walk_forward.py` (20).
- **Safety-test fixtures (approved; assertions unchanged):**
  - `test_fee_aware_sizing.py::test_backtest_uses_the_shared_sizer_with_the_position_cap` and `test_tiger_fee_model.py::test_backtest_charges_tiger_fees_on_each_side`: the price path was 10, 10, 12, 10, then 12. It is now five bars at 10, then 10.2 from 09:35. The trade used to come at 09:35, right after the 20% jump (JUMPY); it now follows a calm 2% rise. In the Tiger test, the comment "8.3 shares" became "about 9.8 shares".
  - `test_paper_exits.py::test_paper_and_backtest_exit_at_the_same_price`: the signal bar is 10.2 instead of 11 (+2% instead of +10%). The entry bar, all five exit scenarios and every assertion are unchanged.
- Unit test `tests/unit/test_backtest_execution.py`: the same calm data. The late-entry case now also checks that the refusal reason is the time window.
- `ARCHITECTURE.md` (new "Backtesting and validation" section, steps 3 and 5, Configuration) and `docs/ROADMAP.md` (11 → in review).

## Why
- ROADMAP 11.
- AUDIT S2 #11: the backtester ignored regimes.
- AUDIT S2 #13: the backtest could drive cash negative.
- AUDIT S2 #20: walk-forward was only in-sample, and the holdout was keyed only on version.

## How to test
```
pytest -q tests/safety/test_backtest_paper_path.py tests/unit/test_walk_forward.py
pytest -q --cov=trading_bot --cov-report=json:coverage.json --cov-fail-under=80
python scripts/check_coverage_floors.py coverage.json
ruff check . && ruff format --check . && mypy trading_bot && pre-commit run --all-files
bandit -r trading_bot -ll && pip-audit && gitleaks dir . --redact=100 --no-banner
python -m trading_bot.main backtest --spec trading_bot/strategies/specs/opening_range_breakout.yaml --csv tests/fixtures/sample_bars.csv --symbol AAPL
```
Revert tests:
- `git stash push -- trading_bot/backtest/engine.py`: 6 of the 11 paper-path safety tests fail: the executor/ApprovedOrder path, the disallowed regime, CRASH, JUMPY halving, the trades-per-day limit and the short refusal.
- `git stash push -- trading_bot/intake/pipeline.py`: the walk-forward tests fail to import.

Restore with `git stash pop`.

## Check results
- ruff check: PASS
- ruff format --check: PASS
- mypy trading_bot: PASS (55 files)
- pytest: PASS, 609 passed (578 + 31 new). Coverage 95.54%; `backtest/engine.py` 95.4%, `intake/pipeline.py` 92.7%.
- Per-module floors: PASS. risk 96.54%, execution 97.91%, stages 96.80%, fees.py 95.49%, sizing.py 100%.
- Revert tests: fail as expected.
- bandit -ll: PASS
- pip-audit: PASS
- gitleaks `dir .`: no leaks found
- pre-commit run --all-files: PASS
- Backtest CLI smoke test: runs; the sample fixture gives 0 trades (`skipped_by_reason` is empty).

## Safety-critical?
**Yes.** This changes how strategies are judged before a human can approve them. What could go wrong, and what covers it:
- **The backtest finds trades paper would refuse, so it looks better than paper.** It now calls the same executor. Covered by:
  - `test_every_backtest_entry_goes_through_the_executor_and_an_approved_order` (entry and exit are verified signed orders);
  - `test_a_regime_the_strategy_does_not_allow_is_refused`, `test_crash_blocks_entries_even_when_allowed_regimes_are_broad` and `test_jumpy_halves_the_position_size_as_in_paper`;
  - `test_trades_per_day_limit_applies`.
- **Paper and backtest exits drift apart.** The parity safety test still passes on the new path, and `test_exit_on_the_entry_bar_uses_the_shared_rule` covers the entry bar.
- **Money is wrong or not net of fees.** Covered by `test_money_is_exact_and_net_of_fees`: final equity equals the start plus the sum of net P&L, and the fees equal the per-order minimums.
- **The backtest writes or corrupts live state files.** Covered by `test_a_backtest_writes_no_state_files`.
- **The holdout is reused, by re-running or by bumping only the version.** Covered by `test_holdout_is_locked_per_content_even_after_a_version_bump` and `test_changed_content_with_the_same_version_is_still_locked`; the existing locked-holdout tests still pass.
- **A strategy passes without out-of-sample evidence.** Covered by `test_validation_rejects_when_most_test_windows_lose` and `test_validation_rejects_without_any_walk_forward_window`.
- **Look-ahead.** The item 10 look-ahead tests for the backtester (entries follow the previous bar's signal and ignore later bars) pass on the new loop.
- No values in `risk_limits.yaml`, `fees.yaml` or `stages.yaml` changed, and no promotion criterion changed. The existing pass thresholds moved to `backtest.yaml` unchanged; the only new criterion is the approved walk-forward rule.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs
- [x] New inputs validated (strict `BacktestConfig`; YAML safe_load); no eval/exec/pickle
- [x] Network calls have timeouts and use allowlisted hosts (no network)
- [x] Logs mask sensitive values (n/a; backtest skips are collected, not logged)
- [x] New dependencies justified and pip-audit clean (none added)
- [x] bandit and gitleaks clean

## Known limitations / TODOs
- **Backtest results change.** Expect fewer and smaller trades: regime refusals, JUMPY halving, risk limits, and the trades-per-day limit. Rerun any earlier backtests. A new signal on the bar where a position closes can now enter at the next bar, as paper would. The old backtester skipped that bar.
- **The CRASH skip reason is misleading.** The executor applies the CRASH size factor (0) before the risk engine, so a CRASH entry is logged as "fractional order is below configured minimum value" (whole shares: "position size is zero"). The entry is still refused, in paper too. Item 13 should check the regime before sizing so the log says CRASH. That is a small execution change, so I didn't make it here.
- **`data_age_seconds=0` and `halted=False`** are assumed for historical bars. The bars have no halt data.
- **Single symbol, long only.** Shorts wait for the shorts stage.
- **Walk-forward needs 25 pre-holdout dates**, so about 32 trading dates in total, before validation can pass.
- **Stacked on `fix/atomic-write-retry`.** Merge that branch first.

## Commits
- `feat(backtest): trade through the paper path, rolling walk-forward, rules-locked holdout`, the commit that adds this file.

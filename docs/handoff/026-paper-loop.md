# 026 - SAFETY-CRITICAL CHANGE: scheduler and intraday paper loop (ROADMAP 13)

The human pre-approved the plans for items 12-20 on 2026-12-11. The plan:
- a paper loop that follows the backtester's steps through the same executor, proved by a parity test;
- the deferred tasks from handoffs 019, 020, 021 and 023;
- a JSON-lines decision log;
- a replay command on a fake feed.

## Summary
- **`trading_bot/paper_loop.py`:**
  - `BarFeed` (protocol): completed bars, plus halt status; `None` means unknown.
  - `ReplayFeed`: a fake feed that releases recorded bars as they complete on the clock.
  - `PaperLoop`: handles each bar.
  - `run_session`: the scheduler. It polls every `poll_seconds` on an injected clock. With a `FakeClock`, a whole session replays at once.
  - `build_paper_loop`: wires a session from a state folder.
- **Per bar, in time order (as the backtester):**
  1. **Premarket check** on the first bar of each New York date:
     - a holiday means no trading;
     - positions left over from an earlier date were held overnight, so the kill switch goes on and an alert is sent; exits still run;
     - a new date resets the trade count and today's P&L; a restart on the same date keeps them;
     - the result is logged.
  2. **Entry** at this bar's open for the previous bar's signal, through `TradeExecutor.enter`. The inputs are:
     - the levels from the new shared `strategies/levels.py`, which the backtester now uses too;
     - the session regime and the spec's `allowed_regimes`;
     - the real data age (clock minus the signal bar's end) and the feed's halt status.

     A missing bar before the entry skips it.
  3. **Manage:** `manage_bar`, including on the entry bar. A malformed bar raises an alert, and the position is kept. Then the flatten time closes the position.
  4. **Signal:** one `SignalEvaluator` per strategy and symbol, fed incrementally. The first strategy to signal (registry order) queues an entry. The premarket news check can only **block** a signal: SKIP, or no check for that symbol, means no entry. No news check configured means none is applied.
- **Decision log:** `JsonlDecisionLog` appends one JSON line per decision. Each line has a clock `time`, a `decision_id` (the ApprovedOrder's id when there is one, otherwise a new id), the symbol, decision, reason, inputs and outcome. The decisions are PREMARKET, SIGNAL, ENTER, SKIP, FILL, EXIT and ALERT. A FILL carries the ApprovedOrder id and the `signal_id`.
- **Fixes in execution** (deferred from earlier handoffs):
  - **A fill that can't be saved** (handoffs 021/022). `PaperBroker.execute` now raises `PaperStateSaveError` carrying the completed fill. The executor keeps the fill, turns the kill switch on (in memory first, so it holds even if its own save fails) and alerts. Before, `enter` logged "order submission failed" while the position existed.
  - **The regime is checked before sizing** (handoff 023). `RiskEngine.regime_refusal` is now the one regime rule, used by `assess_entry` and by `TradeExecutor.enter`, so a CRASH skip is logged as CRASH. This only moves a refusal earlier; nothing new is allowed.
- **CLI:**
  - `trading-bot paper --replay CSV [--symbol S] [--state-dir data/replay] [--stage "Stage 1"]` runs the real loop on recorded bars. It needs approved strategies (as `paper` always has), configured fees and a paper stage. State stays in the state folder.
  - `paper` without `--replay` still refuses: there is no live feed until item 19.

## Branch
`feat/paper-loop`, stacked on `feat/registry-lifecycle` (already merged into `main`). Its first commit records the human's `.claude/settings.json` edit (merge rules removed).

## Files changed
- New: `trading_bot/paper_loop.py`, `trading_bot/strategies/levels.py`.
- `trading_bot/backtest/engine.py`: uses `plan_entry`; same behaviour.
- `trading_bot/execution/paper.py`: `PaperStateSaveError`.
- `trading_bot/execution/engine.py`: early regime refusal, save-failure handling, `_save_failed`.
- `trading_bot/risk/engine.py`: `regime_refusal`.
- `trading_bot/logging_setup.py`: `JsonlDecisionLog`.
- `trading_bot/main.py`: `paper --replay`.
- `.gitignore`: `data/decisions*.jsonl`.
- New tests: `tests/safety/test_paper_loop.py` (20) and `tests/unit/test_levels.py` (4).
- **A safety test made stricter:** `tests/safety/test_backtest_paper_path.py::test_crash_blocks_entries_even_when_allowed_regimes_are_broad` now checks that the reason is exactly "CRASH regime blocks new entries". Before, it only checked that one entry was refused.
- `ARCHITECTURE.md` (new "Paper loop" section) and `docs/ROADMAP.md` (13 → in review).

## How to test
```
pytest -q tests/safety/test_paper_loop.py tests/unit/test_levels.py
pytest -q --cov=trading_bot --cov-report=json:coverage.json --cov-fail-under=80
python scripts/check_coverage_floors.py coverage.json
ruff check . && ruff format --check . && mypy trading_bot && pre-commit run --all-files
bandit -r trading_bot -ll && pip-audit && gitleaks dir . --redact=100 --no-banner
```
Revert test: `git stash push -- trading_bot/execution/engine.py trading_bot/execution/paper.py` makes 2 loop tests fail (the CRASH reason and the unsaved fill). The loop itself is new code, so reverting it is an import error.

## Check results
- ruff check: PASS
- ruff format --check: PASS
- mypy trading_bot: PASS (58 files)
- pytest: PASS, 662 passed (638 + 24). Coverage 95.71%; `paper_loop.py` 94.0%.
- Per-module floors: PASS. risk 96.09%, execution 97.31%, stages 96.80%, fees.py 95.49%, sizing.py 100%.
- Revert test: fails as expected.
- bandit -ll: PASS
- pip-audit: PASS
- gitleaks `dir .`: no leaks found
- pre-commit run --all-files: PASS

## Safety-critical?
**Yes.** This is the loop that places paper orders. What could go wrong, and what covers it:
- **Paper behaves differently from the backtest.** `test_the_loop_trades_exactly_like_the_backtester`: 3 days of random-walk bars, at least 5 trades with stops, targets, trailing stops and flattens. The loop and the backtester end with the same equity and fees, to within 1e-9.
- **An order skips the risk engine.** Every entry goes through `TradeExecutor.enter`; `test_a_full_paper_session_end_to_end` checks that the FILL's id is the ApprovedOrder's id from the ENTER decision.
- **Trading on stale data or a halted symbol.** Covered by `test_stale_data_blocks_entries`, `test_unknown_halt_status_blocks_entries` and `test_a_halted_symbol_is_not_entered`.
- **The LLM creating trades.** `test_the_news_check_can_only_block` and `test_news_ok_does_not_create_a_trade_by_itself`.
- **A position held overnight, or a restart resetting limits.** Covered by `test_positions_held_overnight_trip_the_kill_switch_and_still_close` and `test_a_restart_during_the_day_keeps_the_trade_count`.
- **A save failure hides a position.** `test_a_fill_that_cannot_be_saved_is_kept_and_trips_the_kill_switch`.
- **Bad data guessed at.** Covered by `test_a_bad_bar_alerts_and_keeps_the_position` and `test_a_missing_bar_before_the_entry_skips_it`.
- **Trading on a holiday.** Covered by `test_no_trading_on_a_market_holiday`.
- No limits, fees or stage values changed.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs
- [x] Inputs validated (bars, timeframe, side); no eval/exec/pickle
- [x] Network calls have timeouts and use allowlisted hosts (no network; the replay feed is local)
- [x] Logs mask sensitive values (the decision log holds symbols, prices, ids and reasons only)
- [x] New dependencies justified and pip-audit clean (none added; APScheduler isn't needed, `run_session` is a plain polling loop)
- [x] bandit and gitleaks clean

## Known limitations / TODOs
- **No live data feed yet.** `paper` without `--replay` refuses until a real feed exists (item 19, which also needs the Tiger market-data subscription priced).
- **Indicators restart empty after a restart** (SMA warm-up, prior day). The feed should replay the session's earlier bars at startup; a real feed (item 19) can provide them.
- **One position per symbol.** The first strategy to signal wins (registry order).
- **The news check** is passed in as a ready dict; item 15 wires the premarket job into it.
- **Alerts** go to a callable; item 14 connects Telegram.

## Commits
- `chore(settings): allow claude to merge and push main (human edit)`
- `feat(loop): intraday paper loop on a fake feed with a json-lines decision log`, the commit that adds this file.

# 021 - Spec engine: incremental indicators, New York sessions, look-ahead tests (ROADMAP 10)

## Summary
- **Incremental indicators** (`trading_bot/strategies/indicators.py`). Each indicator takes one bar at a time and keeps only the state it needs:
  - SMA, EMA, RSI, ATR, VOLUME_SMA, VWAP, OPENING_RANGE_HIGH/LOW and PRIOR_DAY_HIGH/LOW;
  - a whole series now costs one pass, instead of recomputing from the first bar at every step (O(n²) before);
  - a test runs 60,000 bars with every indicator in about 1.6 s.

  The formulas are unchanged. A test compares every indicator, at every bar, with a plain recompute-from-scratch reference on four days of extended-hours data.
- **`SignalEvaluator`** (`spec_engine.py`): `update(bar)` returns the decision and indicator values for that bar, using only that bar and earlier ones. Alongside it:
  - `evaluate(spec, bars)` and `signals(spec, bars)` evaluate a whole series in one pass;
  - `signal(spec, history)` keeps its signature;
  - `crosses_above`/`crosses_below` use the previous bar's values, as before.
- **New York session dates.** VWAP, the opening range and the prior day use the bar's ET date, not the timestamp's own date. With UTC timestamps they used to reset at UTC midnight, which is 19:00 or 20:00 ET (AUDIT S2 #17).
- **Regular-session opening range.** Only bars inside the regular session (09:30 ET to the close, early closes included, via `market_is_open`) count. Pre-market bars no longer set the range. On a holiday no range forms, so the indicator is None and the strategy does not signal.
- **Fail closed.** The following now raise instead of being guessed at:
  - a naive or non-datetime timestamp;
  - timestamps that do not strictly increase (duplicates included);
  - a missing or non-numeric price or volume (bools included).

  Indicator params must be strict positive integers; `True` was accepted before.
- **Python base.** `Strategy` is now a typed, runtime-checkable protocol and documents the rule: history through the decision bar only. `SpecStrategy` wraps a YAML spec in that interface, and `ExampleStrategy` is typed. `trading_bot.strategies.*` is now under strict mypy.
- **The backtester** evaluates the spec once (`evaluate`) and reads `evaluations[i]` at bar i, instead of calling `signal(spec, bars[: i + 1])` per bar. `_atr` reads the precomputed ATR value at that bar. Same decisions, same fills.

## Branch
`feat/spec-engine`, from `main` after PR #19 (items 5–9) was merged.

## Files changed
- New: `trading_bot/strategies/indicators.py`.
- `trading_bot/strategies/spec_engine.py`: `SignalEvaluator`, `Evaluation`, `evaluate`, `signals`, `SpecStrategy`, strict params and type hints. `_indicator_value` was removed.
- `trading_bot/strategies/base.py`, `custom/example_stub.py` and `__init__.py`: typed protocol and exports.
- `trading_bot/backtest/engine.py`: one-pass evaluation; `_atr(spec, bars, index, values)`.
- `pyproject.toml`: `trading_bot.strategies.*` added to the strict mypy overrides.
- Tests:
  - new: `tests/unit/test_spec_indicators.py` (30) and `tests/unit/test_strategy_lookahead.py` (10);
  - `tests/unit/test_strategies_stages.py`: the signal test's timestamps are now UTC-aware; its assertions are unchanged. This is a unit test; no safety test was changed.
- `ARCHITECTURE.md` (step 3) and `docs/ROADMAP.md` (10 → in review).

## Why
ROADMAP 10. AUDIT S2 #17 (session indicators used the timestamp's own date, and the opening range counted pre-market bars), and the AUDIT testing gaps: "Neither example YAML strategy has its own look-ahead test", and "it does not prove the backtester never reads bar i+1 before deciding at bar i".

## How to test
```
pytest -q tests/unit/test_spec_indicators.py tests/unit/test_strategy_lookahead.py
pytest -q --cov=trading_bot --cov-report=json:coverage.json --cov-fail-under=80
python scripts/check_coverage_floors.py coverage.json
ruff check . && ruff format --check . && mypy trading_bot && pre-commit run --all-files
bandit -r trading_bot -ll && pip-audit && gitleaks dir . --redact=100 --no-banner
python -m trading_bot.main backtest --spec trading_bot/strategies/specs/opening_range_breakout.yaml --csv tests/fixtures/sample_bars.csv --symbol AAPL
```
Look-ahead tests:
- **For each example spec:** every bar after a cut point is rewritten with unrelated prices (4 cuts × 3 seeds), and no decision at or before the cut may change. Each spec must signal at least once, so the test can't pass vacuously.
- **For the backtester:**
  - every entry must follow a True signal on the bar before it, and fill at the entry bar's open;
  - entries may not change when the entry bar (except its open) and every later bar are rewritten.

Mutation checks I ran, then reverted:
- The backtester deciding with `evaluations[i + 1]`: 4 backtest look-ahead tests fail.
- `evaluate` returning decisions shifted by one bar: 3 tests fail.

## Check results
- ruff check: PASS
- ruff format --check: PASS
- mypy trading_bot: PASS (55 files; strategies now strict)
- pytest: PASS, 572 passed (532 + 40 new). Coverage 92.76%; `indicators.py` 98.3%, `spec_engine.py` 91.4%.
- Per-module floors: PASS. risk 96.54%, execution 97.90%, stages 96.80%, fees.py 95.49%, sizing.py 100%.
- bandit -ll: PASS
- pip-audit: PASS
- gitleaks `dir .`: no leaks found
- pre-commit run --all-files: PASS
- Backtest CLI smoke test: runs; the sample fixture still gives 0 trades.

## Safety-critical?
No. The roadmap doesn't mark item 10 as SAFETY, and nothing in `risk/`, `execution/`, `stages/`, fees or sizing changed. The backtester change is limited to how signals are computed; fills, sizing and exits are untouched. What could go wrong:
- **A strategy sees future bars.** Covered by the look-ahead tests above, which were checked with planted look-ahead bugs.
- **Indicator values drift from the old formulas.** Covered by `test_incremental_values_match_the_reference` (every indicator, every bar) and `test_signals_match_a_fresh_evaluation_at_every_bar`.
- **Bad bars give a signal.** Covered by `test_bad_bars_fail_closed` (7 cases).

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs
- [x] New inputs validated (bars, indicator params); YAML safe_load; no eval/exec/pickle
- [x] Network calls have timeouts and use allowlisted hosts (no network)
- [x] Logs mask sensitive values (n/a)
- [x] New dependencies justified and pip-audit clean (none added)
- [x] bandit and gitleaks clean

## Known limitations / TODOs
- **Results can change** for strategies that use VWAP, the opening range or the prior day on UTC-stamped data with after-hours bars, or on data with pre-market bars. These are the intended fixes; rerun earlier backtests.
- VWAP and the prior day high/low still include extended-hours bars of that ET date (the roadmap asks only for ET dates there). Making them regular-session only is a strategy decision for the human.
- EMA is still seeded with the very first close in the history and never resets, so its value depends on how much history the caller passes. That is unchanged.
- **Intermittent Windows test failure, not from this change.** `tests/safety/test_paper_state.py::test_invalid_saved_values_are_rejected[<lambda>12]` failed once with `PermissionError: [WinError 5]` from `os.replace` in `trading_bot/atomic_file.py`. It passed on three reruns, and the full suite passes. This is most likely another process (antivirus or the indexer) briefly holding the file. The same error could make a real risk-state or paper-state save fail on Windows. A short retry on `PermissionError` in `atomic_write_text` would fix it, but that file persists the kill switch, so I'm leaving it for the human to decide (proposed as a small follow-up).
- The loop (item 13) should hold one `SignalEvaluator` per symbol per session and feed it each new bar, instead of re-evaluating the whole history.

## Commits
- `feat(strategies): incremental indicators, new york session dates, look-ahead tests`, the commit that adds this file.

# 020 - Regime classifier: config thresholds, fail closed, wired into entries (ROADMAP 9)

## Summary
- **Thresholds come from `trading_bot/config/regime.yaml`**, through a strict `RegimeConfig` (`load_regime`):
  - `min_bars: 2`;
  - `crash_change: -0.05`;
  - `jump_return: 0.03`;
  - `sideways_band: 0.01`.

  These are the classifier's original literals; **no values changed**. The schema rejects unknown or missing keys, strings, NaN, a positive crash move, `min_bars` below 2, and a sideways band as wide as the crash move.
- **The classifier fails closed.** Too few closes, or any close that is not a finite positive number (bools included), returns `None`, meaning "unknown", and the risk engine already refuses entries with an unknown regime. Before, no data or one bar gave SIDEWAYS, and a zero close was skipped.
- **Session input:** `session_closes(bars, index)` returns the symbol's closes for the New York date of `bars[index]`, up to and including it. It handles UTC midnight correctly and refuses naive timestamps. The paper loop (item 13) calls `classify(session_closes(bars, i))` and passes the result to `TradeExecutor.enter(regime=...)`.
- **Wired into entries:**
  - CRASH blocks (risk engine, as before);
  - unknown blocks (as before);
  - JUMPY multiplies the size by `jumpy_size_factor`, 0.5 (executor, as before; now tested end to end);
  - **new:** `allowed_regimes`. `RiskEngine.assess_entry(allowed_regimes=...)` refuses any regime the strategy doesn't list, giving the reason "X regime is not allowed by the strategy". `TradeExecutor.enter(allowed_regimes=...)` passes it through. `None` means no strategy restriction, but CRASH and unknown are still refused. The loop must pass `spec.allowed_regimes`.

Not a SAFETY item on the roadmap, but it touches `risk/` and `execution/`. The trading-safety skill was read first. The change only adds a refusal, so nothing is relaxed.

## Not done here: the backtester
I wired regimes into the backtester first, then reverted it. Two **safety**
tests make their only trade right after a one-bar jump from 10 to 12 (20%),
which is JUMPY, under a spec that allows only CALM_TREND:
`tests/safety/test_fee_aware_sizing.py::test_backtest_uses_the_shared_sizer_with_the_position_cap`
and `tests/safety/test_tiger_fee_model.py::test_backtest_charges_tiger_fees_on_each_side`.
Making them pass would mean rewriting their price path, which changes the
scenario. That is more than I'll change in a safety test without the human's
OK. Backtest regime enforcement moved to ROADMAP 11, where the backtester gets
rebuilt on the shared risk engine, and the roadmap entry names the two tests.
**Until then the backtester ignores regimes**, so backtests can still look
better than paper (AUDIT S2 #11).

## Branch
`feat/regime-classifier`, stacked on `feat/paper-broker` (item 8) → `feat/data-layer` → ….

## Files changed
- `trading_bot/config/regime.yaml` (new) and `trading_bot/config/loaders.py` (`RegimeConfig`, `load_regime`, `REGIME_FILE`).
- `trading_bot/regime/classifier.py`: config thresholds, `None` for unknown, `session_closes`.
- `trading_bot/risk/engine.py`: `allowed_regimes` in `assess_entry`.
- `trading_bot/execution/engine.py`: `allowed_regimes` in `enter`.
- Tests: `tests/unit/test_regime.py` (new, 28) and `tests/safety/test_regime_entries.py` (new, 15). `tests/unit/test_data_regime_review.py`: three classifier rows now expect `None` instead of SIDEWAYS or JUMPY: empty, one close, and a zero close. This is the intended fail-closed change; it is a unit test, not a safety test.
- `ARCHITECTURE.md` (step 3, Configuration) and `docs/ROADMAP.md` (9 → in review; the item 11 note).

## Why
ROADMAP 9; AUDIT ("classify() is never called; allowed_regimes is validated
but never enforced").

## How to test
```
pytest -q tests/unit/test_regime.py tests/safety/test_regime_entries.py
pytest -q --cov=trading_bot --cov-report=json:coverage.json --cov-fail-under=80
python scripts/check_coverage_floors.py coverage.json
ruff check . && ruff format --check . && mypy trading_bot && pre-commit run --all-files
bandit -r trading_bot -ll && pip-audit && gitleaks dir . --redact=100 --no-banner
```
Revert test:
- `git stash push -- trading_bot/risk/engine.py trading_bot/execution/engine.py` → 13 of 15 entry tests fail.
- `git stash push -- trading_bot/regime/classifier.py` → the unit tests fail to import.

Restore with `git stash pop`.

## Check results
- ruff check: PASS
- ruff format --check: PASS
- mypy trading_bot: PASS (54 files)
- pytest: PASS, 532 passed (489 + 43 new). Coverage 89.71%. `regime/classifier.py` 100%.
- Per-module floors: PASS. risk 96.54%, execution 97.90%, stages 96.80%, fees.py 95.49%, sizing.py 100%.
- Revert test: fails as expected.
- bandit -ll: PASS
- pip-audit: PASS
- gitleaks `dir .`: no leaks found
- pre-commit run --all-files: PASS

## Safety-critical?
Touches the entry path; it only adds refusals.
- **A strategy trades in a regime it wasn't built for.** Covered by `test_risk_engine_regime_rules` (9 cases, including an empty allowed list) and `test_executor_places_no_order`.
- **CRASH gets through because a spec lists it.** Covered: CRASH is refused even with `allowed_regimes=["CRASH"]`, and the spec schema already rejects CRASH.
- **Unknown or bad data gives a tradable regime.** Covered by `test_unknown_when_data_is_short_or_bad`.
- **JUMPY isn't smaller.** Covered by `test_jumpy_halves_the_size_of_an_allowed_entry`.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs
- [x] New inputs validated; YAML safe_load and a strict schema; no eval/exec/pickle
- [x] Network calls have timeouts and use allowlisted hosts (no network)
- [x] Logs mask sensitive values (n/a)
- [x] New dependencies justified and pip-audit clean (none added)
- [x] bandit and gitleaks clean

## Known limitations / TODOs
- **The backtester ignores regimes** until item 11 (see above). That needs the human's OK for the two safety-test fixtures.
- With `min_bars: 2`, the regime is decided from very little data early in the session; the 09:35 entry buffer means at least 5 one-minute bars. Raising `min_bars` is a human decision.
- The regime is computed from the symbol's own closes. A market-wide regime (for example from SPY) isn't in PLAN.md; adding one is a human decision.

## Commits
- `feat(regime): config thresholds, fail-closed classifier, allowed_regimes enforced at entry`, the commit that adds this file.

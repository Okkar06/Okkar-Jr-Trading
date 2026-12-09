# 017 - Injected clock, library calendar, time windows from config (ROADMAP 3)

## Summary
- **The calendar comes from the exchange_calendars library (XNYS).** It replaces the hand-written holiday, Easter, early-close and special-closure rules. The public API is unchanged (`is_trading_day`, `session_close`, `market_is_open`, `entry_time_allowed`, `flatten_due`), plus a new `session_open`. Session opens and closes now come from the library too.
- **Fail closed outside the calendar range (2000-01-03 to 2030-12-31).** Every calendar call raises an error instead of guessing. The range stops at 2030 because the library returns wrong summer close times from 2038 (handoff 003).
- **Injected clock:** `trading_bot/clock.py` adds the `Clock` protocol, `SystemClock` (UTC) and `FakeClock` (timezone-aware only, never moves backwards). The premarket job takes `clock=`, and its cache key is now the **New York** date. Before, it was `datetime.now(ET)`, which tests couldn't control. A source-scan test makes sure nothing outside `clock.py` calls `datetime.now` / `utcnow` / `date.today` / `time.time`.
- **Time windows come from Settings.** The entry buffers (5 minutes after the open, 30 before the close), the flatten time (15:50) and the early-close margin (10 minutes) are defaults taken from `Settings` in `market.py`, `TradeExecutor.flatten` and `run_backtest`. `Settings.flatten_time` is now a validated `time`: after 09:30 and by 16:00 New York time. **No values changed.**
- `exchange_calendars` moved from a dev dependency to a runtime dependency. It brings pandas and takes about 2.7 s to build on first use, then it's cached.

## Branch
`feat/clock-calendar`, stacked on `feat/config-loading` (item 2) →
`chore/tooling-baseline` → `feat/persisted-risk-state` → ….

## Files changed
- `trading_bot/market.py`: rewritten on top of the library, with `CALENDAR_START`, `CALENDAR_END`, `_sessions()` (cached) and `_check_range`. On a closed day `session_close` returns 16:00, as before for most closed days; callers check `is_trading_day` first.
- `trading_bot/clock.py` (new).
- `trading_bot/premarket/job.py`: `clock` parameter; ET date key.
- `trading_bot/config/settings.py`: `flatten_time: time` with a validator.
- `trading_bot/execution/engine.py` and `trading_bot/backtest/engine.py`: the `flatten_at` defaults come from Settings.
- `pyproject.toml`: `exchange_calendars` in `dependencies`, plus a mypy `ignore_missing_imports` override for it (it ships no type information).
- `tests/safety/test_clock_and_calendar_range.py` (new, 13 tests).
- `ARCHITECTURE.md` (a new "Time and calendar" section) and `docs/ROADMAP.md` (3 → in review).

## Why
ROADMAP 3; AUDIT (hand-written holidays caused the 0.3 hotfix; `datetime.now`
in logic; window literals repeated).

## How to test
```
pytest -q tests/safety/test_clock_and_calendar_range.py tests/safety/test_market_calendar.py tests/safety/test_market_calendar_crosscheck.py
pytest -q --cov=trading_bot --cov-report=json:coverage.json --cov-fail-under=80
python scripts/check_coverage_floors.py coverage.json
ruff check . && ruff format --check . && mypy trading_bot && pre-commit run --all-files
bandit -r trading_bot -ll && pip-audit && gitleaks dir . --redact=100 --no-banner
```
Revert test: `git stash push -- trading_bot/market.py trading_bot/premarket/job.py trading_bot/config/settings.py trading_bot/execution/engine.py trading_bot/backtest/engine.py`,
then run the new test file. Expect it to fail: a collection error, because the
old `market.py` has no range constants and the old job reads the wall clock.
Restore with `git stash pop`.

## Check results
- ruff check: PASS
- ruff format --check: PASS
- mypy trading_bot: PASS (51 files)
- pytest: PASS, 402 passed (389 + 13 new). Coverage 87.42%. **All existing calendar safety tests pass unchanged against the library**, including Good Fridays, the 2024-11-29 early close, 2021-12-31, the Friday the 22nd, special closures and the 2015-2030 XNYS cross-check.
- Per-module floors: PASS. risk 95.24%, execution 95.30%, stages 96.80%, fees.py 95.49%, sizing.py 100%.
- Revert test: fails as expected.
- bandit -ll: PASS
- pip-audit: PASS (no known vulnerabilities, including the new runtime dependency)
- gitleaks `dir .`: no leaks found
- Backtest CLI smoke test: runs.

## Safety-critical?
Yes in effect: the calendar decides when entries are allowed and when
positions are flattened. It isn't a roadmap SAFETY item, and no thresholds
changed. What could go wrong, and what covers it:
- **The library disagrees with the old rules.** All existing calendar safety tests pass unchanged, and the cross-check covers every day from 2015 to 2030.
- **A date beyond the library's range is treated as open or closed by default.** It raises instead. Covered by `test_dates_outside_the_calendar_range_fail_closed` (both ends, all four functions).
- **Time comes from the wall clock in logic.** Covered by `test_only_the_clock_module_reads_the_wall_clock` (a source scan) and `test_clocks_are_timezone_aware_and_never_go_backwards`.
- **The early close or a holiday is mishandled over time.** Covered by `test_fake_clock_through_thanksgiving_and_the_early_close`: a FakeClock walks Thanksgiving 2024 (closed all day) and 2024-11-29 (entries 09:35 to 12:30, flatten from 12:50, closed at 13:00).
- **A bad flatten time in .env.** Covered by `test_flatten_time_outside_the_session_is_rejected`.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs
- [x] New inputs validated; YAML safe_load; no eval/exec/pickle (flatten_time validated)
- [x] Network calls have timeouts and use allowlisted hosts (the library is offline; no network)
- [x] Logs mask sensitive values (n/a)
- [x] New dependencies justified and pip-audit clean (`exchange_calendars` was already pinned `>=4.13,<5` as a dev dependency; now runtime, pip-audit clean)
- [x] bandit and gitleaks clean

## Known limitations / TODOs
- **Before 2031**, upgrade `exchange_calendars`, check the 2031+ close times against the NYSE, and extend `CALENDAR_END`. Until then the bot refuses to trade after 2030.
- Unscheduled closures announced at short notice (like 2025-01-09) need a library upgrade. Dependabot proposes pip updates weekly.
- The trading loop (item 13) must pass the environment-loaded `Settings` windows and a `SystemClock`. The code defaults equal the `Settings` defaults.
- `tests/safety/test_market_calendar.py`'s docstring still mentions the old comparison; I left it as is (safety tests are edited only when needed).

## Commits
- `feat(market): exchange calendar, injected clock, time windows from settings`, the commit that adds this file.

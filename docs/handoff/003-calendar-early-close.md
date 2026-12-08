# 003 - Calendar fixes and early-close flatten

## Summary
This fixes the NYSE calendar in `trading_bot/market.py`. I compared it with
the `exchange_calendars` library (XNYS) for every day from 2015 to 2030. That
confirmed the two bugs in the audit and found a third, worse one: the Easter
formula was wrong, so the bot treated Good Friday as a trading day in 15 of
16 years. Flattening now happens a configurable number of minutes (default
10) before an early close, instead of exactly at the bell. On normal days
nothing changes: the flatten is still at 15:50. Our calendar now matches
XNYS exactly for 2015–2030, and a new test checks that.

## Branch
`fix/calendar-early-close` (from `main` at `12a4097`)

## Files changed
- `trading_bot/market.py`:
  - **Easter fixed.** Uses the standard algorithm, with `century // 4` and `century % 4` instead of `year // 4` and `year % 4`.
  - The day-after-Thanksgiving early close is now computed from the actual Thanksgiving date, instead of the date range 22 to 28.
  - New Year's Day on a Saturday is no longer observed on Friday Dec 31 (NYSE rule). The cross-year line is removed.
  - New `SPECIAL_CLOSURES` list (2018-12-05, 2025-01-09: national days of mourning).
  - `flatten_due(..., minutes_before_close=10)` flattens at `min(flatten_at, close − minutes_before_close)`. It rejects a buffer of 0 or less.
- `trading_bot/config/settings.py`: new `flatten_minutes_before_close: int = 10` (allowed range 1 to 120). Like `flatten_time`, it isn't wired into a trading loop yet (ROADMAP items 2 and 3).
- `tests/safety/test_market_calendar.py` (new): regression tests for every bug above.
- `tests/safety/test_market_calendar_crosscheck.py` (new): compares trading days and close times with XNYS for every day from 2015 to 2030. It is skipped if `exchange_calendars` isn't installed.
- `pyproject.toml`: dev extra gains `exchange_calendars>=4.13,<5`. It is test-only, offline, and the library ROADMAP item 3 plans to adopt.
- `.github/workflows/ci.yml`: coverage floor raised from 58 to 60 (now 60.21%).
- `docs/AUDIT.md`: adds the Good Friday finding.
- `docs/ROADMAP.md`: 0.3 → in review.

## Why
ROADMAP item 0.3 (AUDIT S1 items 2 and 3, S2 item 19). Approved by the human
with the recommended options: a 10-minute configurable buffer, the
exchange_calendars cross-check, and closures added where the cross-check
finds them.

## How to test
```
pip install -e ".[dev,data,ai,broker,schedule]"
pytest -q tests/safety
pytest -q --cov=trading_bot --cov-report=term-missing --cov-fail-under=60
ruff check . && ruff format --check . && mypy trading_bot
bandit -r trading_bot -ll && pip-audit
```
To confirm the tests catch the bugs, revert `trading_bot/market.py`
(`git stash push trading_bot/market.py`). 32 of the 34 new tests fail. The
two that pass cover behavior that doesn't change (a normal-day flatten at
15:50, and New Year's on a Sunday observed on Monday).

## Check results
- ruff check: PASS
- ruff format --check: PASS (71 files)
- mypy trading_bot: PASS (43 files)
- pytest: PASS, 54 passed (20 existing + 34 new). Coverage 60.21% (was 59.01%). `market.py` is at 98%.
- bandit -ll: PASS
- pip-audit: PASS (including exchange_calendars and its dependencies)
- gitleaks: NOT RUN (not installed locally)
- Extra: a cross-check for 2031–2050 shows no trading-day mismatches. From 2038 the reference library gives summer close times an hour early because it stops applying daylight saving time, which is why the test stops at 2030 (explained in the test file).

## Safety-critical?
**Yes: SAFETY-CRITICAL CHANGE.** The calendar decides when the bot may enter
and when it must flatten. What could go wrong, and what covers it:
- **The bot trades on a day the market is closed, and its orders fail or queue to the next session.** Good Friday, special closures and the year-end rule are covered by `test_good_friday_is_closed`, `test_special_closures_are_closed` and the XNYS cross-check.
- **The bot marks an open day as closed and misses trading.** This fails safe, but it distorts backtests. Covered by `test_days_wrongly_marked_as_good_friday_are_open`, `test_new_year_on_saturday_...` and the cross-check.
- **Positions are held past an early close.** Before this fix, on 2024-11-29 entries were allowed until 15:30 and the flatten ran at 15:50, after the 13:00 close. Covered by `test_day_after_thanksgiving_on_the_29th_closes_early` and `test_early_close_flattens_ten_minutes_before_the_bell`.
- **The flatten moves on normal days.** Covered by `test_normal_day_flattens_at_1550_unchanged`, and the existing backtest test still exits at 15:50.

No existing test was changed. No risk limit, fee or stage rule was changed.
The new 10-minute buffer only moves the flatten earlier on early-close days.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs
- [x] New inputs validated; YAML safe_load; no eval/exec/pickle (the new setting has pydantic bounds)
- [x] Network calls have timeouts and use allowlisted hosts (no network; exchange_calendars works offline)
- [x] Logs mask sensitive values (no logging changes)
- [x] New dependencies justified and pip-audit clean (exchange_calendars: test-only reference calendar)
- [ ] bandit and gitleaks clean: bandit is clean; gitleaks was not run locally

## Design plan
Not applicable.

## Known limitations / TODOs
- New one-off closures (e.g. a future day of mourning) need a manual `SPECIAL_CLOSURES` update. The cross-check test fails as soon as `exchange_calendars` knows about one, which is the reminder. ROADMAP item 3 replaces this module with the library.
- `Settings.flatten_minutes_before_close` and `flatten_time` are not passed to `flatten_due` by any caller yet. Callers use the defaults (15:50 and 10 minutes), which match the config defaults. Wiring them in is ROADMAP items 2 and 3.

## Suggested commits
1.
```
fix(market): correct nyse holidays and flatten before early closes

Fix the Easter calculation (Good Friday was wrong in 15 of 16 years),
compute the day-after-Thanksgiving early close from Thanksgiving, stop
observing a Saturday New Year's Day on Dec 31, add the 2018 and 2025
special closures, and flatten a configurable 10 minutes before an early
close. Add safety regression tests and an offline cross-check against
exchange_calendars (XNYS) for 2015-2030. Raise the CI coverage ratchet
to 60%.

Handoff: docs/handoff/003-calendar-early-close.md
SAFETY-CRITICAL: yes
```

## Questions for the human
1. The audit missed the Good Friday bug; the cross-check found it. Should I keep using `exchange_calendars` as the reference in more tests, ahead of switching to it in item 3? I recommend yes.
2. Next is **0.4** (risk inputs fail closed: `data_age_seconds` and `halted` become required). It's a SAFETY item, so I'll show you the plan first.

## Copilot review
**Result: PASS.** Reviewed all handoff files against `docs/PLAN.md`,
`CLAUDE.md`, and the trading-safety rules. No existing test was modified,
skipped, or weakened; no risk, fee, or stage defaults changed. The reference
calendar is dev-only, with no import under `trading_bot/`; no secrets, unsafe
YAML, or network calls were introduced. Normal-day entries and 15:50 flatten
behavior remain covered.

### Checks
- Dependency install: PASS (`pip`, `setuptools`, `wheel`, and all project extras).
- `ruff check .`: PASS.
- `ruff format --check .`: PASS (72 files).
- `mypy trading_bot`: PASS (43 source files).
- `pytest -q --cov=trading_bot --cov-report=term-missing --cov-fail-under=60`:
  PASS, 54 passed, 60.21% coverage.
- `bandit -r trading_bot -ll`: PASS, no findings.
- `pip-audit`: PASS, no known vulnerabilities; the local project is not on
  PyPI and was skipped.
- `gitleaks detect --no-banner`: NOT RUN; gitleaks is not installed locally.

### Regression-test revert
Stashed only `trading_bot/market.py` and ran `pytest -q tests/safety`:
**32 failed, 2 passed**, as expected without the calendar fix. `git stash pop`
succeeded and the restored `market.py` SHA-256 matched its pre-stash value.

### Issues
One redundant duplicate January weekday entry in `market_holidays` was found
and removed before the main commit; this did not change behavior. No
outstanding issues.

### Commits and PR
- `abef6400ce2bfbc63299a012926417b5fb402997` — calendar safety fix.
- PR [#9](https://github.com/Okkar06/Okkar-Jr-Trading/pull/9) — merged.

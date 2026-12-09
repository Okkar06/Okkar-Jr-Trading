# 018 - Data layer: CSV cleaning rules, UTC BarStore (ROADMAP 4)

## Summary
- **The CSV source enforces documented cleaning rules** (module docstring of `trading_bot/data/csv_source.py`). A bad file raises `ValueError`; nothing is dropped or repaired. New rules:
  - a file with **several symbols** and no symbol filter is rejected;
  - **duplicate timestamps** are rejected, including the same instant written with different offsets;
  - a missing required column is rejected;
  - an unparseable value names its CSV line;
  - symbols are upper case.

  The existing rules stay: aware timestamps, finite and consistent OHLCV, sorted output.
- **`BarStore` stores UTC.** Keys are fixed-width UTC ISO strings, so text order matches time order. This fixes a bug: range queries compared raw ISO strings with mixed offsets, which can be wrong. Naive timestamps are refused, loaded bars get an aware **UTC `datetime`** back, symbols are upper case, and each call opens and **closes its own connection**, so the file is never left locked.
- **Tiger data source:** typed to the `DataSource` protocol. It still fails closed (`NotImplementedError`), with `TODO(verify tigeropen)` for the bars API, intervals, time zone and limits.

Not a safety item.

## Branch
`feat/data-layer`, stacked on `feat/clock-calendar` (item 3) → ….

## Files changed
- `trading_bot/data/csv_source.py`: the cleaning-rule docstring, `REQUIRED_COLUMNS`, the mixed-symbol and duplicate checks, and the `_parse_row` helper.
- `trading_bot/data/storage.py`: UTC keys, per-call connections, datetime round trip.
- `trading_bot/data/tiger_source.py` and `trading_bot/data/base.py`: type hints and docs only.
- `tests/unit/test_data_layer.py` (new, 15 tests).
- `tests/unit/test_data_regime_review.py`: removed the `store.connection.close()` line, because `BarStore` no longer keeps an open connection. No assertion changed.
- `ARCHITECTURE.md` (data step) and `docs/ROADMAP.md` (4 → in review).

## Why
ROADMAP 4 and AUDIT (mixed symbols and duplicate bars would silently corrupt
indicators; the BarStore range query compared ISO strings across offsets and
left the connection open).

## How to test
```
pytest -q tests/unit/test_data_layer.py tests/unit/test_data_regime_review.py
pytest -q --cov=trading_bot --cov-report=json:coverage.json --cov-fail-under=80
python scripts/check_coverage_floors.py coverage.json
ruff check . && ruff format --check . && mypy trading_bot && pre-commit run --all-files
bandit -r trading_bot -ll && pip-audit && gitleaks dir . --redact=100 --no-banner
```

## Check results
- ruff check: PASS
- ruff format --check: PASS
- mypy trading_bot: PASS (51 files)
- pytest: PASS, 415 passed (402 + 13 new; the parametrized tests count 15 cases). Coverage 87.80%; `data/csv_source.py`, `data/storage.py` and `data/tiger_source.py` are all at 100%.
- Per-module floors: PASS (unchanged).
- bandit -ll: PASS
- pip-audit: PASS
- gitleaks `dir .`: no leaks found
- Backtest CLI smoke test: runs.

## Safety-critical?
No. The changes make bad data fail earlier and louder. Every safety test passes unchanged.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs
- [x] New inputs validated; YAML safe_load; no eval/exec/pickle (CSV strictly validated; SQL uses parameters only)
- [x] Network calls have timeouts and use allowlisted hosts (n/a; the Tiger source is disabled)
- [x] Logs mask sensitive values (n/a)
- [x] New dependencies justified and pip-audit clean (none)
- [x] bandit and gitleaks clean

## Known limitations / TODOs
- An existing `bars` SQLite cache written by the old code has offset-dependent keys. No such cache is part of the repo; delete any local one (it's only a cache).
- `CSVDataSource.bars(symbol)` and the `DataSource` protocol (`bars(symbol, timeframe, start, end)`) still have different signatures. The paper loop (item 13) will choose one interface when it wires a live feed.
- Regular-session filtering of bars belongs to the spec engine (item 10: "regular-session bars only for the opening range").

## Commits
- `feat(data): strict CSV cleaning rules and UTC bar store`, the commit that adds this file.

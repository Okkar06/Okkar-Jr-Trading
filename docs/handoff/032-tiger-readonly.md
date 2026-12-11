# 032 - SAFETY-CRITICAL CHANGE: Tiger read-only access and the account-type check (ROADMAP 19)

The human pre-approved the plans for items 12-20 on 2026-12-11. Item 19 has no order path; it is labelled SAFETY-CRITICAL because the account check decides whether the bot may start.

## Summary
- **Every tigeropen call was checked against the installed source** (tigeropen 3.9.5, `.venv/Lib/site-packages/tigeropen`). The list is in the module docstrings of `trading_bot/execution/tiger.py` and `trading_bot/data/tiger_source.py`. Nothing was invented.
- **`TigerBroker.connect(settings, mode)`** (`execution/tiger.py`):
  - builds the client config with `get_client_config(private_key_path=, tiger_id=, account=, timeout=15)`. The account comes from `TIGER_PAPER_ACCOUNT` or `TIGER_LIVE_ACCOUNT` by mode. The private key path must be **outside the repository**, and the bot never opens the key; the SDK does;
  - **account-type check, fail closed:** the account must match the mode by the SDK's own rule (`AccountUtil.is_paper_account`: all digits and at least 17 long). It must also be in `get_managed_accounts()` for these credentials, with status `Funded` or `Open`. Otherwise `TigerAccountError` and the bot refuses to start. A wrong-type account is refused before any request;
  - live mode still needs `LIVE_TRADING=true` and `--confirm-live`. `read_only=True` (used by `check-account`) builds the broker with live trading off, so it can never trade;
  - reads `account_summary()` (net liquidation, cash, buying power; the SDK's `inf` placeholders are refused) and US stock `positions()`;
  - SDK errors become `TigerAccountError` with only the error type: no account id, no tiger id, and the original exception is dropped.
- **`TigerDataSource`** (`data/tiger_source.py`):
  - `bars()` calls `QuoteClient.get_bars` for 1/5/15-minute bars, unadjusted (`QuoteRight.NR`), with millisecond times. Rows are validated with the same rules as CSV bars (the new shared `check_ohlcv`). Bars outside the window, other symbols and duplicate times are refused; at most 1,000 bars per request;
  - **`bars()` stays disabled** until `bar_time` is set to `"open"` or `"close"`. The source doesn't say whether Tiger's `time` marks a bar's open or its close, and guessing wrong would shift every signal by a bar;
  - `halted()` maps `get_stock_briefs` status: NORMAL is not halted, HALTED or DELIST is halted, and anything else or an error is `None` (unknown), which blocks entries.
- **Order placement is unchanged: disabled.** `execute()` still verifies the ApprovedOrder, then refuses.
- **CLI:** `trading-bot check-account [--mode paper|live]` runs the check read-only and prints a summary with the account masked (`****1234`); it exits 2 with "Refused: ..." on any problem. `trading-bot live` now runs the live account check before reaching the still-disabled order guard.
- **Only these two modules import tigeropen**, enforced by a source-scan test. mypy treats tigeropen as untyped.
- **Optional read-only paper tests** (`tests/integration/test_tiger_paper.py`, marker `tiger_paper`) are skipped unless `TIGER_PAPER_TESTS=1`, and never place orders. One prints recent AAPL 1-minute rows so you can settle the bar-time question.
- **ROADMAP cleanup:** items 0.8-18 are marked done (all merged); 19 is in review.

## Branch
`feat/tiger-readonly`, from `main` (after item 18).

## Files changed
- `trading_bot/execution/tiger.py` and `trading_bot/data/tiger_source.py` (rewritten from stubs); `trading_bot/data/csv_source.py` (`check_ohlcv` shared, same rules); `trading_bot/main.py` (`check-account`, live account check); `pyproject.toml` (mypy override for tigeropen, the `tiger_paper` marker).
- New tests: `tests/safety/test_tiger_readonly.py` (47, with fake SDK clients, no network) and `tests/integration/test_tiger_paper.py` (3, skipped by default).
- `ARCHITECTURE.md`, `docs/ROADMAP.md`.
- The old stub tests (`test_tiger_adapter_remains_disabled_until_sdk_is_verified`, `test_tiger_data_source_fails_closed_until_verified`) still pass unchanged: an unconnected broker and an unverified data source still refuse.

## How to test
```
pytest -q tests/safety/test_tiger_readonly.py
pytest -q --cov=trading_bot --cov-report=json:coverage.json --cov-fail-under=80
python scripts/check_coverage_floors.py coverage.json
ruff check . && ruff format --check . && mypy trading_bot && pre-commit run --all-files
bandit -r trading_bot -ll && pip-audit && gitleaks dir . --redact=100 --no-banner
```
On your machine, with `TIGER_ID`, `TIGER_PAPER_ACCOUNT` and `TIGER_PRIVATE_KEY_PATH` in `.env`:
```
trading-bot check-account --mode paper
TIGER_PAPER_TESTS=1 pytest -q -m tiger_paper -s
```

## Check results
- ruff check: PASS
- ruff format --check: PASS
- mypy trading_bot: PASS (59 files)
- pytest: PASS, 851 passed, 3 skipped (the optional paper suite). Coverage 95.73%; `execution/tiger.py` 95.4%, `data/tiger_source.py` 91.7%.
- Per-module floors: PASS. risk 96.09%, execution 97.16%, stages 98.48%, fees.py 95.49%, sizing.py 100%.
- bandit -ll: PASS
- pip-audit: PASS
- gitleaks `dir .`: no leaks found (test ids are fake placeholders)
- pre-commit run --all-files: PASS

## Safety-critical?
**Yes** (startup account check). What could go wrong, and what covers it:
- **Paper mode runs against a live account, or the reverse.** Covered by `test_the_account_type_must_match_the_mode`; refused before any request.
- **A closed, pending or foreign account is used.** Covered by `test_inactive_accounts_are_refused` (6 statuses) and `test_an_account_these_credentials_dont_manage_is_refused`.
- **An SDK error is treated as success, or leaks ids.** `test_sdk_errors_fail_closed_without_details`.
- **The private key sits in the repo.** `test_a_private_key_inside_the_repo_is_refused`.
- **Bad market data is used.** `test_bad_tiger_bars_fail_closed` (8 cases), `test_bad_bar_requests_are_refused`, and bars stay disabled until the bar time is verified.
- **An unknown halt status counts as "not halted".** `test_halt_status_is_unknown_on_errors_or_no_data`.
- **An order reaches Tiger.** `test_orders_stay_disabled`; a read-only live connection can't pass the live guards.
- **tigeropen spreads through the code.** `test_only_the_tiger_modules_import_tigeropen`.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs (fake placeholder ids only)
- [x] New inputs validated (Tiger responses are untrusted: strict shapes, finite numbers, aware times)
- [x] Network calls have timeouts and use allowlisted hosts (15 s timeout; Tiger's own hosts chosen by the SDK)
- [x] Logs mask sensitive values (errors carry only the error type; the CLI masks the account)
- [x] New dependencies justified and pip-audit clean (none; tigeropen was already the `broker` extra)
- [x] bandit and gitleaks clean

## Open TODO(verify tigeropen) items for the human (needed before item 20)
1. **Bar time:** does `get_bars` `time` mark the bar's open or close? Run the paper suite with `-s`, compare one printed minute with a chart, then pass `bar_time="open"` or `"close"`.
2. **Paper account status:** which status does a working paper account report? Only `Funded` and `Open` are accepted (`ACTIVE_STATUSES`).
3. **`AccountProfile.account_type` values:** parsed by the SDK but undocumented; not used.
4. **Bar request limits:** maximum `limit` per request and rate limits; capped at 1,000 bars.
5. **Order-side items, unchanged:** fractional orders and precision; shortability and earnings; settlement and day-trading limits.

## Known limitations
- **No live feed in the loop yet.** A Tiger `BarFeed` for the paper loop needs item 1 above settled, and real-time US data is a paid subscription.
- **No headline source.** The premarket check still has none (`tigeropen.news` exists but wasn't checked here).

## Commits
- `feat(tiger): read-only account check, assets, positions, bars and halt status`, the commit that adds this file.

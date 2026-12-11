# 029 - SAFETY-CRITICAL CHANGE: promotion report and deposit ledger (ROADMAP 16)

The human pre-approved the plans for items 12-20, including this SAFETY item, on 2026-12-11 ("the rest of the items I approved all"). The plan was:
- drawdown as a fraction everywhere;
- Decimal money in the report and the ledger;
- report-only, enforced by a scan;
- a test for every criterion at its boundary.

No stage, fee or promotion values changed.

## Summary
- **`promotion_report` (`trading_bot/stages/promotion.py`):**
  - **Drawdown is a fraction** (`max_drawdown`, 0..1), the same unit as `stages.yaml` and `risk_limits.yaml`. AUDIT #22: the old `max_drawdown_pct` took percent and compared it with `0.15 * 100`, so passing `0.2` meaning 20% passed. Values outside 0..1, and NaN or inf, are refused.
  - **Money is Decimal:** `net_pnl`, daily P&L, and live and paper P&L. Floats are converted through `str` so binary noise never decides a criterion. Bools are refused.
  - **It reads the strict `StagesConfig`** (`load_stages`) instead of raw YAML.
  - **Live vs paper tolerance** is now `live >= paper - |paper| * tolerance`. The old `paper * (1 - tolerance)` was wrong for a paper loss: with paper at -100, it required -95 rather than -105. Giving only one of `live_pnl` and `paper_pnl` is refused.
  - **The output** adds `current_stage` and `action: "report only: the bot never moves money or changes stages"`. It never writes a file.
- **`StageLedger` (`trading_bot/stages/ledger.py`):**
  - amounts are stored as exact decimal text, and `external_cash_flow()` returns a `Decimal`;
  - dates must be ISO dates, and amounts positive and finite;
  - stage records are validated: drawdown a fraction, end not before start, non-negative trades and fees, result `PASS` or `FAIL`;
  - each call opens and closes its own connection;
  - a database with the old `REAL` columns is refused instead of being read with rounding;
  - new `stage_history()`; the `.db` attribute is gone.
- **CLI `promotion_report`:** `--max-drawdown` takes a fraction, replacing `--max-drawdown-pct`. Money arguments are read as exact text. Invalid input exits 2 with "Refused: ...".

## Branch
`feat/stages-promotion`, from `main` (after item 15).

## Files changed
- `trading_bot/stages/promotion.py` and `trading_bot/stages/ledger.py` (rewritten); `trading_bot/main.py` (CLI arguments).
- New: `tests/safety/test_promotion_report.py` (45).
- **Unit test updated for the new units and API:** `tests/unit/test_strategies_stages.py`.
  - The promotion calls now pass `max_drawdown=0.2` and `0.05` instead of `max_drawdown_pct=20` and `5`.
  - The ledger tests use `stage_history()` instead of the removed `.db`, and drawdown `0.02` instead of `2.0`.
  - Same scenarios, same expected results; it is a unit test, not a safety test.
- `ARCHITECTURE.md` (step 7) and `docs/ROADMAP.md` (16 → in review).

## How to test
```
pytest -q tests/safety/test_promotion_report.py tests/unit/test_strategies_stages.py
pytest -q --cov=trading_bot --cov-report=json:coverage.json --cov-fail-under=80
python scripts/check_coverage_floors.py coverage.json
ruff check . && ruff format --check . && mypy trading_bot && pre-commit run --all-files
bandit -r trading_bot -ll && pip-audit && gitleaks dir . --redact=100 --no-banner
```
Revert test: `git stash push -- trading_bot/stages/promotion.py trading_bot/stages/ledger.py` makes 30 of the 45 tests fail. Restore with `git stash pop`.

## Check results
- ruff check: PASS
- ruff format --check: PASS
- mypy trading_bot: PASS (58 files)
- pytest: PASS, 785 passed (740 + 45). Coverage 96.35%.
- Per-module floors: PASS. risk 96.09%, execution 97.33%, **stages 98.48%**, fees.py 95.49%, sizing.py 100%.
- Revert test: fails as expected.
- bandit -ll: PASS (fixed `PRAGMA` queries, no SQL built from strings)
- pip-audit: PASS
- gitleaks `dir .`: no leaks found
- pre-commit run --all-files: PASS

## Safety-critical?
**Yes.** This report is what the human reads before adding money. What could go wrong, and what covers it:
- **A unit mix-up passes a bad drawdown.** Covered by `test_drawdown_is_a_fraction_not_a_percent`, plus the boundary test at exactly 15% and one ten-thousandth over.
- **Any criterion is wrong at its edge.** `test_every_criterion_passes_at_its_limit` covers the pass side, and `test_each_criterion_fails_just_past_its_limit` (6 cases) checks that exactly one criterion fails.
- **The live/paper check is wrong for losses.** `test_live_must_stay_within_the_paper_tolerance` (5 cases, including negative P&L).
- **Float rounding decides "profit".** Covered by `test_money_is_exact` and `test_ledger_amounts_are_exact`: ten deposits of 0.1 minus 0.3 equals exactly 0.7.
- **Funds are added after recent losses or in drawdown.** Covered by `test_recent_losses_block_adding_funds_over_the_configured_window_only` and `test_drawdown_now_blocks_adding_funds`.
- **The bot changes stages, moves money or writes config.** `test_the_stages_package_never_writes_files_or_changes_state` is a source scan: no file writes, deletes, network or subprocess. `test_the_report_leaves_every_config_file_unchanged` checks the bytes.
- **Bad input gives a report anyway.** `test_invalid_inputs_give_no_report` (8 cases) and the CLI exit code 2.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs
- [x] New inputs validated (amounts, dates, fractions, counts); parameterized SQL only; no eval/exec/pickle
- [x] Network calls have timeouts and use allowlisted hosts (no network)
- [x] Logs mask sensitive values (n/a)
- [x] New dependencies justified and pip-audit clean (none)
- [x] bandit and gitleaks clean

## Known limitations / TODOs
- **No automatic inputs.** The report takes its numbers from arguments. Feeding them from the paper account and the decision log is item 17 (end-of-day review).
- **An existing float ledger is refused.** It must be moved aside and its records re-entered; there was no ledger with real data in the repo.
- **`--max-drawdown-pct` is gone.** Scripts that used it must switch to `--max-drawdown 0.15`.

## Commits
- `feat(stages): report-only promotion with fraction drawdown, decimal money and an exact ledger`, the commit that adds this file.

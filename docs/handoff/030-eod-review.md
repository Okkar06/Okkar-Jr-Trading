# 030 - End-of-day review from real paper state (ROADMAP 17)

Pre-approved by the human on 2026-12-11 (items 12-20). Not a SAFETY item: the review only reads.

## Summary
- **`trading_bot/review/report.py`** (rewritten). `build_review(state_dir, day)` builds a `Review` for one New York date from a paper session's own files.
  - **From the decision log (`decisions.jsonl`):**
    - trades: each entry FILL is paired with the next EXIT of the same symbol, using the bar times, exact fill prices and quantities, and both fees. P&L is Decimal and net of fees;
    - skips, counted by reason;
    - alerts.
  - **From the saved paper account and risk state:** open positions and the kill switch (with its reason). When the risk state's trading date is the review date, the paper account's P&L for the day is cross-checked against the log.
  - **"What went wrong" lists:**
    - alerts;
    - the kill switch;
    - positions still open;
    - an entry without an exit, or an exit without an entry;
    - unreadable log lines (counted, never guessed);
    - a missing or unreadable state file;
    - a P&L mismatch between the log and the paper account.
  - **`render`** follows the ui skill: ET times, units, net of fees, money with explicit +/- signs (never color alone), and a trades table. `to_dict` gives the same data as JSON.
- **The paper loop logs structured fills.** FILL and EXIT records now carry `bar_time`, `side`, `quantity`, `fill_price`, `fee` and `client_order_id`, instead of a string of the result. A FILL also carries the `strategy`.
- **CLI:** `trading-bot review [--date YYYY-MM-DD] [--state-dir data] [--output FILE] [--json]`. The date defaults to today in New York, read through the `SystemClock`. A bad date exits 2. It replaces the placeholder that wrote an empty report.

## Branch
`feat/eod-review`, from `main` (after item 16).

## Files changed
- `trading_bot/review/report.py` (rewritten), `trading_bot/paper_loop.py` (structured fill fields), `trading_bot/main.py` (review CLI).
- New: `tests/unit/test_review.py` (7, including one end to end through a replayed paper session).
- `tests/unit/test_data_regime_review.py`: the old placeholder review test is removed. It tested the removed `write_review(trades=..., net_pnl=...)` signature, and the new tests cover the same output and more. It was a unit test, not a safety test.
- `ARCHITECTURE.md` (new "End-of-day review" section) and `docs/ROADMAP.md` (17 → in review).

## How to test
```
pytest -q tests/unit/test_review.py
pytest -q --cov=trading_bot --cov-report=json:coverage.json --cov-fail-under=80
python scripts/check_coverage_floors.py coverage.json
ruff check . && ruff format --check . && mypy trading_bot && pre-commit run --all-files
bandit -r trading_bot -ll && pip-audit && gitleaks dir . --redact=100 --no-banner
```
To try it: `trading-bot paper --replay <csv> --state-dir data/replay`, then `trading-bot review --date <that day> --state-dir data/replay`.

## Check results
- ruff check: PASS
- ruff format --check: PASS
- mypy trading_bot: PASS (58 files)
- pytest: PASS, 791 passed. Coverage 96.27%; `review/report.py` 91.3%.
- Per-module floors: PASS. risk 96.09%, execution 97.60%, stages 98.48%, fees.py 95.49%, sizing.py 100%.
- bandit -ll: PASS
- pip-audit: PASS
- gitleaks `dir .`: no leaks found
- pre-commit run --all-files: PASS

## Safety-critical?
No. It only reads. What could go wrong, and what covers it:
- **The review shows numbers that differ from the account.** `test_review_matches_the_paper_account_to_the_cent` checks net P&L against the paper account's daily P&L, and fees against total fees.
- **A tampered or corrupt log goes unnoticed.** `test_a_tampered_log_disagrees_with_the_paper_account`: the mismatch and the unreadable lines are both listed.
- **Problems are hidden.** `test_review_reports_open_positions_kill_switch_and_alerts`.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs
- [x] New inputs validated (log lines are untrusted: strict shapes, finite numbers, aware times; the state files go through their strict loaders)
- [x] Network calls have timeouts and use allowlisted hosts (no network)
- [x] Logs mask sensitive values (the report holds symbols, prices, fees and reasons only)
- [x] New dependencies justified and pip-audit clean (none)
- [x] bandit and gitleaks clean

## Known limitations / TODOs
- **Fills only.** Trades are paired from the paper loop's FILL and EXIT records. Partial exits aren't produced by the loop today; if they are added, pairing must change.
- **The cross-check needs the same day.** It runs only when the risk state's trading date is the review date, because the paper account holds only the latest day's P&L.
- **Not sent automatically.** The review is not sent to Telegram; the loop could send the summary line at the close later.

## Commits
- `feat(review): end-of-day review from the decision log and paper state`, the commit that adds this file.

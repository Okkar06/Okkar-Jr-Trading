# 034 - SAFETY-CRITICAL CHANGE: guarded live orders (ROADMAP 20), fetch-bars, deployment guide

The human asked on 2026-12-11: "just do the 20 first and add also env.example to know what secrets I need to add and for deployment what do i need to do?". The roadmap required the human to verify every `TODO(verify tigeropen)` **before** item 20. Because of that, the code is built behind a lock that the human opens: `trading_bot/config/live_verification.yaml`, which ships all `false`. No real order is possible until the human has done that verification. Claude never ran live mode.

## Summary
- **`TigerBroker.execute(order, price)`** (`execution/tiger.py`) places a real US-stock market order. Every call was checked against the tigeropen 3.9.5 source: `stock_contract(symbol, "USD")`, `market_order(account, contract, action, quantity)` (MKT, DAY), `Order.user_mark`, `place_order`, `get_order(account=, id=)` and `cancel_order(account=, id=)`.
  - **Every lock must be open** (`live_order_blockers()` lists any that aren't):
    1. a signed, genuine ApprovedOrder;
    2. live mode;
    3. `LIVE_TRADING=true` and `--confirm-live`;
    4. a passed live account check;
    5. `live_verification.yaml` with all 7 items true and `verified_by` and `verified_on` filled in. An unreadable or invalid file counts as nothing verified.
  - **Long only, whole shares:** buy and sell only; shorts, covers and fractional quantities never reach Tiger.
  - **The fill:** the bot polls `get_order` every 0.5 s. After 30 s it cancels, then reads the final fill. A partial fill is kept; no fill is `TigerOrderError`.
  - **Unclear outcomes raise `TigerOrderUncertain`:** `place_order` erroring, no order id, a cancel that fails, an order still open after the cancel, or an unreadable filled quantity or price.
  - `require_live_guards()` now passes only when every lock is open.
- **`TigerLiveBroker`** (`execution/tiger_live.py`) is a PaperBroker for live sessions. The stops, trailing stops, flatten and every risk check are the paper ones.
  - **Before sending anything** it checks: buy only without a position; sell only up to the held quantity; cash covers the order plus 2%.
  - **After Tiger fills,** it books exactly what Tiger filled at Tiger's price through the new `PaperBroker.book_external_fill`. That method takes only a genuine, unused ApprovedOrder, and at most its quantity. It keeps the ApprovedOrder safety test (`_fill` only inside `paper.py`) passing unchanged.
  - **Unclear outcomes** call `on_uncertain`; the session turns the kill switch on and alerts. The order is marked executed, so it is never resent.
  - `position_mismatches()` compares the bot's saved live positions with Tiger's.
- **`trading-bot live --confirm-live [--stage "Stage 3"] [--state-dir data/live] [--no-news-check]`**:
  - connects, runs the live account check, and runs `require_live_guards()`;
  - then runs the same session as `paper` (`_feed_session`, shared) with `TigerLiveBroker`;
  - trades at most the live stage's starting equity, and no more than Tiger's cash;
  - any position mismatch with Tiger at start turns the kill switch on;
  - the review goes to `reports/end-of-day-live-<date>.md`.
- **The paper loop** passes `live_mode` to `TradeExecutor.enter`, so the live fractional rules apply. `open_paper_broker` and `build_paper_loop` take a `broker_factory`.
- **`trading-bot fetch-bars --symbol S --start D --end D [--timeframe 1min]`** downloads regular-session bars from Tiger, one day per request, through the validated `TigerDataSource`. It writes a CSV that `validate-strategy` reads and lists days without bars. Validation needs about 32 trading days, and nothing could fetch them before.
- **`.env.example`** is rewritten: every setting, grouped by what needs it, with comments on their own lines. The parser doesn't strip comments at the end of a line, so inline comments would have become part of the values; a new test loads the file through the real parser.
- **`docs/DEPLOYMENT.md`**: the step-by-step setup from installing to paper trading, Task Scheduler, stages, the live checklist, and troubleshooting.

## Branch
`feat/tiger-live-orders`, from `main` (after handoff 033).

## Files changed
- `trading_bot/execution/tiger.py` (order path, checklist), new `trading_bot/execution/tiger_live.py`, `trading_bot/execution/paper.py` (`book_external_fill`), `trading_bot/execution/paper_state.py` (`broker_factory`), `trading_bot/paper_loop.py` (`broker_factory`, `live_mode`), `trading_bot/main.py` (`live` session, `fetch-bars`), new `trading_bot/data/fetch.py`.
- New: `trading_bot/config/live_verification.yaml` (all false), `docs/DEPLOYMENT.md`; rewritten `.env.example`.
- New tests: `tests/safety/test_tiger_live_orders.py` (39), `tests/unit/test_fetch_bars.py` (4), `tests/unit/test_env_example.py` (2). **No existing test was changed.**
- `ARCHITECTURE.md` (step 6) and `docs/ROADMAP.md` (19 done; 20 in review, locked until the checklist).

## How to test
```
pytest -q tests/safety/test_tiger_live_orders.py tests/unit/test_fetch_bars.py tests/unit/test_env_example.py
pytest -q --cov=trading_bot --cov-report=json:coverage.json --cov-fail-under=80
python scripts/check_coverage_floors.py coverage.json
ruff check . && ruff format --check . && mypy trading_bot && pre-commit run --all-files
bandit -r trading_bot -ll && pip-audit && gitleaks dir . --redact=100 --no-banner
```
Revert test: `git stash push -- trading_bot/execution/tiger.py` makes the live-order tests fail to import.

## Check results
- ruff check: PASS
- ruff format --check: PASS
- mypy trading_bot: PASS (63 files)
- pytest: PASS, 908 passed, 3 skipped. Coverage about 95%; `execution/tiger.py` 96.6%, `execution/tiger_live.py` 91.6%.
- Per-module floors: PASS. risk 96.09%, execution 96.69%, stages 98.48%, fees.py 95.49%, sizing.py 100%.
- bandit -ll: PASS
- pip-audit: PASS
- gitleaks `dir .`: no leaks found
- pre-commit run --all-files: PASS

## Safety-critical?
**Yes: real money.** What could go wrong, and what covers it:
- **An order with any lock closed.** `test_no_order_reaches_tiger_with_any_lock_closed` (5 locks; nothing is sent), `test_only_approved_orders_reach_tiger`, `test_the_checklist_unlocks_only_when_complete`, and `test_an_unreadable_checklist_counts_as_nothing_verified` (5 bad files count as locked).
- **The bot opens its own lock.** `test_the_bot_never_writes_the_checklist`.
- **Shorts, fractional or oversize orders.** Covered by `test_shorts_and_fractional_orders_never_reach_tiger` and `test_bad_orders_are_refused_before_tiger` (no position, no cash, short).
- **A lost or double order.** `test_unclear_outcomes_raise_uncertain` (7 cases), `test_an_unclear_outcome_trips_the_kill_switch_and_is_never_resent`, and `test_a_fill_that_cannot_be_booked_trips_the_kill_switch`.
- **The bot's books differ from Tiger.** Covered by `test_fills_are_booked_at_tigers_price_and_quantity` (partial fills included), `test_position_mismatches`, and the startup check in `_feed_session`.
- **A slow order hangs.** `test_a_slow_order_is_cancelled_and_a_partial_fill_kept`.
- **The full path.** `test_executor_round_trip_through_the_live_broker`: risk engine, ApprovedOrder, a Tiger buy, the stop, a Tiger sell.
- **Starting live too easily.** Covered by `test_live_without_both_guards_never_connects` and `test_live_with_an_incomplete_checklist_refuses`.
- No limits, fees, stages or promotion criteria changed.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs (fake ids only)
- [x] New inputs validated (Tiger order states are untrusted; strict checklist schema; yaml.safe_load)
- [x] Network calls have timeouts and use allowlisted hosts (SDK timeout 15 s; a 30 s fill deadline)
- [x] Logs mask sensitive values (errors carry only order ids and error types)
- [x] New dependencies justified and pip-audit clean (none)
- [x] bandit and gitleaks clean

## Known limitations
- **The ledger uses `fees.yaml`, not Tiger's actual charges.** The live ledger books fees from the fee model. The `fees_match` checklist item covers this; a daily comparison with Tiger's assets is not automated.
- **Simulated exits.** Stops and targets are watched by the bot on bar data and sent as market orders. They are not resting orders at Tiger, so if the bot stops, positions are unprotected until it restarts (the flatten runs only while it runs).
- **No real-account check yet.** The order code has only run against fakes, which is why the checklist exists. First live use: the smallest stage, watched.

## Commits
- `feat(live): locked live orders through tiger, fetch-bars, env example and deployment guide`, the commit that adds this file.

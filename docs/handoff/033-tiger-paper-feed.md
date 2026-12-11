# 033 - Paper trading on live Tiger bars (ROADMAP 19, continued)

Requested by the human on 2026-12-11: "finish the code for all the necessary things first; I will set up the secrets slowly afterwards". Items 12-20 were pre-approved.

## Summary
- **`TigerBarFeed`** (`trading_bot/data/tiger_feed.py`) implements the paper loop's `BarFeed` on top of `TigerDataSource`.
  - Each poll requests only bars that can have completed since the last one returned. A 5-second poll therefore costs one request per symbol per bar, not per poll.
  - On a request error, that symbol gets no bars this poll. Its data turns stale, so the risk engine refuses entries and the dashboard shows "stale".
  - Bars never go backwards. A gap becomes a missing bar, which the loop already refuses to enter on.
  - `halted()` passes Tiger's status through. Unknown means `None`, which blocks entries.
- **`TigerHeadlines`** (`trading_bot/data/tiger_news.py`) is the premarket check's headline source: titles from the last 24 h, via `NewsClient.get_stock_news(symbol, lang, page_count, page_size)`, checked against the tigeropen 3.9.5 source. Errors raise, which the premarket job turns into SKIP.
- **`PaperLoop.warm_up(symbol, bars)`** feeds the session's earlier bars to the indicators, logged as WARMUP, without trading on them. A session started or restarted mid-day no longer begins with empty indicators.
- **`trading-bot paper`** (without `--replay`) runs today's session on live Tiger bars:
  1. fees configured, a paper stage, and `TIGER_BAR_TIME` set to `open` or `close`;
  2. the Tiger paper account check (item 19);
  3. the premarket news check on Tiger headlines with the configured LLM (`--no-news-check` skips it; a missing LLM key means SKIP for every symbol, as before);
  4. warm-up from 09:30 ET;
  5. `run_session` until 10 minutes after the close, with Telegram alerts and `/status` and `/kill` when configured;
  6. the end-of-day review is written to `reports/`, and the summary is sent to Telegram.

  Orders are simulated by the PaperBroker; nothing is sent to Tiger. A holiday or a finished session exits 0 with a note.
- **Refusals keep the existing contract.** Anything missing raises `RuntimeError("Refused: ...; no orders were submitted.")`, as `paper` always has.
  - My first version exited with code 2 instead. That needed a change to the item 13 safety test `test_cli_paper_without_a_feed_still_refuses`, and the permission system blocked it (rule 10).
  - So the code now meets the test, which is unchanged.
  - **Decision for the human:** that test calls `Settings.from_env()` unpatched. Once your `.env` has the Tiger secrets and `TIGER_BAR_TIME`, it would try to start a real session instead of refusing. Before then, please allow updating it to patch the settings: same assertion, no `.env`.
- **Settings:** `tiger_bar_time` (`TIGER_BAR_TIME`, `open` or `close`, empty means unset); `.env.example` documents it.

## Branch
`feat/tiger-paper-feed`, from `main` (after item 19).

## Files changed
- New: `trading_bot/data/tiger_feed.py`, `trading_bot/data/tiger_news.py`, `tests/safety/test_tiger_paper_feed.py` (12, including a full simulated `trading-bot paper` session with fake Tiger clients).
- `trading_bot/paper_loop.py` (`warm_up`), `trading_bot/main.py` (`_paper_live`, `--no-news-check`, `--state-dir` default per mode), `trading_bot/config/settings.py`, `.env.example`, `ARCHITECTURE.md`.
- `tests/safety/test_tiger_readonly.py` (new in item 19): the tigeropen-import scan now allows any `data/tiger_*.py`, as the broker skill states.

## How to test
```
pytest -q tests/safety/test_tiger_paper_feed.py
pytest -q --cov=trading_bot --cov-report=json:coverage.json --cov-fail-under=80
python scripts/check_coverage_floors.py coverage.json
ruff check . && ruff format --check . && mypy trading_bot && pre-commit run --all-files
bandit -r trading_bot -ll && pip-audit && gitleaks dir . --redact=100 --no-banner
```
On your machine, once set up: `trading-bot paper` during market hours (`--no-news-check` if no LLM key yet), with `trading-bot dashboard` in a second terminal.

## Check results
- ruff check: PASS
- ruff format --check: PASS
- mypy trading_bot: PASS (61 files)
- pytest: PASS, 863 passed, 3 skipped. Coverage 95.42%; `tiger_feed.py` 95.2%, `tiger_news.py` 93.8%, `main.py` 89.3%.
- Per-module floors: PASS. risk 96.09%, execution 97.16%, stages 98.48%, fees.py 95.49%, sizing.py 100%.
- bandit -ll: PASS
- pip-audit: PASS
- gitleaks `dir .`: no leaks found
- pre-commit run --all-files: PASS

## Safety-critical?
It runs the paper loop on live data; no real orders. What could go wrong, and what covers it:
- **Trading on old or missing data.** Feed errors give no bars, so the data goes stale and entries stop. Covered by `test_errors_give_no_bars_and_turn_the_data_stale` and `test_only_completed_bars_are_returned_once_each`.
- **Trading on warm-up bars.** `test_warm_up_feeds_indicators_without_trading`.
- **Starting without the bar-time check, credentials or the right account.** Covered by `test_paper_without_the_bar_time_refuses`, `test_paper_without_tiger_credentials_refuses` and the item 13 safety test, unchanged.
- **Unknown halt status allows trading.** The end-to-end test first failed for exactly this reason (an unknown halt blocked the entry), then passed with "not halted".
- **Rate limits.** `test_polls_between_bars_send_no_request`.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs
- [x] New inputs validated (bars through TigerDataSource; headline titles only, cleaned again by the LLM client)
- [x] Network calls have timeouts and use allowlisted hosts (Tiger's SDK with the 15 s timeout; LLM hosts allowlisted)
- [x] Logs mask sensitive values (feed errors log the error type only)
- [x] New dependencies justified and pip-audit clean (none)
- [x] bandit and gitleaks clean

## Known limitations
- **Prior-day indicators** (PRIOR_DAY_HIGH/LOW) have no value in a live session, because warm-up loads today only. Strategies using them don't signal (fail closed).
- **One session per run.** Run `trading-bot paper` each trading day, for example from Task Scheduler at 09:00 ET.

## Commits
- `feat(paper): paper trading on live tiger bars with warm-up and tiger headlines`, the commit that adds this file.

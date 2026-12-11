# Setting up and running Okkar Jr Trading

This is the checklist for getting from "the code is done" to paper trading, and later to live trading. Do the steps in order. Each step says how to check it worked.

All commands run from the project folder in a terminal, with the project's virtual environment active (`.venv\Scripts\activate` on Windows). `trading-bot` is the bot's command; `python -m trading_bot.main` does the same thing.

## What you need

| Thing | Needed for | Where it comes from |
|---|---|---|
| A computer that stays on during US market hours (9:30 to 16:00 New York time) | everything | your PC, or a small always-on machine or cloud server |
| Python 3.11 and `uv` | everything | python.org and the uv installer |
| Tiger developer id, RSA private key, paper account id | paper trading on live prices | Tiger OpenAPI developer portal |
| Tiger live account id | live trading only | your Tiger account |
| Tiger real-time US market data (OpenAPI) | live prices without delay | a paid Tiger subscription; ask Tiger for the price |
| OpenAI or xAI API key | the premarket news check (optional) | platform.openai.com or console.x.ai |
| Telegram bot token and chat id | alerts, `/status`, `/kill` (optional) | @BotFather in Telegram |

## Step 1: install

```
uv venv --python 3.11 .venv
uv pip install --python .venv/Scripts/python.exe -e ".[dev,data,ai,broker,schedule,dashboard]"
.venv\Scripts\activate
pytest -q
```
Check: the tests end with "passed" and no "failed".

## Step 2: create your `.env`

1. Copy `.env.example` to `.env` in the same folder.
2. Fill in values as you get them; empty means "not set yet". Every line is explained in the file.
3. Never share `.env` and never commit it (git already ignores it).

## Step 3: Tiger credentials

1. In the Tiger OpenAPI developer portal, register as a developer. Note your **tiger_id**, generate an **RSA key pair**, and upload the public key as the portal tells you.
2. Save the **private key** file **outside this project folder**, for example `C:\Users\you\keys\tiger_private.pem`. The bot refuses a key stored inside the project.
3. In `.env`, set:
   - `TIGER_ID`;
   - `TIGER_PAPER_ACCOUNT`: your paper (simulated) account id, all digits;
   - `TIGER_PRIVATE_KEY_PATH`: the full path to the key file.
4. Check:
   ```
   trading-bot check-account --mode paper
   ```
   You should see `"status": "ok"`, your cash and positions, and the account masked as `****1234`. If it says "Refused", the message says what to fix. If the account isn't active, tell Claude which status Tiger reports.

## Step 4: settle Tiger's bar time (one time)

The bot must know whether Tiger labels each bar with its **start** or its **end** time. Guessing wrong would shift every signal by a bar, so Tiger bars stay switched off until you set this.

1. During or after market hours, run:
   ```
   set TIGER_PAPER_TESTS=1
   pytest -q -m tiger_paper -s
   ```
2. It prints the last three 1-minute AAPL bars, with `time` in milliseconds since 1970 (UTC). Convert one, for example at epochconverter.com, and compare the price with a chart:
   - if the bar labelled 10:31 has the prices of 10:31:00 to 10:31:59, that's **open**;
   - if it has the prices of 10:30:00 to 10:30:59, that's **close**.
3. Set `TIGER_BAR_TIME=open` (or `close`) in `.env`.

## Step 5: optional extras

**News check.** Set `LLM_PROVIDER` and `OPENAI_API_KEY` (or `XAI_API_KEY`). Without a key, every symbol is SKIP and nothing trades, so until then add `--no-news-check` to the `paper` command.

**Telegram.**
1. In Telegram, message **@BotFather**, send `/newbot` and follow the steps. Copy the token into `TELEGRAM_BOT_TOKEN`.
2. Send your new bot any message. Then open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser, find `"chat":{"id":...}` and put that number into `TELEGRAM_CHAT_ID`.
3. The bot answers only that chat, and only `/status` and `/kill`.

## Step 6: choose and validate a strategy

Nothing trades until **you** approve a strategy that passed validation.

1. Pick the symbols to trade in `trading_bot/config/universe.yaml`.
2. Download history: at least about 32 trading days of 1-minute bars per symbol.
   ```
   trading-bot fetch-bars --symbol AAPL --start 2026-09-01 --end 2026-12-01
   ```
3. Import and validate a strategy:
   ```
   trading-bot import-strategy trading_bot/strategies/specs/opening_range_breakout.yaml
   trading-bot validate-strategy opening-range-breakout --csv data/bars/AAPL-1min.csv --symbol AAPL
   ```
   It prints PASS or REJECTED with the reasons. The holdout can be used **once per set of rules**, so don't run validation casually.
4. If it says `BACKTEST_PASS` and you agree with the numbers, open `trading_bot/strategies/registry.yaml` and change that strategy's `status` to `PAPER_APPROVED`. Only you can do this.
5. Check with `trading-bot list-strategies`.

The example strategies are illustrations, not proven ideas; expect REJECTED.

## Step 7: paper trading every market day

1. Start it before 9:30 New York time:
   ```
   trading-bot paper
   ```
   Add `--no-news-check` if you have no LLM key yet. It does the following:
   - checks the account;
   - runs the news check;
   - loads the morning's bars if you start late;
   - trades the session with simulated orders;
   - flattens before the close;
   - writes `reports/end-of-day-<date>.md`;
   - then stops.
2. Watch it in a second terminal: `trading-bot dashboard`, then open http://127.0.0.1:8501 (on this computer only).
3. Stop trading at any time with the dashboard's "Stop trading now", `/kill` in Telegram, or Ctrl+C in the terminal. To turn the kill switch off again (only you can):
   ```
   trading-bot reset-kill-switch --confirm
   ```
4. **Run it automatically on Windows** with Task Scheduler:
   - **Create Basic Task**, trigger Daily, Monday to Friday, at **09:15 New York time** converted to your local time. Check the time again when the US clocks change in March and November.
   - **Action:** Start a program:
     - Program: `C:\path\to\project\.venv\Scripts\python.exe`
     - Arguments: `-m trading_bot.main paper`
     - Start in: `C:\path\to\project`
   - Untick "Stop the task if it runs longer than..." and set the PC's power plan so it doesn't sleep during market hours.
   - On holidays the command sees there's no session and exits on its own.
5. Each evening, read the end-of-day review. Also check that the Actions tab on GitHub is green after code changes.

## Step 8: stages and adding money

```
trading-bot promotion_report --trading-days 40 --trades 50 --net-pnl 12.30 --max-drawdown 0.08 --stage-index 0
```
- Drawdown is a fraction: 0.08 means 8%.
- The report only advises; it never moves money or changes stages.
- Record deposits and stage results yourself.

## Before live trading (ROADMAP 20)

Live trading places **real orders with real money**. It stays locked until **every** one of these is true:

1. **The verification checklist.** Each item in `trading_bot/config/live_verification.yaml` is checked by you on your real Tiger account and set to `true`, with `verified_by` and `verified_on` filled in:
   - `bar_time`: step 4 is done;
   - `account_status`: `trading-bot check-account --mode live` (with `TIGER_LIVE_ACCOUNT` set) says ok;
   - `whole_share_market_orders`: Tiger accepts US-stock market orders for whole shares, good for the day (test one tiny order in the Tiger app);
   - `order_status_fields`: in Tiger's order history, filled orders show the filled quantity and average price;
   - `user_mark_accepted`: Tiger accepts the bot's order label (`okj-` plus 32 characters). Ask Tiger support if unsure;
   - `fees_match`: one real fill's charges match `trading_bot/config/fees.yaml`;
   - `settlement_and_day_trading`: you know your account's rules for reusing sale proceeds and day trades.
2. Paper stages passed (step 8), and a live strategy set to `LIVE_APPROVED` in the registry.
3. `.env` has `TIGER_LIVE_ACCOUNT` and `LIVE_TRADING=true`.
4. You start it yourself, with the explicit flag:
   ```
   trading-bot live --confirm-live
   ```
   It trades at most the live stage's amount (Stage 3: $100), whole shares only, long only. At start it compares its saved positions with Tiger's; any difference turns the kill switch on.

If any lock is closed, it refuses and lists what's missing. Claude never runs live mode.

## Files the bot writes

These are all gitignored. Back them up if you move computers.

| Path | What |
|---|---|
| `data/paper_state.json`, `data/risk_state.json` | paper account and kill switch |
| `data/decisions.jsonl` | every decision, one per line |
| `data/heartbeat.json` | last bar seen (for the dashboard) |
| `data/live/` | the same files for live trading |
| `data/bars/` | downloaded history |
| `reports/` | end-of-day reviews |

## If something goes wrong

- **"Refused: ..."**: read the message; it names the missing setting or the mismatch.
- **Kill switch on:** read the reason (`/status` or the dashboard), fix the cause, then `trading-bot reset-kill-switch --confirm`.
- **Dashboard says "Data is stale":** Tiger isn't returning bars. Check the internet connection, the market data subscription and `TIGER_BAR_TIME`.
- **Live: "outcome unclear":** open the Tiger app, look at today's orders and positions, and make the bot's state match before resetting the kill switch.

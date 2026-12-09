# Signal-to-order flow

1. A premarket job loads the configured universe and performs one advisory news check per symbol. LLM errors, invalid output, and uncertain responses become `SKIP`; the LLM cannot create or change a signal.
2. The data-source interface supplies bars. The CSV implementation supports reproducible tests; the Tiger source remains unimplemented pending documentation verification. Data is normalized/stored in SQLite when requested.
3. Before evaluating a symbol, the strategy receives only its history through the current decision bar. Declarative specs are schema-validated and support only known indicators/operators. CRASH regime is a no-entry state; JUMPY is marked for reduced size by the caller.
4. An entry signal is advisory to the order path. Brokers execute only a signed `ApprovedOrder` (`trading_bot/risk/approval.py`) that the risk engine issues: `approve_entry` runs every check below, and `approve_exit` approves reduce-only closes (allowed even while the kill switch is on). An altered, forged or reused order is refused. Risk inputs come from the broker (open positions at the last price; today's realized plus unrealized P&L), with a per-position cap (50%) and a total exposure cap (100% of equity). The kill switch, peak equity and today's trade count are persisted in `data/risk_state.json`; a damaged file starts with the kill switch on, and only `trading-bot reset-kill-switch --confirm` turns it off. The risk engine checks market session/time window, staleness, halt, daily loss, kill switch, exposure, open positions, fees, share sizing, and short authorization. Failure means no order and a logged reason.
5. Approved paper orders are simulated at the next bar open with slippage and the shared fee model. Stops, targets, trailing stops, and the configured end-of-day flatten close open positions; failed closes should alert and retry.
6. Live mode is off by default and requires both `LIVE_TRADING=true` and `--confirm-live`. The Tiger order adapter still fails closed, so no live orders can currently be placed.
7. P&L/reporting is net of fees. Stage and strategy promotion, deposits/withdrawals, and live authorization are manual user actions; the bot never transfers funds or advances a stage.

# Configuration

Every YAML config is loaded through a strict pydantic schema: unknown keys, missing keys and wrong types are errors, so the bot does not start on a bad file. The schemas are `risk_limits.yaml` and `universe.yaml` in `trading_bot/config/loaders.py`, `fees.yaml` in `TigerFeeConfig`, and `stages.yaml` in `StagesConfig`. The YAML files and `Settings` are the single source of the defaults; code takes its defaults from them. Secrets (`OPENAI_API_KEY`, `XAI_API_KEY`, `TIGER_ID`, `TIGER_PAPER_ACCOUNT`, `TIGER_LIVE_ACCOUNT`) are `SecretStr` fields on `Settings`, so they never appear in repr or logs.

# Time and calendar

Logic never reads the wall clock directly. It takes a `Clock` from `trading_bot/clock.py` (`SystemClock` in production, `FakeClock` in tests), and a source-scan test enforces this. The NYSE calendar in `trading_bot/market.py` comes from the exchange_calendars library (XNYS, 2000 to 2030). A date outside that range raises an error instead of guessing. Entry windows, the flatten time and the early-close flatten margin default to the values in `Settings`.

The first draft has interfaces and baseline implementations, but does not yet include a live scheduler/feed, complete walk-forward and parameter-robustness validation, or verified Tiger SDK calls. Do not treat these as production-ready.

# Signal-to-order flow

1. A premarket job loads the configured universe and performs one advisory news check per symbol. LLM errors, invalid output, and uncertain responses become `SKIP`; the LLM cannot create or change a signal.
2. The data-source interface supplies bars. The CSV implementation supports reproducible tests; the Tiger source remains unimplemented pending documentation verification. Data is normalized/stored in SQLite when requested.
3. Before evaluating a symbol, the strategy receives only its history through the current decision bar. Declarative specs are schema-validated and support only known indicators/operators. CRASH regime is a no-entry state; JUMPY is marked for reduced size by the caller.
4. An entry signal is advisory to the order path. Brokers execute only a signed `ApprovedOrder` (`trading_bot/risk/approval.py`) that the risk engine issues: `approve_entry` runs every check below, and `approve_exit` approves reduce-only closes (allowed even while the kill switch is on). An altered, forged or reused order is refused. The risk engine checks market session/time window, staleness, halt, daily loss, kill switch, exposure, open positions, fees, share sizing, and short authorization. Failure means no order and a logged reason.
5. Approved paper orders are simulated at the next bar open with slippage and the shared fee model. Stops, targets, trailing stops, and the configured end-of-day flatten close open positions; failed closes should alert and retry.
6. Live mode is off by default and requires both `LIVE_TRADING=true` and `--confirm-live`. The Tiger order adapter still fails closed, so no live orders can currently be placed.
7. P&L/reporting is net of fees. Stage and strategy promotion, deposits/withdrawals, and live authorization are manual user actions; the bot never transfers funds or advances a stage.

The first draft has interfaces and baseline implementations, but does not yet include a live scheduler/feed, complete walk-forward and parameter-robustness validation, or verified Tiger SDK calls. Do not treat these as production-ready.

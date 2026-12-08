# First-draft requirements

This project is an intraday-only US stock/ETF trading bot using America/New_York time and a fixed liquid universe. It must default to paper, long-only operation. Live mode requires both an environment setting and an explicit command-line confirmation; short selling remains disabled unless separately approved.

Plain code and the risk engine own every trade decision. LLM output is advisory only and may only mark a stock SKIP. Any missing, stale, malformed, or failed input must fail safe and avoid an order. Fees are modeled net in paper and backtests. Trade sizing, daily loss, drawdown, exposure, position count, fee hurdle, blocked time windows, and end-of-day flatten are enforced before orders.

Strategy ideas can enter as strict declarative YAML or a Python implementation. External Vibe-Trading findings are untrusted; strategies must be re-tested with this bot's own fee assumptions and intraday bars. Version changes reset lifecycle status. Backtest results alone never promote a strategy or account.

This initial draft provides package foundations, default configuration, interfaces, example specs, a baseline next-bar backtester, staged reporting, and documentation. Real-time scheduling, comprehensive robustness and holdout validation, and all Tiger SDK/API behavior remain to be verified and completed before any live trading.

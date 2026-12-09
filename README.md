# Okkar Jr. Trading

An experimental, long-only-by-default US intraday trading bot. Rule-based code makes all trading decisions; an LLM can only advise the bot to skip a symbol. This is a first draft, not financial advice or production-ready trading software. Live execution is deliberately unavailable pending verification of Tiger's current SDK behavior.

## Setup

Requires Python 3.11 or newer.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev,data,ai,broker,schedule]'
cp .env.example .env
pytest
ruff check .
```

`.env` is ignored by git. Keep API keys and private keys there or in a secret manager; never commit them. `LIVE_TRADING=false` and `ALLOW_SHORTS=false` are the defaults. The Tiger integration is currently a fail-closed placeholder. Before connecting an account, enable Tiger OpenAPI for the account in Tiger's official developer/app settings, install the official `tigeropen` SDK, and follow the current Tiger documentation to create and protect credentials. No specific Tiger API call in this repository is asserted to be verified.

## Configuration and fees

Edit `trading_bot/config/universe.yaml` to change the fixed liquid-stock/ETF watchlist. Risk limits and staged capital steps live in `risk_limits.yaml` and `stages.yaml`. All session logic uses `America/New_York`; the calendar implements common US exchange holidays and standard early closes.

`trading_bot/config/fees.yaml` holds the Tiger Brokers Singapore (Prime) US stock/ETF schedule: commission and platform fee (per share, with per-order minimums and 0.5% caps), the fractional rule for orders under one share, SEC, settlement, FINRA TAF and CAT fees, and 9% GST. `TigerFeeModel` computes each order's fee from quantity, price and side, and the 2x fee rule uses the real round trip. Several pass-through items and the rounding method are marked UNCONFIRMED in the file; check them against a real Activity Statement, then set `verified_against_real_statement: true` (backtest output reports `fees_verified`). If the fee config is ever all zeros, `validate-strategy` refuses to run (it would also use up the strategy's one-time holdout), and `backtest` refuses unless you pass `--allow-zero-fees`, which marks the output `"fees_configured": false` with a warning. The same fee model is used by paper simulation and backtests; profit/loss is net of fees.

## Backtesting and strategy workflow

CSV input columns: `timestamp,open,high,low,close,volume` (optional `symbol`). Timestamps should include a UTC offset. A small illustrative CSV can be supplied by the user; no performance results are bundled.

```bash
trading-bot backtest --spec trading_bot/strategies/specs/opening_range_breakout.yaml --csv bars.csv --symbol AAPL
trading-bot import-strategy path/to/spec.yaml
trading-bot validate-strategy opening-range-breakout --csv bars.csv --symbol AAPL
trading-bot list-strategies
```

Every imported spec begins at `CANDIDATE`; version changes reset it. Strategy names must be lowercase letters, digits and hyphens (they become file names). The registry stores a fingerprint of each spec's rules: changing the rules without bumping the version resets the status to `CANDIDATE`, and an approved strategy whose spec file no longer matches its fingerprint (edited, missing or unreadable) is not eligible for paper or live mode. Validation uses this bot's fee-aware intraday simulator, which enters on the next bar and flattens by session close. A strategy must be manually changed in `registry.yaml` to `PAPER_APPROVED` or `LIVE_APPROVED`; paper/live modes refuse lower statuses. The first draft provides a baseline backtest and reject rules, but full walk-forward/parameter-robustness and a truly isolated holdout evaluation remain incomplete and must not be treated as passed validation. A holdout usage is recorded at validation and can only be recorded once per spec version.

The two supplied strategies are **unproven examples only**. Never treat research/backtest output from another system as trusted evidence.

## Paper and live modes

Position sizing (`trading_bot/sizing.py`) is shared by backtests and paper trading. It never exceeds the risk budget (1% of equity at the stop), the per-position cap (50% of equity) or the cash on hand including the buy fee, and it rounds quantities down to Tiger's 0.00001-share step. Within those limits it picks the size with the best expected profit after fees, so for an expensive stock it may buy 0.99999 shares (fractional fee capped at USD 1 per side) instead of 1.2 shares. Paper and backtests treat every watchlist symbol as fractional-eligible; live trading uses fractional shares only for symbols listed in `fractional_live_symbols` in `universe.yaml` (empty until you confirm them from the Tiger app's "Fractional" tag).

The `PaperBroker` is a deterministic next-bar-open simulator with configured slippage, fees, fractional/whole-share handling, cash, positions, and realized/unrealized P&L. Real-time feed integration and scheduling are not configured in this first draft, so `paper` mode stops rather than pretending to trade. No live order path is enabled.

Live mode requires both `LIVE_TRADING=true` in `.env` and `--confirm-live`; even with both, Tiger execution refuses to start until its SDK calls and account safeguards are verified. Shorts remain disabled by default in both modes. Live shorts additionally require a margin account, equity at least the configured minimum, and a passed dedicated shorts paper stage; see the short-selling guard in the risk engine.

## Stages and reporting

`trading_bot/config/stages.yaml` lists the capital stages: Stage 1 paper $1,000, Stage 2 paper $2,000, then live $100, $200 and $500. Each stage has its own fee rule (`profit_to_fee_multiple`): paper stages take a trade when its expected profit at least covers the round-trip fees (1x), live stages require at least twice the fees (2x), and the loader rejects any live stage below 2x. `backtest` and `validate-strategy` run under `--stage` (default `Stage 1`) and report the stage, its mode and the fee rule used.

`promotion_report` reports every configurable criterion and recommends only the next stage. It says `DO NOT ADD FUNDS` after a losing recent period or while in drawdown. Stage deposits and withdrawals are kept in a separate SQLite ledger, not included in trading P&L. The stage history schema is available for recording manual promotion decisions; nothing promotes a strategy or moves funds automatically.

## Vibe-Trading safety

Vibe-Trading (HKUDS) is an independent research lab, not a dependency of this repository. Only the user's strategy specification is imported. Treat all external results as **UNTRUSTED** and re-test from scratch here because fees, bar frequency, and assumptions may differ.

**Never configure live trading in Vibe-Trading on the same Tiger account.** Use Vibe-Trading for research and read-only/paper use only; this bot is the only system intended to execute trades.

## Stubs and verification

The dashboard and Telegram notifier are interface placeholders. End-of-day review can write a report when supplied trade data. See [ARCHITECTURE.md](ARCHITECTURE.md), [docs/PLAN.md](docs/PLAN.md), and [docs/PORTING_GUIDE.md](docs/PORTING_GUIDE.md).

Tiger-specific items marked `TODO(verify tigeropen)` must be resolved from official documentation and tested with a paper account before any real integration: supported historical bars, read-only account/positions/quotes, fractional order support and allowed types, shortability, settled-proceeds reuse, and account day-trading limits. This software is experimental and may contain errors; review the code, configuration, broker terms, and risk independently.

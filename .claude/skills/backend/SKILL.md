---
name: backend
description: Use when writing or changing any Python code in this repo (data layer, strategies, spec engine, backtester, risk engine, execution, scheduler, stages, AI layer, alerts, CLI). Covers structure, typing, config, money and time handling, errors, logging.
---

# Backend rules

## Structure
- Python 3.11. Type hints everywhere; mypy must pass. Use strict mypy settings
  for risk/, execution/, stages/ and the fee model.
- Business logic in small, pure functions. Side effects (network, disk, broker,
  LLM, Telegram, clock) live at the edges behind interfaces: DataSource,
  BrokerInterface, LLMClient, Notifier, Clock. Inject them via constructors so
  tests use fakes. No global mutable state.
- Keep modules focused; split files that grow past ~300 lines.

## Config
- All settings via pydantic settings + YAML files in trading_bot/config/. Load
  YAML with yaml.safe_load only. Validate everything with pydantic; reject
  unknown keys.
- No magic numbers for risk, fees, times or sizes in code; read them from config.

## Money and quantities
- Use Decimal for cash, prices used in fills, fees, P&L and order quantities.
  Floats are fine for indicators. Round explicitly at documented precision
  (fractional share precision comes from config).

## Time
- Timezone-aware datetimes only. Store UTC; convert to America/New_York for
  market logic. Use an exchange calendar library for holidays and early closes.
- Get "now" only from the injected Clock, never datetime.now() in logic.

## Errors and resilience
- No bare except. Catch specific exceptions. When in doubt, fail closed: no
  trade, log the reason, alert if it affects open positions.
- Network calls: explicit timeouts, bounded retries with backoff.
- Orders carry a client order id. On startup, reconcile positions and open
  orders from the broker or paper state before trading.

## Logging
- Structured JSON-lines logs with a decision_id linking signal -> risk check
  -> order -> fill. Every rejection logged with a reason.
- Never log secrets, full account numbers (mask all but last 4), private keys
  or raw API payloads containing personal data.

## Dependencies
- Pin versions in pyproject.toml. Any new dependency needs a one-line
  justification in the handoff. Prefer well-maintained, widely used libraries.

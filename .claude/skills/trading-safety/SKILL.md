---
name: trading-safety
description: MUST be read before ANY change touching risk/, execution/, stages/, the fee model, position sizing, live-trading guards, the kill switch, shorting, strategy lifecycle/promotion, or the backtester's validation and holdout logic. Highest-priority rules in the repo.
---

# Trading safety rules

## Red lines
- The LLM only advises OK/SKIP. It never places orders, sizes positions,
  writes, modifies or promotes strategies.
- Every order passes the risk engine. Design: the risk engine returns an
  ApprovedOrder object that only the risk engine can construct (e.g. private
  constructor or signed token); brokers accept ONLY ApprovedOrder. Add a test
  that fails if any code path can reach a broker's order method without it.
- Live trading requires LIVE_TRADING=true AND --confirm-live. TigerBroker must
  verify at startup that the account type matches the mode (paper vs live)
  and refuse to run on mismatch.
- Fail closed on stale data, API errors, unparseable LLM output, clock issues,
  or reconciliation mismatches. Unknown inputs (e.g. missing data age or halt
  status) count as failures, never as safe defaults.
- The bot never moves money, changes stages, enables shorts, or promotes
  strategies. It only reports.
- ALLOW_SHORTS=false. Live shorts also need equity >= margin minimum AND a
  passed shorts paper stage.
- All P&L reported net of fees. The same fee model in backtest, paper, live.
- Flatten all positions at the configured time; retry and alert on failure.

## Changing safety-critical code
- Write or update tests for the new behavior first. Keep every existing
  safety test. Never delete, weaken, skip or xfail a safety test. If one
  seems wrong, stop and ask the human.
- Never change defaults in risk_limits.yaml, fees.yaml, stages.yaml, the
  2x fee rule, or promotion criteria without an explicit instruction from
  the human.
- Label the handoff "SAFETY-CRITICAL CHANGE" and explain in plain English
  what could go wrong and how the tests cover it.
- Never run live mode, never set LIVE_TRADING=true, never use real
  credentials. Integration tests use fakes or the paper account read-only.

## Research integrity (backtests)
- No look-ahead: signals use only data available at decision time; fills at
  next bar open plus slippage. Every strategy has a look-ahead test.
- The holdout period is locked; usable once per strategy version; recorded.
- Include fees, slippage, fractional rounding and end-of-day flatten.
- Never print or report performance numbers that were not produced by running
  the code. No fabricated or illustrative results anywhere.

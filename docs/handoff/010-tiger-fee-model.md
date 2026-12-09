# 010 - Tiger Brokers fee model (ROADMAP 5)

## Summary
The bot now charges real Tiger Brokers Singapore (Prime) fees for US stocks
and ETFs. `TigerFeeModel` computes each order's fee from quantity, **price and
side**:
- commission and platform fee, with per-order minimums and 0.5% caps (the minimum wins);
- the fractional rule for orders under one share;
- SEC (sells), settlement, FINRA TAF and CAT fees;
- 9% GST, with rounding per your file.

The 2x fee rule now compares the expected profit with the real round trip:
buy at the entry, sell at the target. Your schedule moved from the root
`fees.yaml` into `trading_bot/config/fees.yaml`, and is loaded through a
strict schema. Tiger Trade AI confirmed the core numbers; the items it
couldn't confirm are marked in the file. No fee value changed after the
confirmation round.

## Branch
`feat/tiger-fee-model` (from `main` at `9cd9432`)

## Files changed
- `trading_bot/fees.py`:
  - **`FeeSchedule` protocol**: the interface every caller uses: `order_fee(quantity, *, price, side)`, `round_trip_fee`, `profitable_after_fees(target, quantity, *, entry_price)`, `is_unconfigured`, `verified`, `profit_to_fee_multiple`.
  - **`TigerFeeConfig`**: a strict pydantic schema. Unknown keys, negative values, missing sections and unknown enum values are errors.
  - **`TigerFeeModel`**:
    - Decimal math inside, float out, until ROADMAP items 6 and 8.
    - `short` pays sell-side fees and `cover` pays buy-side fees.
    - A missing or invalid price or side is an error (fail loud).
    - `is_unconfigured` is detected by probe orders.
  - **`FeeModel`** (the simple flat model) is kept for tests. It accepts and ignores the new arguments.
- `trading_bot/config/fees.yaml`: your Tiger schedule (moved from the repo root; the root copy is removed). Comments mark each item CONFIRMED or UNCONFIRMED by Tiger Trade AI (2026-12-08). Values are unchanged.
- `trading_bot/execution/paper.py`: fees use the fill price and the order side. Typed to `FeeSchedule`.
- `trading_bot/backtest/engine.py`: the entry fee is charged at the entry price as a buy, and the exit fee at the exit price as a sell. The 2x rule gets the entry price.
- `trading_bot/execution/engine.py`: the 2x rule gets the entry price. Typed to `FeeSchedule`.
- `trading_bot/intake/pipeline.py`: typed to `FeeSchedule`.
- `trading_bot/main.py`: loads `TigerFeeModel`, and backtest output adds `fees_verified`.
- `tests/safety/test_tiger_fee_model.py` (new): 38 tests (see "Safety-critical?").
- `tests/safety/test_zero_fee_guard.py`, with **human-approved** changes:
  - The reminder test `test_checked_in_fee_config_is_still_the_zero_placeholder` becomes `test_checked_in_fee_config_is_the_tiger_schedule`. Its comment had asked for exactly this update once real fees landed.
  - The three CLI tests that relied on the checked-in config being zero now supply the zero model through a `zero_fee_config` fixture.
  - Every guard assertion is unchanged, and the guard itself still works for any all-zero config.
- `docs/fees/tiger_fee_questions.txt` (new): the questions for Tiger Trade AI, with its answers pasted in by the human. This is the record behind the CONFIRMED / UNCONFIRMED marks.
- `README.md`, `CLAUDE.md`: describe the real fee model; the sample backtest no longer needs `--allow-zero-fees`.
- `docs/ROADMAP.md`: 5 → in review. Tiger's confirmed non-fee rules are noted under the items that need them:
  - item 2: same-day reuse of sale proceeds, no pattern-day-trader limit;
  - item 6: fractional step 0.00001 share, $1 minimum, market and limit orders, per-symbol eligibility;
  - item 19: OpenAPI market data is a paid subscription.

## Why
ROADMAP item 5. The plan was approved with the recommended options:
1. move the root `fees.yaml` into config;
2. round as your file says (half-up per fee);
3. update the reminder test;
4. Decimal inside the fee model only.

## Tiger Trade AI confirmation (summary)
| Item | Status | Value used |
|---|---|---|
| Commission, platform fee, minimums, 0.5% caps, minimum wins | CONFIRMED | $0.005/share, $0.99 / $1.00 minimum, 0.5% cap |
| Both sides; once per order per day | CONFIRMED | per order (the bot uses day orders) |
| Under 1 share: no commission, platform fee 1% capped at $1 | CONFIRMED | as stated |
| 1 share or more (including fractions): standard schedule | CONFIRMED | as stated |
| SEC fee | CONFIRMED | 0.0000206 × value, $0.01 minimum, sells incl. shorts |
| GST 9% on commission, platform, SEC, settlement, TAF, ADR | CONFIRMED | 9% on all fees |
| Settlement fee | UNCONFIRMED | $0.003/share, both sides, 0.5% cap (website snapshot) |
| FINRA TAF (stocks) | UNCONFIRMED | $0 since 2026-10-01 (website snapshot) |
| CAT fee | UNCONFIRMED (AI says cancelled 2025-12-17, options context) | $0.000003/share, kept as a conservative estimate |
| Pass-through fees on orders under 1 share | UNCONFIRMED | none (website snapshot) |
| Rounding | UNCONFIRMED | half-up per fee (human decision) |

Note: in Tiger Trade AI's worked table, row (g) (2000 @ $0.50) shows $10.00
commission and $10.00 platform fee. That ignores the 0.5% cap it confirmed in
B1, which limits each to $5.00. The model applies the confirmed cap.

## How to test
```
pytest -q tests/safety/test_tiger_fee_model.py tests/safety/test_zero_fee_guard.py
pytest -q --cov=trading_bot --cov-report=term-missing --cov-fail-under=80
ruff check . && ruff format --check . && mypy trading_bot
bandit -r trading_bot -ll && pip-audit && gitleaks dir . --redact=100 --no-banner
python -m trading_bot.main backtest --spec trading_bot/strategies/specs/opening_range_breakout.yaml --csv tests/data/sample_bars.csv --symbol AAPL
#   -> "fees_configured": true, "fees_verified": false
```
Revert test: `git stash push trading_bot/execution/paper.py trading_bot/backtest/engine.py trading_bot/execution/engine.py trading_bot/main.py`,
then `pytest -q tests/safety/test_tiger_fee_model.py`. Expect **3 failed and 35
passed**: the paper, backtest and CLI wiring tests fail, while the fee-math
tests don't depend on the callers. Restore with `git stash pop`.

## Check results
- ruff check: PASS
- ruff format --check: PASS (90 files)
- mypy trading_bot: PASS (44 files; strict flags on fees and execution)
- pytest: PASS, 238 passed (200 + 38 new). Coverage 82.42%; `fees.py` 95%. The ratchet stays at 80.
- Hypothesis property tests, 300 examples each, all passing: a fee is never negative; 1 share or more costs at least $2.17; under 1 share costs at most $1.09; a sell never costs less than a buy.
- Revert test: 3 failed, 35 passed (as expected).
- bandit -ll: PASS
- pip-audit: PASS
- gitleaks `dir .`: no leaks found
- CLI: `fees_configured: true`, `fees_verified: false`.

## What the real fees mean (output of the code, not an estimate)
Round trip and the price move the 2x rule needs, from `TigerFeeModel` with
the checked-in config:

| Order | Value | Round trip | % of value | Move needed (2x rule) |
|---|---|---|---|---|
| 0.5 sh @ $100 | $50 | $1.10 | 2.20% | 4.4% |
| 0.99 sh @ $50 | $49.50 | $1.10 | 2.22% | 4.4% |
| 1 sh @ $50 | $50 | $4.35 | 8.70% | 17.4% |
| 1 sh @ $100 | $100 | $4.35 | 4.35% | 8.7% |
| 10 sh @ $10 | $100 | $4.41 | 4.41% | 8.8% |
| 100 sh @ $50 | $5,000 | $5.11 | 0.10% | 0.2% |

At a $100 stage, with positions capped at 50% of equity, the cheapest path
(fractional, under 1 share) still needs a 4.4% favorable intraday move per
trade. Large caps rarely do that in one session, so **expect the 2x rule to
skip most trades at Stage 1**. That isn't a bug. It's input for items 6
(sizing) and 16 (stages), and possibly for the stage amounts in
`stages.yaml`, which only you decide.

## Safety-critical?
**Yes: SAFETY-CRITICAL CHANGE** (the fee model and the 2x fee rule, used by
backtest, paper and validation). What could go wrong, and what covers it:
- **Fees are miscomputed.** Covered by 9 hand-computed worked examples (each component in the test comments), GST-scope and short/cover side tests, and 4 hypothesis properties.
- **The 2x rule uses a fake round trip.** Covered by `test_two_x_rule_uses_real_round_trip` (8.71 passes, 8.69 fails for 1 share at $50). A missing entry price raises; invalid inputs return False.
- **A bad config silently becomes zero fees.** Covered by `test_invalid_config_is_rejected` (negative values, unknown enums, unknown keys, unknown sections), `test_missing_section_is_rejected` and `test_all_zero_schedule_counts_as_unconfigured`, so the 0.8 guard still applies.
- **Callers keep using the old quantity-only fee.** Covered by `test_paper_round_trip_charges_tiger_fees` (exact cash, P&L and fees), `test_backtest_charges_tiger_fees_on_each_side` and `test_cli_loads_the_tiger_schedule`. The revert test proves they catch it.
- **Unverified fees are mistaken for verified.** Backtest output carries `fees_verified: false` until you set `verified_against_real_statement: true`.

No risk limits, stage rules or `profit_to_fee_multiple` (still 2.0) changed.
Existing tests that use the simple `FeeModel` are unchanged.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs (the Tiger AI answers contain no account data)
- [x] New inputs validated; YAML safe_load; no eval/exec/pickle (strict pydantic schema)
- [x] Network calls have timeouts and use allowlisted hosts (n/a)
- [x] Logs mask sensitive values (n/a)
- [x] New dependencies justified and pip-audit clean (none; pydantic, PyYAML and hypothesis were already present)
- [x] bandit and gitleaks clean

## Design plan
Not applicable.

## Known limitations / TODOs
- Cash, P&L and quantities are still floats outside the fee model (items 6 and 8).
- UNCONFIRMED items (see the table): check them against a real Activity Statement, then set `verified_against_real_statement: true`.
- GST is applied to CAT, while Tiger's GST list omits it. That overstates fees by under $0.01 per order for fewer than about 1,700 shares; it goes away if CAT is confirmed cancelled.
- An order whose fills span several days would pay the minimum each day. The bot uses day orders, so it doesn't apply.
- The FX conversion spread (SGD to USD) and the OpenAPI market-data subscription aren't per-trade fees and aren't modeled; they belong in P&L reporting later (items 16, 17 and 19).
- `fees.yaml` has no slippage setting; `slippage_bps` is still a code default (item 2).

## Commits
- `feat(fees): model the tiger brokers fee schedule per order`, the commit that adds this file (see `git log feat/tiger-fee-model`).

## Questions for the human
1. **Stage 1 economics:** with real fees, the 2x rule needs about a 4.4% intraday move even on fractional orders at $100. Do you want to revisit the stage amounts (for example start paper at $500 or $1,000), or lower `profit_to_fee_multiple`? Those are your calls. I won't change them.
2. When you get your first real Activity Statement, compare its fees with the model and tell me any differences, and I'll update the config.
3. Next on the roadmap: item 1 (finish tooling and CI), item 2 (config loading), or item 6 (sizing, which now has the confirmed fractional rules)?

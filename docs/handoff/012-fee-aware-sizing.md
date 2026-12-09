# 012 - Fee-aware fractional sizing (ROADMAP 6)

## Summary
Backtests and paper trading now size positions with one shared function,
`size_order`, which never exceeds three hard limits:
- the risk budget: 1% of equity at the stop;
- the per-position cap: 50% of equity;
- the cash on hand, **including the buy fee**.

Quantities use Decimal and are always rounded **down** to Tiger's
0.00001-share step. Within those limits, the sizer picks the size with the
best expected profit after real fees at the target. For an expensive stock,
0.99999 shares (fractional fee capped at $1 per side) can beat 1.2 shares
(about $2.17 per side). Fractional eligibility follows the human's decision:
every symbol in paper and backtests; in live, only symbols the human
confirmed, of which there are none yet. Partial closes no longer leave float
rounding dust.

## Branch
`feat/fee-aware-sizing`, stacked on `feat/stage-fee-rules`, which is stacked
on `feat/tiger-fee-model`. Merge in that order.

## Files changed
- `trading_bot/sizing.py` (new):
  - `size_order(...)` computes the largest quantity allowed by the risk budget, the position cap and the cash (cash checked by fitting the buy fee). It then picks among the largest allowed size, whole shares and `1 - step` by **net profit at the target** (ties go to the smaller size), or the largest size when no target is given.
  - It returns `SizingResult(quantity, fractional, reason)`.
  - Helpers: `floor_to_step`, `step_for_precision`, and `apply_size_factor` (the JUMPY reduction, re-floored to the step).
- `trading_bot/universe.py` (new): `fractional_allowed(symbol, live_mode, enabled, live_symbols)` and `load_fractional_live_symbols()`. Live is fail-closed: only confirmed symbols are fractional there.
- `trading_bot/config/universe.yaml`: new `fractional_live_symbols: []`, with comments.
- `trading_bot/config/settings.py`: `fractional_precision` default 3 → **5**, per Tiger's confirmed 0.00001 step.
- `trading_bot/backtest/engine.py`:
  - uses `size_order` with the 50% position cap (`max_position_fraction`), cash including the buy fee, and the target price;
  - the old "clip to cash, ignoring the fee" block is removed (fixes AUDIT S2 item 13 and the sizing half of item 11);
  - default precision is 5.
- `trading_bot/execution/engine.py`:
  - `TradeExecutor.enter` uses `size_order` (equity, cash, risk and position cap from `RiskLimits`, target = `take_profit`), and `fractional_allowed` for the symbol and mode;
  - a zero size is rejected with its reason;
  - JUMPY sizing goes through `apply_size_factor`;
  - default precision is 5, and there's a new optional `fractional_live_symbols`.
- `trading_bot/execution/paper.py`: `QUANTITY_EPSILON = 1e-9`. A close within dust of the whole position closes all of it, and a remainder at or below epsilon counts as closed. This fixes the AUDIT "Found later" 0.6 issue.
- `tests/safety/test_fee_aware_sizing.py` (new): 21 tests (see "Safety-critical?").
- `README.md`: a sizing paragraph. `docs/ROADMAP.md`: 6 → in review.

`fees.size_position` (the old function) is kept unchanged, because one
existing test uses it; nothing in `trading_bot/` calls it any more.

## Why
ROADMAP item 6, plus the human's third choice for trading at Stage 1
("fee-aware fractional sizing"). The plan was approved with the recommended
options:
1. (a) all symbols fractional in paper and backtests; live only for confirmed symbols;
2. 5-decimal precision;
3. the backtest uses the same sizing as paper.

## How to test
```
pytest -q tests/safety/test_fee_aware_sizing.py
pytest -q --cov=trading_bot --cov-report=term-missing --cov-fail-under=80
ruff check . && ruff format --check . && mypy trading_bot
bandit -r trading_bot -ll && pip-audit && gitleaks dir . --redact=100 --no-banner
```
Revert test: `git stash push trading_bot/backtest/engine.py trading_bot/execution/engine.py trading_bot/execution/paper.py trading_bot/config/settings.py trading_bot/config/universe.yaml`,
then `pytest -q tests/safety/test_fee_aware_sizing.py`. Expect **5 failed and
16 passed**:
- The 5 are the wiring tests: the executor and backtest use the shared sizer, live is whole shares only, precision is 5, and there's no dust.
- The 16 call `size_order` and `fractional_allowed` directly. Those modules are new and untracked, so they aren't stashed.

Restore with `git stash pop`.

## Check results
- ruff check: PASS
- ruff format --check: PASS (97 files)
- mypy trading_bot: PASS (47 files; strict flags on execution)
- pytest: PASS, 282 passed (261 + 21 new). Coverage 84.02%; `sizing.py` 88%, `universe.py` 91%. **No existing test changed.**
- Hypothesis (400 examples): the quantity is never negative and always on the step; whole numbers when fractional isn't allowed; risk, position value and cost-including-fee never exceed their limits; and orders meet the $1 minimum.
- Revert test: 5 failed, 16 passed (as expected).
- bandit -ll: PASS
- pip-audit: PASS
- gitleaks `dir .`: no leaks found

## Worked cases (tested)
| Case | Limits | Chosen | Why |
|---|---|---|---|
| $500 stock, $1,500 equity, target +$3 | max 1.5 sh | **0.99999 sh** | net about +0.82 versus +0.14 for 1.5 sh (fee $1.09 vs about $2.17 per side) |
| same, target +$10 | max 1.5 sh | **1.5 sh** | the bigger target pays for the higher fee |
| $20 stock, $1,000 equity | max 20 sh | **20 sh** (whole) | whole shares are cheapest per dollar |
| $600 stock, $1,000 equity, no fractional | cap 0.83 sh | **0** | no whole share fits; reason given |
| $500 stock, $10 equity | $0.125 order | **0** | below the $1 minimum |
| $20 stock, $50 cash | 2.5 sh by cash | **2.391 sh** | cost plus buy fee fits within $50 |

## Safety-critical?
**Yes: SAFETY-CRITICAL CHANGE** (position sizing, paper accounting, backtest
validation). What could go wrong, and what covers it:
- **Sizing exceeds risk, the cap or the cash.** Covered by the 400-example property test, plus the cash case (the buy fee is included).
- **Rounding increases the size.** Covered by floor-to-step everywhere, step checks in the property test, `test_quantity_uses_five_decimals_and_rounds_down`, and the JUMPY re-floor test.
- **Backtest and paper use different rules.** Covered by `test_executor_uses_the_shared_sizer` and `test_backtest_uses_the_shared_sizer_with_the_position_cap`. A 0.1% stop would size to 1,000 shares; the 50% cap limits it to $500, exactly as paper does.
- **Live trades fractional shares of an unconfirmed symbol.** Covered by `test_live_uses_only_confirmed_symbols_and_none_are_confirmed_yet` and `test_live_executor_without_confirmed_symbols_sizes_whole_shares_only` (LLY at $600 in live: no order).
- **Dust positions never close.** Covered by `test_partial_closes_leave_no_dust_position` and `test_close_within_rounding_of_the_position_is_allowed`.

The risk engine still checks every entry afterwards (exposure, daily loss,
fee rule and so on). The sizer can only produce smaller-or-equal sizes than
the limits. No risk limits, fee values or stage rules changed.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs
- [x] New inputs validated; YAML safe_load; no eval/exec/pickle (`fractional_live_symbols` validated as a list of strings)
- [x] Network calls have timeouts and use allowlisted hosts (n/a)
- [x] Logs mask sensitive values (rejections log the reason, price and stop only)
- [x] New dependencies justified and pip-audit clean (none)
- [x] bandit and gitleaks clean

## Known limitations / TODOs
- Cash, P&L and stored quantities are still floats in `PaperBroker`. The sizer returns Decimal-floored values as float, and `QUANTITY_EPSILON` covers the dust. Full Decimal accounting is item 8.
- The fee-aware choice uses the target price only. It doesn't weigh the probability of reaching the target versus the stop; that belongs to strategy research.
- Backtests are single-symbol with one position at a time (equity = cash). Multi-position sizing in paper uses `broker.equity()` and `broker.cash`.
- **Your action:** check the "Fractional" tag in the Tiger app for each watchlist symbol and list the eligible ones under `fractional_live_symbols` before any live stage. Until then, live is whole shares only.

## Commits
- `feat(sizing): fee-aware fractional sizing shared by backtest and paper`, the commit that adds this file (see `git log feat/fee-aware-sizing`).

## Questions for the human
1. Merge order: `feat/tiger-fee-model` → `feat/stage-fee-rules` → `feat/fee-aware-sizing`.
2. Next item? Suggested: **7** (risk engine + ApprovedOrder + a persisted kill switch, SAFETY), or **1/2** (tooling and config loading, not safety). Item 7 needs a plan first.

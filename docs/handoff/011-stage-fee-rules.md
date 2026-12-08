# 011 - Stage 1 at $1,000 and a per-stage fee rule

## Summary
With real Tiger fees (handoff 010), a $100 paper account needed about a 4.4%
intraday move per trade to pass the 2x fee rule, so the bot would skip almost
every trade at Stage 1. The human chose three changes; this branch does the
first two:
- **Stage 1 paper goes from $100 to $1,000, and Stage 2 paper from $500 to $2,000.**
- **Paper stages take a trade when its profit at least covers the fees (1x); live stages keep 2x.** The new strict stage loader rejects any live stage below 2x, so real money can't be loosened by accident.

`backtest` and `validate-strategy` now run under a stage (`--stage`, default
`Stage 1`), and report which stage and fee rule they used. The third change,
fee-aware fractional sizing, is ROADMAP item 6 and gets its own plan.

## Branch
`feat/stage-fee-rules`, stacked on `feat/tiger-fee-model` (item 5, not merged
yet). Merge item 5 first.

## Files changed
- `trading_bot/config/stages.yaml`: Stage 1 paper 1000, Stage 2 paper 2000. Every stage gets `profit_to_fee_multiple` (paper 1.0, live 2.0). Header comments record the decision. The live amounts ($100, $200, $500) and the promotion rules are unchanged.
- `trading_bot/stages/config.py` (new): a strict pydantic loader (`StagesConfig`, `Stage`, `PromotionRules`, `load_stages`, `find_stage`).
  - Unknown keys, a missing multiple, a negative multiple, non-positive equity, an unknown mode and duplicate names are all errors.
  - **A live stage with `profit_to_fee_multiple < 2.0` is an error** (`LIVE_MIN_PROFIT_TO_FEE_MULTIPLE`).
- `trading_bot/fees.py`: `with_profit_multiple(x)` on `FeeSchedule`, `FeeModel` and `TigerFeeModel`. It returns a copy with a different fee-rule multiple, never changes the fees themselves, and rejects negative, NaN or infinite values. `TigerFeeModel` keeps the override separate from the config's `profit_rule`, which stays 2.0.
- `trading_bot/main.py`:
  - `backtest` and `validate-strategy` take `--stage`. They apply that stage's fee rule and starting equity; `backtest --starting-equity` can still override the equity, but not the fee rule.
  - An unknown stage is refused with exit code 2.
  - The output adds `stage`, `stage_mode` and `profit_to_fee_multiple`.
- `tests/safety/test_stage_fee_rules.py` (new): 23 tests (see "Safety-critical?").
- `README.md`: a stages paragraph. `docs/ROADMAP.md`: item 16 notes the parts done early.

## Why
The human's explicit choice on 2026-12-08, after seeing the fee table, from
the options offered:
- Stage 1 paper $100 → $1,000 (with Stage 2 → $2,000 so the stages still increase);
- paper fee rule 1x, live 2x;
- fee-aware fractional sizing (next, as item 6).

The human did **not** choose 0x ("never skip") or one position at 100% of equity.

## How to test
```
pytest -q tests/safety/test_stage_fee_rules.py
pytest -q --cov=trading_bot --cov-report=term-missing --cov-fail-under=80
ruff check . && ruff format --check . && mypy trading_bot
bandit -r trading_bot -ll && pip-audit && gitleaks dir . --redact=100 --no-banner
python -m trading_bot.main backtest --spec trading_bot/strategies/specs/opening_range_breakout.yaml --csv tests/data/sample_bars.csv --symbol AAPL
#   -> "stage": "Stage 1", "stage_mode": "paper", "profit_to_fee_multiple": 1.0, "initial_equity": 1000.0
python -m trading_bot.main backtest ... --stage "Stage 3"
#   -> live, 2.0, 100.0
```
Revert test: `git stash push trading_bot/fees.py trading_bot/main.py trading_bot/config/stages.yaml`,
then `pytest -q tests/safety/test_stage_fee_rules.py`. Expect **14 failed and 9
passed**; the 9 are schema tests that only use the new loader, which isn't
stashed. Restore with `git stash pop`.

## Check results
- ruff check: PASS
- ruff format --check: PASS (93 files)
- mypy trading_bot: PASS (45 files)
- pytest: PASS, 261 passed (238 + 23 new). Coverage 83.08%; `stages/config.py` 97%. The ratchet stays at 80.
- Revert test: 14 failed, 9 passed (as expected).
- bandit -ll: PASS
- pip-audit: PASS
- gitleaks `dir .`: no leaks found
- CLI: the default backtest reports Stage 1 / paper / 1.0 / $1,000. `promotion_report` still recommends "NEXT STEP ONLY: Stage 2".

## What this changes in numbers (from handoff 010's fee table)
At Stage 1 ($1,000 equity, positions up to $500), a big-stock fractional
order (under 1 share, $100 or more) pays about $2.18 round trip, roughly
0.44% to 0.87% of the position. The 1x paper rule then needs a move of about
**0.4% to 0.9%**, within a normal intraday range, instead of 4.4% (2x at
$100). Whole shares of a $50 stock at $500 need about 0.9%. Live Stage 3 ($100,
2x) is unchanged and will still skip most trades; that's deliberate
protection of real money.

## Safety-critical?
**Yes: SAFETY-CRITICAL CHANGE** (the 2x fee rule and stage defaults; both are
changes the human explicitly instructed). What could go wrong, and what
covers it:
- **Live trading gets the paper fee rule.** Covered by `test_live_stage_below_2x_is_rejected` (1.99, 1.0, 0.0) and `test_every_live_stage_keeps_at_least_the_2x_rule`. The loader refuses such a config.
- **The stage multiple changes the fees themselves.** Covered by `test_one_x_rule_needs_profit_to_cover_the_round_trip`: 1x passes at 4.36 and fails at 4.34 for a $4.35 round trip, and the base model stays at 2x. `test_simple_fee_model_supports_stage_multiple` covers the simple model.
- **Bad stage config is silently accepted.** Covered by `test_invalid_stage_config_is_rejected`, `test_missing_multiple_is_rejected` and `test_unknown_stage_name_is_an_error`.
- **The CLI runs under the wrong stage or hides which one it used.** Covered by `test_cli_backtest_defaults_to_stage_1`, `test_cli_backtest_live_stage_uses_2x`, `test_cli_starting_equity_override_keeps_stage_fee_rule` and `test_cli_unknown_stage_is_refused`.

The bot still never changes stages or moves money. `promotion_report` only
reads stage names. No risk limits, promotion criteria, fee values or live
stage amounts changed. No existing test changed.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs
- [x] New inputs validated; YAML safe_load; no eval/exec/pickle (strict stage schema)
- [x] Network calls have timeouts and use allowlisted hosts (n/a)
- [x] Logs mask sensitive values (n/a)
- [x] New dependencies justified and pip-audit clean (none)
- [x] bandit and gitleaks clean

## Known limitations / TODOs
- `promotion_report` still reads `stages.yaml` raw. Switching it to the strict loader is part of item 16.
- Nothing picks the current stage automatically, which is deliberate. The trading loop (item 13) must take the stage from the human's configuration, not infer it.
- Fee-aware fractional sizing is item 6 (plan next).

## Commits
- `feat(stages): per-stage fee rule with stage 1 paper at 1000`, the commit that adds this file (see `git log feat/stage-fee-rules`).

## Questions for the human
1. Approve the item 6 plan (fee-aware fractional sizing with Tiger's confirmed fractional rules) when I post it.

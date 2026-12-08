# 009 - Refuse to validate or backtest on placeholder fees (ROADMAP 0.8)

## Summary
`trading_bot/config/fees.yaml`, the file the bot reads, is an all-zero
placeholder. With zero fees the 2x fee rule always passes, backtests look
better than reality, and `validate_strategy` could return `BACKTEST_PASS` (the
step before a human approves a strategy). Nothing warned about it.

Now:
- `validate-strategy` **refuses** while fees are unconfigured, before running anything, so the once-per-version holdout isn't used up.
- `backtest` refuses unless you pass `--allow-zero-fees`. With the flag, the output is marked `"fees_configured": false` with a warning.

No fee value was changed. The real Tiger schedule (the root `fees.yaml`)
becomes the bot's fee model in ROADMAP item 5.

## Branch
`fix/zero-fee-guard`, stacked on `chore/claude-commits-workflow` (handoff 008),
which is stacked on `fix/strategy-intake-integrity` (0.7, PR #15). Merge in
that order. This is the first feature committed by Claude Code under the new
workflow.

## Files changed
- `trading_bot/fees.py`: new `FeeModel.is_unconfigured` property. It is true when the minimum, per-share and regulatory fees are all 0; `profit_to_fee_multiple` doesn't count.
- `trading_bot/intake/pipeline.py`: `validate_strategy` raises `ValueError("Validation refused: fees are not configured ...")` after the existing holdout check, and **before** any backtest runs or the registry is written.
- `trading_bot/main.py`:
  - `backtest` and `validate-strategy` load the fee model once. With unconfigured fees they print `ZERO_FEES_MESSAGE` to stderr and return exit code 2, unless it's `backtest --allow-zero-fees`.
  - Backtest output now always includes `"fees_configured"`, plus a `"warning"` when fees are zero.
  - `validate-strategy` has no override flag.
- `tests/safety/test_zero_fee_guard.py` (new): 12 tests (see "Safety-critical?").
- `.github/workflows/ci.yml`: coverage ratchet raised from 77 to 80 (now 81.02%).
- `CLAUDE.md`: the sample backtest command gains `--allow-zero-fees`, with a note.
- `README.md`: documents the guard in the fee section.
- `docs/ROADMAP.md`: 0.8 → in review.

## Why
ROADMAP item 0.8, AUDIT S1 item 10. The human chose **"guard only, real fees
in item 5"**: no fee values change.

Deviation from the approved plan, flagged to the human: the plan said
zero-fee validation would return `REJECTED: fees not configured`. It refuses
before running instead, because a run would record a holdout use and lock
the strategy version out of validation. The intent is the same: zero-fee
validation can never pass.

## How to test
```
pytest -q tests/safety/test_zero_fee_guard.py
pytest -q --cov=trading_bot --cov-report=term-missing --cov-fail-under=80
ruff check . && ruff format --check . && mypy trading_bot
bandit -r trading_bot -ll && pip-audit
gitleaks dir . --redact=100 --no-banner
python -m trading_bot.main backtest --spec trading_bot/strategies/specs/opening_range_breakout.yaml --csv tests/data/sample_bars.csv --symbol AAPL
#   -> refusal on stderr, exit code 2
python -m trading_bot.main backtest --spec trading_bot/strategies/specs/opening_range_breakout.yaml --csv tests/data/sample_bars.csv --symbol AAPL --allow-zero-fees
#   -> JSON report with "fees_configured": false and a "warning"
```
Revert test: `git stash push trading_bot/fees.py trading_bot/intake/pipeline.py trading_bot/main.py`,
then `pytest -q tests/safety/test_zero_fee_guard.py`. Expect **11 failed and 1
passed**. The 1 only reads the config. Restore with `git stash pop`.

## Check results
- ruff check: PASS
- ruff format --check: PASS (88 files)
- mypy trading_bot: PASS (44 files)
- pytest: PASS, 200 passed (188 + 12 new). Coverage 81.02%.
- Revert test: 11 failed, 1 passed (as expected). After restoring, 12/12 pass.
- bandit -ll: PASS
- pip-audit: PASS
- gitleaks 8.30.1 `dir .`: no leaks found
- CLI: the default backtest is refused with exit 2; `--allow-zero-fees` returns `fees_configured: false` with a warning.
- No CRLF in changed files.

## Safety-critical?
**Yes: SAFETY-CRITICAL CHANGE** (the fee model, validation and the 2x fee
rule). What could go wrong, and what covers it:
- **A zero-fee validation passes, and a human approves on that basis.** Covered by `test_validation_refuses_zero_fees_without_recording_holdout`, `test_validation_default_fee_model_is_refused` and `test_cli_validate_refuses_zero_fees_and_has_no_override`. The registry is byte-for-byte unchanged and the CLI has no override.
- **A zero-fee validation uses up the holdout.** Covered by the refusal running before anything is written; the tests compare the registry before and after.
- **Someone reads a zero-fee backtest as real.** Covered by `test_cli_backtest_refuses_zero_fees` (exit 2, empty stdout) and `test_cli_backtest_zero_fees_needs_explicit_opt_in_and_says_so`.
- **Real fees get blocked by mistake.** Covered by `test_any_nonzero_cost_counts_as_configured`, `test_validation_with_real_fees_passes_the_guard` and `test_cli_backtest_with_real_fees_reports_configured`.
- **Fees get filled in later and the guard silently stops mattering.** Covered by `test_checked_in_fee_config_is_still_the_zero_placeholder`, which fails as a reminder to revisit (item 5).

No fee values, risk limits or stage rules changed. No existing test changed.
`ZERO_FEE_MODEL` library defaults are unchanged.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs
- [x] New inputs validated; YAML safe_load; no eval/exec/pickle (n/a)
- [x] Network calls have timeouts and use allowlisted hosts (n/a)
- [x] Logs mask sensitive values (n/a)
- [x] New dependencies justified and pip-audit clean (none)
- [x] bandit and gitleaks clean

## Design plan
Not applicable.

## Known limitations / TODOs
- Paper mode will need the same guard once it can trade (items 5 and 13); today it stops before trading anyway.
- `fees.yaml: slippage_bps` is still not read (item 2).

## Commits
- `fix(fees): refuse validation and backtests on placeholder zero fees`, the commit that adds this file (see `git log fix/zero-fee-guard`).

## Questions for the human
1. Confirm the deviation: zero-fee validation **refuses** instead of running and returning `REJECTED`, so the holdout isn't used up.
2. Phase 0.x is complete with this item. Next: item 1 (finish tooling and CI) or item 5 (the real Tiger fee model) first? Item 5 is a SAFETY item, so I'll bring a plan.

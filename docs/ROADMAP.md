# Roadmap

Process: docs/CLAUDE_CODE_KICKOFF.md (Part D feature loop). One item per
handoff in docs/handoff/. Large items are split. Claude Code moves an item to
"in review" when its handoff is written. The human moves it to "done" after
the PR is merged.

Status values: `todo` / `in progress` / `in review` / `done`.

**Every item's definition of done also includes:** all checks in
`.claude/skills/testing-rules` pass, coverage meets the floors (90% for risk/,
execution/, stages/ and fees, 75% overall), docs are updated, the handoff is
written, and CI (`checks` + `secrets`) is green on the pushed branch. SAFETY items also need the plan
approved by the human before coding, and a "SAFETY-CRITICAL CHANGE" handoff.

## Phase 0: audit and setup

| # | Item | Status | Definition of done (in addition to the above) |
|---|---|---|---|
| 0 | Audit and setup files | done | docs/AUDIT.md, CLAUDE.md, .claude/settings.json, nine skills, copilot-instructions, CI, pre-commit, dependabot, .gitignore, SECURITY.md, this roadmap, handoff 000. |

## Phase 0.x: audit fixes (from docs/AUDIT.md section 7)

| # | Item | Status | Definition of done |
|---|---|---|---|
| 0.1 | Baseline checks green | done | `ruff check`, `ruff format --check` and `mypy trading_bot` (with the new strict overrides) pass. Formatting and typing changes only; no behavior change; the test suite is unchanged and passes. |
| 0.2 | Untrack graphify-out | done | `git rm -r --cached graphify-out`; nothing under graphify-out/ is tracked. |
| 0.3 | SAFETY: calendar hotfix | done | Regression tests for 2024-11-29 (13:00 close), 2021-12-31 (open), and a Friday the 22nd in November (normal close). Flatten happens a configured number of minutes before an early close. |
| 0.4 | SAFETY: risk inputs fail closed | done | `data_age_seconds`, `halted`, `fees_ok` and `regime` are required arguments in `RiskEngine.assess_entry` and `TradeExecutor.enter`; tests show that omitting them cannot approve an order. |
| 0.5 | SAFETY: flatten every symbol | done | A failure on one symbol does not stop the others from being flattened; alert lists every failure; test with two positions where one fails. |
| 0.6 | SAFETY: broker close-side validation | done | `sell` only closes longs, `cover` only closes shorts; tests for both mismatches. |
| 0.7 | Security: strategy name and spec hash | in review (PR #15) | Spec `name` matches a strict slug pattern (path traversal test). Registry stores a content hash, and any content change without a version bump resets the status to `CANDIDATE`. |
| 0.8 | SAFETY: unconfigured fees | in review | Behavior decided by the human (refuse, or require an explicit flag) when fees.yaml is all zeros; tests cover it. |

## Features (kickoff Part E order)

| # | Item | Status | Definition of done |
|---|---|---|---|
| 1 | Tooling, CI, pre-commit, security baseline | in review | CI green on a PR, per-module coverage floors enforced, actions pinned to SHAs, gitleaks running, pre-commit hooks installed and passing. Test layout moved to tests/unit, integration, safety and fixtures. |
| 2 | Config and secrets loading | in review | Pydantic settings load every YAML (risk_limits.yaml is actually used), unknown keys rejected, secrets are `SecretStr`, no duplicated literal defaults in code, separate paper and live account ids in `.env.example`. Tiger confirmed (2026-12-08): same-day reuse of sale proceeds is allowed and there is no pattern-day-trader limit, so `settled_cash_only` can be revisited. |
| 3 | Clock, market calendar, time windows | in review | Injected Clock everywhere (no `datetime.now` in logic). An exchange-calendar library replaces the hand-written holidays. Entry windows and flatten time come from config. Tests run on a fake clock across holidays and early closes. |
| 4 | Data layer | in review | CSV source rejects mixed symbols and duplicate timestamps. BarStore stores UTC, returns datetimes and closes connections. Cleaning rules are documented. A read-only Tiger data source exists only behind verified calls or `TODO(verify tigeropen)`. |
| 5 | Fee model and 2x fee rule | in review | Decimal money, sell-side regulatory fees modeled, values from fees.yaml (filled in by the human), hypothesis property tests (fee never negative, always applied). |
| 6 | Position sizing | in review | Decimal quantities (also fixes the float-rounding dust in partial closes, AUDIT "Found later" 0.6), fractional precision and minimum order value from config, whole-share fallback, exposure cap applied in sizing, hypothesis tests (never above limits, rounding never increases risk). Tiger confirmed (2026-12-08): fractional quantity step 0.00001 share (5 decimals, so `fractional_precision` 3 is too coarse), minimum order USD 1.00, market and limit orders, regular hours only, and only selected symbols are fractional-eligible (per-symbol flag needed). |
| 7 | SAFETY: risk engine + ApprovedOrder + kill switch | in review (7a + 7b) | Brokers accept only `ApprovedOrder`, which only the risk engine can create. A safety test fails if any path reaches a broker order method without one. Risk state comes from the broker, not the caller. Total exposure cap. Kill switch and drawdown peak persisted across restarts. Exits are reduce-only. |
| 8 | SAFETY: PaperBroker | in review | Fills, stops, trailing stops (auto-ratcheting), conservative same-bar stop/target ordering that matches the backtester, gap-through-stop fills at the open, end-of-day flatten with retry and alert, client order ids, state reconciliation on startup. |
| 9 | Regime classifier | in review | Thresholds from config, wired into entries (CRASH blocks, JUMPY reduces size, spec `allowed_regimes` enforced; the risk engine already rejects unknown regimes since 0.4), unit tests per regime. |
| 10 | Spec engine + example strategies + Python base | in review | ET session dates for VWAP, opening range and prior day. Regular-session bars only for the opening range. Incremental indicators (no O(n²)). A look-ahead test for each example strategy. |
| 11 | Intraday backtester | todo | Uses the same risk engine, sizing and fee model as paper. Real walk-forward (rolling train/test). Parameter robustness. Holdout locked per spec content hash and recorded. No fabricated results. Apply regimes at each signal, as paper does (the `classify(session_closes(...))` helper exists since item 9). The human must OK new bar data for two safety tests (`test_fee_aware_sizing::test_backtest_uses_the_shared_sizer_with_the_position_cap` and `test_tiger_fee_model::test_backtest_charges_tiger_fees_on_each_side`): they enter right after a 20% one-bar jump, which is JUMPY under a CALM_TREND-only spec. |
| 12 | Strategy intake and registry lifecycle | todo | Lifecycle states validated; approvals are manual edits only; content changes reset status; registry schema validated. |
| 13 | Scheduler and intraday paper loop | todo | End to end in paper mode on a fake feed: premarket check, signal, risk, ApprovedOrder, fill, manage, flatten. JSON-lines decision log with decision_id. |
| 14 | Telegram alerts | todo | /status and /kill only, configured chat id only, [PAPER]/[LIVE] prefix, timeouts, fake transport in tests. |
| 15 | Premarket job + LLM news check | todo | Injected clock, headline count and length limits, OK/SKIP consumed by the loop as advisory SKIP only, model from config, host allowlist. |
| 16 | SAFETY: stages, deposit ledger, promotion_report | todo | Consistent drawdown units (fractions), Decimal money, report-only (never promotes or moves money), tests for every criterion. Done early (2026-12-08, human decision): strict stages.yaml schema with a per-stage fee rule (paper 1x, live >= 2x enforced); Stage 1 paper $1,000, Stage 2 paper $2,000. |
| 17 | End-of-day review report | todo | Generated from real paper state: trades, net P&L, fees, skips with reasons, issues. |
| 18 | Streamlit dashboard | todo | Follows the ui and frontend-design skills; design plan approved; read-only except the kill switch; binds to 127.0.0.1. |
| 19 | TigerBroker read-only + account-type check | todo | Every call verified against tigeropen source and docs. The account type must match the mode, or the bot refuses to start. Read-only `tiger_paper` integration tests. Tiger confirmed (2026-12-08): real-time US market data through OpenAPI is a separate paid subscription; price it before choosing a data feed. |
| 20 | SAFETY: TigerBroker guarded live orders | todo | Last item. The human verifies every `TODO(verify tigeropen)` first. Claude Code never runs it. Both live guards and the account check are enforced. |

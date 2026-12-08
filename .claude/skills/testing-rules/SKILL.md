---
name: testing-rules
description: Use whenever writing or changing code, fixing a bug, or preparing a handoff. Defines test layout, coverage, determinism and the exact checks to run.
---

# Testing rules

## Approach
- Test-first for logic: risk engine, fees, sizing, PaperBroker, spec engine,
  intake, stages/promotion, scheduler time windows.
- Bug fix: first write a failing regression test that reproduces the bug.
- Use hypothesis property tests for sizing and fees (never negative, never
  above limits, fees always applied, rounding never increases risk).

## Layout
- tests/unit/, tests/integration/, tests/safety/ (red-line tests),
  tests/fixtures/ (small CSV bar files, sample specs).
- The first draft keeps flat test files in tests/ and data in tests/data/;
  move them into this layout as each area is reworked (see docs/ROADMAP.md).

## Determinism
- No real network in tests. Fake Clock for time. Fixed random seeds.
  Fake broker, fake data source, fake LLM, fake notifier.

## Coverage
- >= 90% for risk/, execution/, stages/ and the fee model; >= 75% overall.
  Do not write meaningless tests to inflate coverage.

## Rules
- Never skip, xfail or delete a test to make the suite pass without
  explaining why in the handoff. Never touch tests/safety/ to weaken it.
- Every strategy (YAML or Python) has a look-ahead test.

## Checks to run before every handoff (all must pass)
Run them from the project venv (.venv, Python 3.11).
1. ruff check .
2. ruff format --check .
3. mypy trading_bot
4. pytest -q --cov=trading_bot --cov-report=term-missing
5. bandit -r trading_bot -ll
6. pip-audit
7. gitleaks detect --no-banner (if installed; otherwise say so)
Paste a short summary of each result into the handoff.

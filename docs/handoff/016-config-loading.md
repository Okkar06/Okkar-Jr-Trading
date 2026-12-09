# 016 - Config and secrets loading (ROADMAP 2)

## Summary
- **`risk_limits.yaml` is now actually used.** It's loaded through a strict schema (`RiskLimitsConfig`) and is the **single source** of the default risk limits. `RiskLimits()`, `assess_entry(data_stale_seconds=...)`, the JUMPY size factor, and the backtester's risk fraction and position cap all take their defaults from it. **No values changed.** A new safety test pins the approved values, so an accidental YAML edit fails CI.
- **`universe.yaml` is loaded strictly** (`UniverseConfig`): upper-case tickers, no duplicates, no unknown keys, and `fractional_live_symbols` must be a subset of `symbols`. The intake pipeline, the CLI and `universe.py` use it.
- **No duplicated literal defaults** for these settings. The `TradeExecutor` and `run_backtest` defaults come from `Settings` and `risk_limits.yaml`, and `Settings.jumpy_size_factor` is removed (it duplicated the YAML). The backtest CLI now passes the environment-loaded fractional settings; the defaults are the same.
- **Secrets are `SecretStr`** on `Settings`: `openai_api_key`, `xai_api_key`, `tiger_id`, `tiger_paper_account` and `tiger_live_account`, plus `tiger_private_key_path` as a plain path. An empty value means missing. `LLMClient` accepts `api_key: SecretStr` and unwraps it only for the SDK call.
- **`.env.example` has separate `TIGER_PAPER_ACCOUNT` and `TIGER_LIVE_ACCOUNT`**, replacing `TIGER_ACCOUNT`.
- `.env` is now read as UTF-8.

## Branch
`feat/config-loading`, stacked on `chore/tooling-baseline` (item 1) →
`feat/persisted-risk-state` → … (see handoff 014 for the rest of the stack).

## Files changed
- `trading_bot/config/loaders.py` (new): `RiskLimitsConfig`, `UniverseConfig`, `load_risk_limits`, `load_universe`, and file constants. The models are strict (no strings or bools where numbers belong), frozen, and reject extra keys.
- `trading_bot/risk/engine.py`: `RiskLimits` field defaults, the `data_stale_seconds` default and the `apply_regime_sizing` default now come from the YAML, loaded at import (fail closed). **Validation and logic are unchanged.**
- `trading_bot/execution/engine.py` and `trading_bot/backtest/engine.py`: defaults come from `Settings()` and the YAML.
- `trading_bot/config/settings.py`: the secret fields (with an empty-to-None validator), `jumpy_size_factor` removed, and `.env` read with `encoding="utf-8"`.
- `trading_bot/ai/client.py`: an `api_key: SecretStr | None` parameter. The environment fallback is wrapped in `SecretStr`, and a blank key fails closed (SKIP).
- `trading_bot/universe.py`, `trading_bot/intake/pipeline.py` and `trading_bot/main.py` use `load_universe()`. `main backtest` passes the fractional settings from `Settings.from_env()`.
- `.env.example`, `SECURITY.md`, `ARCHITECTURE.md` (a new Configuration section), and `docs/ROADMAP.md` (2 → in review).
- Tests:
  - `tests/unit/test_config_loading.py` (new, 29 tests): YAML matches the code defaults, no literal duplicates (signature checks), invalid or missing or extra risk keys and invalid universes are rejected, secrets are never shown in repr, str or JSON, `.env.example` keys are empty and the accounts are separate, the LLM key isn't logged, and a blank key means SKIP.
  - `tests/safety/test_risk_limits_config.py` (new, 2 tests): pins the approved limit values.

## Why
ROADMAP item 2 (AUDIT: risk_limits.yaml was never loaded; defaults were
repeated in three places; plain-string secrets; a single `TIGER_ACCOUNT`).

## How to test
```
pytest -q tests/unit/test_config_loading.py tests/safety/test_risk_limits_config.py
pytest -q --cov=trading_bot --cov-report=json:coverage.json --cov-fail-under=80
python scripts/check_coverage_floors.py coverage.json
ruff check . && ruff format --check . && mypy trading_bot && pre-commit run --all-files
bandit -r trading_bot -ll && pip-audit && gitleaks dir . --redact=100 --no-banner
python -m trading_bot.main backtest --spec trading_bot/strategies/specs/opening_range_breakout.yaml --csv tests/fixtures/sample_bars.csv --symbol AAPL
```

## Check results
- ruff check: PASS
- ruff format --check: PASS (112 files)
- mypy trading_bot: PASS (50 files)
- pytest: PASS, 389 passed (359 + 30 new). Coverage 86.56%.
- Per-module floors: PASS. risk 95.24%, execution 95.30%, stages 96.80%, fees.py 95.49%, sizing.py 100%.
- pre-commit run --all-files: PASS
- bandit -ll: PASS
- pip-audit: PASS (no known vulnerabilities)
- gitleaks `dir .`: no leaks found
- Backtest CLI smoke test: runs; Stage 1, equity 1000, the same output shape as before.

## Safety-critical?
It touches `risk/engine.py`, but only **where** the default limits come from,
not their values or any check. What could go wrong, and what covers it:
- **A YAML edit silently changes a limit.** Covered by `test_risk_limits_yaml_holds_the_approved_values` and `test_risk_engine_defaults_match_the_approved_values`.
- **A bad or partial YAML falls back to a default.** It can't: a strict schema is loaded at import, so the bot doesn't start. Covered by `test_invalid_risk_limits_file_is_rejected` (11 cases) and `test_missing_risk_limit_is_rejected`.
- **A secret leaks into logs.** Covered by `test_secrets_are_secretstr_and_never_shown` and `test_llm_client_uses_a_secret_key_without_logging_it`.

Every existing safety test passes unchanged.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs (test values are fake; `.env.example` values are empty, and a test checks that)
- [x] New inputs validated; YAML safe_load; no eval/exec/pickle (strict schemas for both YAML files)
- [x] Network calls have timeouts and use allowlisted hosts (unchanged)
- [x] Logs mask sensitive values (SecretStr)
- [x] New dependencies justified and pip-audit clean (none)
- [x] bandit and gitleaks clean

## Known limitations / TODOs
- **Entry windows and flatten time** (`5`/`30` minutes, `15:50`, and the early-close minutes) are still literal defaults in `market.py`, `execution/engine.py` and `backtest/engine.py`. Item 3 moves them to config together with the injected Clock.
- **`stages/promotion.py`** still reads the `promotion` section of `stages.yaml` with plain `load_yaml`. The strict `StagesConfig` schema covers the stage list; moving promotion onto it is part of SAFETY item 16.
- **`settled_cash_only`** (default `true`) isn't used by any code yet. Tiger confirmed that same-day reuse of sale proceeds is allowed and there is no pattern-day-trader limit, so it can be set to `false` when the paper loop starts using cash (item 13). That's a human decision; I left it unchanged.
- **`TigerBroker` doesn't read the account settings yet** (item 19 adds the paper/live account check).

## Commits
- `feat(config): strict YAML loaders, single source of defaults, SecretStr secrets`, the commit that adds this file.

# Phase 0 audit

Date: 2026-12-08. Baseline: `main` at `50c175c`. Branch: `chore/phase0-setup`.
Scope: every file under `trading_bot/` and `tests/`, plus `docs/PLAN.md`,
`README.md`, `ARCHITECTURE.md`, `docs/PORTING_GUIDE.md` and `pyproject.toml`.
I used the graphify graph (`graphify-out/GRAPH_REPORT.md`) for navigation.
Every finding marked **confirmed** was reproduced by running the code in the
Phase 0 virtualenv (Python 3.11.18). The others come from reading the code.

## 1. Check results (baseline, before any code change)

| Check | Result |
|---|---|
| `ruff check .` (ruff 0.17.6) | **FAIL**: 20 findings (3 BLE001 blind except, 3 B008 call in default arg, 3 I001 import order, 2 C408, plus SIM201, UP037, TRY004, RET501, RUF022, PLR1711, TRY203, RUF007, FURB162). 7 are auto-fixable. |
| `ruff format --check .` | **FAIL**: 22 of 53 files would be reformatted |
| `mypy trading_bot` (mypy 2.4.1, no config) | **FAIL**: 25 errors in 4 files (`execution/paper.py` Optional access, `execution/engine.py` `_reject` returns None, `stages/promotion.py` annotation, `ai/client.py` OpenAI kwargs and `str \| None`) |
| `pytest -q --cov=trading_bot` | **PASS**: 20 passed in about 50 s. Coverage **65%** overall (target 75%). risk 74%, execution/engine 54%, paper 76%, fees 83%, stages/promotion 84% (target 90% each). |
| `bandit -r trading_bot -ll` | PASS: no medium or high findings |
| `pip-audit` | PASS: no known vulnerabilities (the local package itself is skipped because it is not on PyPI) |
| `gitleaks detect` | **Not run**: gitleaks is not installed on this machine |

Notes:
- `pyproject.toml` allows `ruff>=0.8,<1`. The newer default rule set in ruff
  0.17 explains several of the findings. Ruff is now pinned (see the handoff).
- Only Python 3.14 is installed system-wide, so the venv uses CPython 3.11.18
  via `uv` to match `requires-python` and CI.
- The suite takes about 6.5 s warm. The first cold run took about 50 s.
  Separately, `spec_engine.signal` recomputes every indicator over the full
  history on every bar (O(n²)), which will matter for multi-month validation.
- After this branch adds `branch = true` to the coverage config, the same
  tests report **59%** (statements plus branches) instead of 65% (statements
  only).
- After this branch adds a mypy config with strict flags for risk/,
  execution/, stages/ and fees, mypy reports **45** errors: the 25 above plus
  20 new strict-mode findings in those modules.

## 2. What works, what is broken, what is stubbed

**Works (baseline quality, with the caveats in section 4)**
- Strategy spec schema: pydantic with `extra="forbid"`, an indicator and
  operator allowlist, a universe subset check, and shorts rejected while
  `ALLOW_SHORTS=false` (`strategies/spec_engine.py`).
- `yaml.safe_load` is used everywhere YAML is read.
- Fee model plus the 2x fee hurdle (`fees.py`), and fractional or whole-share
  sizing that rounds down.
- PaperBroker: next-bar-open fills with slippage, fees, partial closes,
  realized and unrealized P&L net of entry fees.
- Single-symbol next-bar-open backtester with stop, target, trailing stop and
  intraday flatten (`backtest/engine.py`).
- Risk engine checks: kill switch, CRASH regime, staleness, halt, session and
  entry window, daily loss, max positions, per-symbol exposure, and short
  gates (`risk/engine.py`).
- Live mode refuses to start: it needs both `LIVE_TRADING=true` and
  `--confirm-live`, and even then `TigerBroker.require_live_guards()` always
  raises. Paper mode also refuses because there is no feed or scheduler.
- Strategy intake: imports land at `CANDIDATE`, a version change resets the
  status, and a holdout use is recorded once per version.
- Promotion report with `DO NOT ADD FUNDS` logic, and a separate deposit ledger.
- LLM news check fails closed to `SKIP` on any error. It has a timeout of 10 s
  and no retries.

**Stubbed or placeholder**
- `TigerBroker` and `TigerDataSource`: every method raises.
- `TelegramNotifier.send`: raises `NotImplementedError`.
- `dashboard/app.py`: raises.
- `strategies/custom/example_stub.py`: always returns False.
- `main.py paper` / `live`: they always raise. There is no scheduler,
  real-time loop, reconciliation or client order ids.

**Present but not wired into anything**
- `regime/classifier.py`: `classify()` is never called. Spec
  `allowed_regimes` is validated but never enforced, by the backtester or
  anything else.
- `premarket/job.py`: LLM OK/SKIP decisions are produced but nothing consumes
  them.
- `config/risk_limits.yaml`: **never loaded**. `RiskLimits` uses hard-coded
  defaults that happen to match it today (confirmed by grep).
- `fees.yaml: slippage_bps`, `Settings.flatten_time`,
  `no_entry_minutes_after_open/before_close`, `settled_cash_only` and
  `fractional_order_types` are defined but not read by the code paths that
  need them. Defaults are duplicated as literals (`time(15, 50)`, `5.0` bps,
  `5` / `30` minutes).
- `review/report.py`: the CLI always writes an empty report.

## 3. tigeropen calls

**There are none.** No module imports `tigeropen` (confirmed by grep). Every
Tiger path is a placeholder that raises, so there are no invented calls to
flag. `tigeropen 3.9.5` installs cleanly from the `broker` extra; nothing
uses it yet. Open `TODO(verify tigeropen)` items:

| File:line | Item |
|---|---|
| `trading_bot/data/tiger_source.py:5` | historical bars API and intervals |
| `trading_bot/execution/tiger.py:9` | read-only account API |
| `trading_bot/execution/tiger.py:12` | read-only positions API |
| `trading_bot/execution/tiger.py:15` | quote API |
| `trading_bot/execution/tiger.py:20` | fractional order support, order types, precision |
| `trading_bot/execution/tiger.py:21` | shortability and earnings restrictions |
| `trading_bot/execution/tiger.py:22` | settlement, same-day proceeds reuse, day-trading limits |

Missing per the broker-tigeropen rules: a check that the account type matches
the mode at startup, separate paper and live account ids, and loading
credentials from a path outside the repo. `.env.example` has one
`TIGER_ACCOUNT` and no mode split.

## 4. Gaps against PLAN.md and the safety rules

Severity scale: **S1** could lose money or trade when it should not once the
loop is live. **S2** wrong results or a weakened guard. **S3** hygiene.

### S1: safety-critical
1. **No ApprovedOrder pattern** (`execution/paper.py:53`, `execution/engine.py`).
   `PaperBroker.submit_market_order` is public and takes raw arguments. Any
   code can open a position without the risk engine. `TradeExecutor` is the
   only gate by convention. Exits (`_close`, `flatten`, `_emergency_flatten`)
   correctly skip the entry checks, but nothing forces them to only *reduce*
   positions.
2. **Early-close calendar bug: confirmed.** `market.py:69`: the
   day-after-Thanksgiving check uses `22 <= day <= 28`, but that Friday falls
   on the 23rd to the 29th. On **2024-11-29** the code thinks the market
   closes at 16:00, not 13:00. `entry_time_allowed(14:30)` returns True after
   the real close, and the 15:50 flatten would run after the market had
   already closed. Live, positions would be held overnight. It also wrongly
   treats a Friday the 22nd as an early close.
3. **Flatten on early-close days happens at the close bell** (`market.py:99`).
   `flatten_due` uses `min(flatten_at, close)`, so on a 13:00 close it flattens
   at 13:00 exactly, with no time to fill. It should be close minus a buffer.
4. **Risk inputs fail open by default** (`risk/engine.py:47-58`,
   `execution/engine.py:52-53`). `data_age_seconds=0` and `halted=False` are
   defaults. A caller that omits them gets "fresh, not halted". **Confirmed:**
   `assess_entry` approves an order with no data-age information. These
   should be required arguments (fail closed).
5. **Risk state is caller-supplied, not broker-derived.** `daily_pnl` and
   `exposures` are passed in by the caller. `TradeExecutor.enter` does not use
   `broker.daily_pnl` or `broker.positions()`. Max positions, exposure and
   daily loss are only as correct as the caller. Daily loss also ignores
   unrealized losses.
6. **Kill switch, drawdown peak and trades-per-day are in memory only.** A
   restart clears an active kill switch and resets the peak equity.
7. **One failed flatten stops all the others** (`execution/engine.py:153-171`).
   After 3 attempts on one symbol, `flatten` raises, so the remaining symbols
   are never flattened. It should try every symbol, then alert and raise.
8. **Shorts gate collapses** (`execution/engine.py:96`). It passes
   `shorts_ready=self.risk.allow_shorts`, so the two independent switches
   become one. Not exploitable today because `ALLOW_SHORTS=false` and specs
   reject shorts, but it breaks the "independent gates" design.
9. **Approved specs can change without a version bump**
   (`intake/pipeline.py:28-44`). Re-importing a spec with the same version
   overwrites the YAML but keeps a `PAPER_APPROVED` or `LIVE_APPROVED`
   status. The registry should store a content hash and reset on any change.
10. **Fees default to zero, which turns off the 2x fee rule.** `fees.yaml` is
    all `0.00` placeholders and `FeeModel()` defaults to zero, so
    `profitable_after_fees` always passes. Nothing warns or refuses when fees
    are unconfigured.

### S2: correctness and research integrity
11. **The backtest does not use the risk engine.** No exposure cap (sizing can
    use 100% of cash versus the 50% limit), no daily-loss limit, no max trades
    per day, no regime check, no JUMPY size reduction. Backtest and paper
    therefore follow different rules, and backtests look better than paper
    would.
12. **Backtest stop fill ignores gaps** (`backtest/engine.py:134-135`). When a
    bar opens below the stop, the fill is at the stop price, not the open.
    This is optimistic.
13. **Backtest can drive cash negative** (`backtest/engine.py:107-110`). When
    quantity is clipped to `cash / entry`, the entry fee is ignored. The fee
    hurdle is also checked against the pre-clip quantity.
14. **The day-change exit skips slippage** (`backtest/engine.py:129`).
15. **PaperBroker vs backtest disagree when stop and target hit in the same
    bar.** The executor's `manage_bar` checks the target first (optimistic).
    The backtester checks the stop first (conservative).
16. **PaperBroker accepts a close side that does not match the position.
    Confirmed:** closing a long with `"cover"` takes 20 out of cash instead of
    adding 10. `sell` on a short is wrong the same way.
17. **Session indicators use the timestamp's own date, not the ET date**
    (`spec_engine.py:148, 157, 163`). With UTC timestamps, VWAP, the opening
    range and the prior day break at UTC midnight. The opening range also
    counts pre-market bars if any are present.
18. **A multi-symbol CSV without `--symbol` mixes symbols into one series**
    (`data/csv_source.py:18`, `main.py:71`). There is no check for duplicate
    timestamps either.
19. **Calendar gaps: confirmed.** 2021-12-31 is marked a holiday (NYSE does
    not observe New Year's Day when it falls on a Saturday). Unscheduled
    closures such as 2025-01-09 are not handled. The kickoff asks for an
    exchange-calendar library.
20. **"Walk-forward" is only in-sample sub-periods** (`intake/pipeline.py:82-93`).
    Parameter robustness also runs only on the training window. This is
    documented as incomplete. Also, the holdout lock is keyed only on version,
    so validation can run exactly once per version, even on different data.
21. **`BarStore` compares ISO timestamp strings**, so ordering breaks across
    different UTC offsets, and `load()` returns timestamps as strings, not
    datetimes. Connections are never closed.
22. **Promotion drawdown units are mixed.** `promotion_report` takes
    `max_drawdown_pct` in percent, while the config and `RiskLimits` use
    fractions. Passing `0.2` (20%) would pass.
23. **Floats are used for money** (cash, fees, P&L, quantities). The backend
    rules require Decimal.
24. **No injected Clock**: `premarket/job.py:10` calls `datetime.now`.
25. **`TradeExecutor` is typed to `PaperBroker` and reads private
    `_last_prices`**, so it cannot accept another broker through
    `BrokerInterface` as written.

### S3: hygiene
26. Decision logs have no `decision_id` linking signal, risk, order and fill.
    No JSON log handler or log file is configured.
27. `Settings.from_env` copies every `.env` line into `os.environ`, including
    keys it does not use. Secrets are plain `str`, not `SecretStr`.
28. LLM model names are hard-coded (`ai/client.py:41`). There is no
    confidence threshold and no host allowlist.
29. The fee model treats regulatory fees as per-share on both sides. The SEC
    fee is sell-side and notional-based, and FINRA TAF is sell-side per share.
    It needs real values from Tiger's schedule anyway.

## 5. Security

| Area | Finding |
|---|---|
| Secrets in repo | None found. `.env.example` has placeholders only. gitleaks was not run because it is not installed. |
| `.gitignore` | Was missing `*.pem`, `*private_key*`, `tiger_openapi_config.properties`, `logs/`, `graphify-out/`, `.coverage`, `htmlcov/`. **Fixed in this branch.** |
| `graphify-out/` tracked | **It was committed in `50c175c`**, including `graph.json`, the cache and `.graphify_root` (an absolute local path). It is now ignored but still tracked. It must be removed from the index (`git rm -r --cached graphify-out`). See the handoff. |
| Path traversal | **Confirmed.** `import_strategy` writes to `SPECS_DIR / f"{spec.name}.yaml"` and `name` is unconstrained (`../../escape` is accepted). A crafted spec can write outside `specs/`. Fix: constrain `name` to `^[a-z0-9][a-z0-9-]{0,63}$`. |
| YAML | `safe_load` everywhere. Good. |
| SQL | Parameterized queries. Good. |
| Network timeouts | LLM: 10 s, 0 retries. No other network code yet. |
| Logging | No secrets are logged today. The LLM warning logs only the exception type. Good. |
| LLM injection | Output is parsed into a strict pydantic schema, and anything else becomes SKIP. Headline length and count are not limited. |
| Dependencies | Ranges, not pins. The dev extra was missing mypy, bandit, pip-audit, pytest-cov, hypothesis and pre-commit (added in this branch). |
| CI | There was none. Added in this branch, read-only permissions. |

## 6. Missing or weak tests

- No `tests/unit`, `tests/integration`, `tests/safety` or `tests/fixtures`
  layout. `tests/data/sample_bars.csv` has 5 rows.
- **No test proves the broker is unreachable without risk approval.** This is
  the most important missing safety test, and it needs the ApprovedOrder
  design first.
- No tests for: the regime classifier (0%), the premarket job (0%), the CSV
  source (31%), BarStore (57%), review (20%), `validate_strategy` (42%), the
  executor's `manage_bar`, trailing logic and emergency flatten (54%), or
  early-close days.
- No hypothesis property tests for sizing or fees.
- The look-ahead test only checks `signal()` on a truncated list. It does not
  prove the backtester never reads bar `i+1` before deciding at bar `i`.
  Neither example YAML strategy has its own look-ahead test.
- `test_live_requires_both_guards` does not cover the case where both guards
  are set (TigerBroker should still refuse).
- The calendar tests miss the confirmed bugs above (2024-11-29, 2021-12-31).

### Found later (ROADMAP 0.3, cross-check against exchange_calendars)
- **S1: wrong Good Friday.** `_easter()` used `year // 4` and `year % 4`
  where the algorithm needs `century // 4` and `century % 4`. Good Friday
  came out wrong in 15 of 16 years from 2015 to 2030. The bot treated Good
  Friday as a trading day (market closed) and marked another day as a
  holiday. Fixed in 0.3.

### Found later (ROADMAP 0.6, deferred to item 6 by the human)
- **S2: float rounding in partial closes** (`execution/paper.py`). Closes
  compare quantities exactly (`remaining == 0`, `quantity > abs(position)`).
  With fractional shares, float arithmetic can leave a dust position (for
  example 5e-17 shares) that is never deleted, or reject a full close as
  "exceeds position" by a rounding hair. Flatten always closes the exact
  stored quantity, so it is not hit today. Fix with Decimal quantities in
  ROADMAP item 6.

## 7. Prioritized fix list

Proposed as Feature 0.x items. Each needs human approval before work starts.
Items marked SAFETY get the trading-safety process.

| # | Item | Severity |
|---|---|---|
| 0.1 | Make the baseline checks green: `ruff --fix`, `ruff format`, fix the 25 mypy errors. No behavior change. | S3, blocks CI |
| 0.2 | Remove `graphify-out/` from the git index | S3 |
| 0.3 | SAFETY: calendar fixes (day after Thanksgiving, NYD Saturday rule, flatten buffer before early close), with regression tests. Superseded later by roadmap item 3. | S1 |
| 0.4 | SAFETY: make `data_age_seconds` and `halted` required in risk and executor (fail closed) | S1 |
| 0.5 | SAFETY: flatten every symbol even if one fails, then alert and raise | S1 |
| 0.6 | SAFETY: PaperBroker validates that the close side matches the position direction | S2 |
| 0.7 | Security: constrain the strategy `name` (path traversal) and store a spec content hash that resets approval when the content changes | S1/security |
| 0.8 | SAFETY: refuse paper or backtest runs while `fees.yaml` is unconfigured, or require an explicit `--allow-zero-fees` (needs a human decision) | S1 |

Everything else (ApprovedOrder, broker-derived risk state, persisted kill
switch, Decimal, Clock, the exchange-calendar library, a backtest that shares
the risk engine, a real walk-forward) belongs to roadmap items 2 to 13 in
`docs/ROADMAP.md`.

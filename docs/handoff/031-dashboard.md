# 031 - Local read-only dashboard (ROADMAP 18)

The human approved the plan on 2026-12-11 (items 12-20). Adding Streamlit was asked about separately and approved the same day: "Yes, add it locked down" (usage stats off, 127.0.0.1 only, read-only except the kill switch, pip-audit must pass).

## Design plan (frontend-design skill)
- **Product:** a calm personal trading cockpit for one person, glanced at on a phone during market hours.
- **Color tokens:**
  - ink `#1F2328` (text);
  - paper `#FAFAF7` (background);
  - muted `#667085` (labels and captions);
  - gain `#1A7F5A` and loss `#B42318`, always with + or −, never color alone;
  - signal `#B54708`, reserved for LIVE mode and the kill switch only.
- **Streamlit's own palette:** the theme sets only `primaryColor = "#2F5D8A"` for widgets. Gain and loss use Streamlit's green and red text, LIVE uses its orange background, and light and dark mode follow the system.
- **Type:** the system UI stack (`font = "sans serif"`), with tabular numerals for every figure (one static CSS rule). The scale is the page title, a section heading and body text.
- **The one bold element:** today's net P&L after fees as a large signed figure, with a meter of the daily loss limit used underneath. Everything else is quiet tables and captions.
- **Wireframe** (phone; desktop is the same single centered column, wider):
```
PAPER · Stage 1 · 10:42 ET
[✓ Running]            Last update: 10:41 ET
Today's net P&L after fees
## +$3.12
[██░░░░░░░░] Daily loss limit used: 0% of $20.00
Fees today $1.00 | Drawdown 0.4% (max 15%) | Equity $1,003.12
Open positions      (table)
Net P&L today       (line, USD, ET)
Recent decisions    (table: time, symbol, decision, reason)
Alerts              (plain text)
──────────────
Stop trading
[ ] I want to stop all new trades now
[Stop trading now]  (disabled until ticked)
```
- **Principles:** what matters first (the mode, whether it's running, money against the limit); stale or broken data is said plainly with what to do; one action, guarded.
- **Critique pass:** not done visually; I couldn't open the page in a browser here. I left per-strategy results off the page because they are in the end-of-day review and would repeat the P&L figure on a phone. A visual review is still to do (see Known limitations).

## Summary
- **`trading_bot/dashboard/view.py`:** `build_view(state_dir, clock, mode, stage)` is a pure view model built from the paper session's files. It covers:
  - the mode and stage;
  - the status: running, kill switch active (with reason), no recent activity, or market closed;
  - data freshness from the loop's new `heartbeat.json`. It is stale when the market is open and no bar has been handled for 5 minutes, and stale is shown, not hidden;
  - today's net P&L after fees, fees today, the daily-loss-limit used, and drawdown against the maximum;
  - open positions, the last 15 decisions with reasons, alerts, and the net P&L by exit time;
  - plain-language errors for missing or unreadable files.
- **`trading_bot/dashboard/app.py`:** a Streamlit page that only renders the view.
  - **The only control** is a confirmation checkbox plus "Stop trading now". The button is disabled until the box is ticked, and pressing it turns the kill switch on with the reason "kill switch set from the dashboard". Once the switch is on, the page shows no control; only `reset-kill-switch --confirm` turns it off.
  - **Untrusted text** (reasons, symbols) goes into tables or `st.text`, never into markdown or HTML.
- **Local only, no telemetry:**
  - `.streamlit/config.toml` sets `address = "127.0.0.1"`, `headless = true`, `enableXsrfProtection = true` and `gatherUsageStats = false`;
  - `trading-bot dashboard` always passes `--server.address 127.0.0.1` and `--browser.gatherUsageStats false` as flags, so they hold whatever the working folder is, and refuses ports below 1024.
- **The paper loop writes `heartbeat.json`** (the last bar handled) when bars arrive. It's a freshness hint, written without `fsync`; a failed write is only logged.
- **Dependency:** `streamlit>=1.40,<2` as the optional `dashboard` extra (1.68.0 installed), and pip-audit is clean. CI and the CLAUDE.md venv command now install the `dashboard` extra.

## Branch
`feat/dashboard`, from `main` (after item 17).

## Files changed
- New: `trading_bot/dashboard/view.py`, `.streamlit/config.toml`.
- Rewritten: `trading_bot/dashboard/app.py` (was a placeholder).
- `trading_bot/main.py` (`dashboard` command, `dashboard_command`) and `trading_bot/paper_loop.py` (heartbeat).
- `pyproject.toml` (`dashboard` extra), `.github/workflows/ci.yml` (install it), `CLAUDE.md` (venv command), `.gitignore` (`data/heartbeat.json*`, `data/replay/`).
- New: `tests/safety/test_dashboard.py` (13, including Streamlit `AppTest` runs of the real page).
- `ARCHITECTURE.md` (new "Dashboard" section) and `docs/ROADMAP.md` (18 → in review).

## How to test
```
pytest -q tests/safety/test_dashboard.py
pytest -q --cov=trading_bot --cov-report=json:coverage.json --cov-fail-under=80
python scripts/check_coverage_floors.py coverage.json
ruff check . && ruff format --check . && mypy trading_bot && pre-commit run --all-files
bandit -r trading_bot -ll && pip-audit && gitleaks dir . --redact=100 --no-banner
```
To see it: `trading-bot paper --replay tests/fixtures/sample_bars.csv --symbol AAPL --state-dir data/replay`, then `trading-bot dashboard --state-dir data/replay` and open http://127.0.0.1:8501.

## Check results
- ruff check: PASS
- ruff format --check: PASS
- mypy trading_bot: PASS (59 files)
- pytest: PASS, 804 passed. Coverage 95.86%; `dashboard/app.py` 85.7%, `dashboard/view.py` 89.1%.
- Per-module floors: PASS. risk 96.09%, execution 97.60%, stages 98.48%, fees.py 95.49%, sizing.py 100%.
- bandit -ll: PASS (the launcher's `subprocess.run` uses a fixed argument list with no shell; it is marked `nosec` with the reason on the line above)
- pip-audit: PASS, Streamlit and its dependencies included
- gitleaks `dir .`: no leaks found
- pre-commit run --all-files: PASS

## Safety-critical?
It touches the kill switch (it can only turn it on) and adds a local web server. What could go wrong, and what covers it:
- **The page is reachable from the network, or phones home.** Covered by `test_streamlit_config_is_local_and_sends_no_usage_stats` and `test_the_launcher_always_passes_local_and_no_telemetry_flags`.
- **A control that adds risk.** `test_the_only_control_is_the_kill_switch_behind_a_confirmation` checks the real page: one button, one checkbox, and no inputs, selects, sliders, radios or toggles.
- **A kill switch without confirmation, or one that can be undone.** Covered by `test_confirmed_kill_switch_turns_on_and_persists`; once it is on, no controls remain.
- **Wrong or stale numbers shown as current.** Covered by `test_view_matches_the_paper_account`, `test_stale_data_is_shown_not_hidden` and `test_loss_limit_usage_and_drawdown`.
- **Injection through log text.** `test_untrusted_text_is_never_rendered_as_markdown`.
- **LIVE isn't obvious.** `test_live_mode_is_unmistakable`.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs
- [x] New inputs validated (state files through their strict loaders; log lines are untrusted and never rendered as markup)
- [x] Network calls have timeouts and use allowlisted hosts (the server binds to 127.0.0.1; no outgoing calls, telemetry off)
- [x] Logs mask sensitive values (the page shows no account ids or keys)
- [x] New dependencies justified and pip-audit clean (Streamlit, approved by the human)
- [x] bandit and gitleaks clean

## Known limitations / TODOs
- **Equity is at cost.** It's cash plus open positions at entry price, because the paper state doesn't save marks. A live feed (item 19) can add a market value.
- **No screenshot critique.** I couldn't screenshot the running page here; the layout was checked through `AppTest`. Please look at it on your phone and say what to change.
- **No authentication.** Exposing the dashboard beyond 127.0.0.1 needs authentication first (security skill). It isn't built; keep it local.

## Commits
- `feat(dashboard): local read-only streamlit dashboard with a guarded kill switch`, the commit that adds this file.

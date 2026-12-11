# 027 - SAFETY-CRITICAL CHANGE: Telegram alerts, /status and /kill (ROADMAP 14)

Pre-approved by the human on 2026-12-11 (items 12-20). It touches the kill switch and fixes an executor bug found while testing it.

## Summary
- **`trading_bot/alerts/telegram.py`** (replaces the stub):
  - **`TelegramNotifier`:** alerts prefixed `[PAPER]` or `[LIVE]`, cut to Telegram's 4,096-character limit, sent only to the configured chat.
  - **`TelegramCommands.poll()`:**
    - answers the configured chat id only;
    - `/status` is a read-only summary (mode, kill switch, equity net of fees, trades today, open positions; no account ids);
    - `/kill` turns the kill switch on and persists it;
    - everything else (`/reset`, `/live`, `/buy`, free text) only gets "Only /status and /kill are available.";
    - nothing can turn the kill switch off;
    - malformed updates are ignored, and each update is acknowledged once (offset).
  - **`HttpsTelegramTransport`:**
    - the host is fixed to `api.telegram.org`;
    - stdlib `http.client.HTTPSConnection` with a default SSL context (certificate and host-name checks);
    - a timeout on every request (default 10 s, at most 60 s); the response is read up to 1 MB;
    - errors carry only the method and status. The original exception, which holds the URL with the token, is dropped (`from None`).
  - **`telegram_from_settings`:** returns `None` unless both `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` are set.
- **Settings:** `telegram_bot_token` and `telegram_chat_id` are `SecretStr`, and empty means missing. Placeholders were added to `.env.example`.
- **`run_session(on_poll=...)`** runs the command poll before each step, so a `/kill` takes effect before the next bar is handled.
- **Executor fix (found by the new tests).** With the kill switch already on for any reason, `TradeExecutor.enter` fell into the drawdown branch: `update_drawdown` returns the kill-switch state. So it logged "maximum drawdown kill switch" and **emergency-flattened every position**, even after a manual `/kill`. Now an existing kill switch refuses with "kill switch active", and open positions keep their stops, targets and the end-of-day flatten. A fresh drawdown breach still trips the switch and emergency-flattens, as before; the existing safety tests for that pass unchanged.

## Branch
`feat/telegram-alerts`, from `main` (after item 13).

## Files changed
- `trading_bot/alerts/telegram.py` (rewritten), `trading_bot/config/settings.py`, `.env.example`.
- `trading_bot/paper_loop.py` (`on_poll`) and `trading_bot/execution/engine.py` (early kill-switch refusal).
- New: `tests/safety/test_telegram.py` (44 tests, with a fake transport and a fake HTTPS connection; no network).
- `ARCHITECTURE.md` (new "Alerts and remote commands" section) and `docs/ROADMAP.md` (14 → in review).

## How to test
```
pytest -q tests/safety/test_telegram.py
pytest -q --cov=trading_bot --cov-report=json:coverage.json --cov-fail-under=80
python scripts/check_coverage_floors.py coverage.json
ruff check . && ruff format --check . && mypy trading_bot && pre-commit run --all-files
bandit -r trading_bot -ll && pip-audit && gitleaks dir . --redact=100 --no-banner
```
Revert test: `git stash push -- trading_bot/execution/engine.py` makes 2 tests fail: the kill in a running session and the manual kill without a flatten. The Telegram module is new code, so reverting it is an import error.

## Check results
- ruff check: PASS
- ruff format --check: PASS
- mypy trading_bot: PASS (58 files)
- pytest: PASS, 706 passed (662 + 44). Coverage 95.96%.
- Per-module floors: PASS. risk 96.09%, execution 97.33%, stages 96.80%, fees.py 95.49%, sizing.py 100%.
- Revert test: fails as expected.
- bandit -ll: PASS (no findings; `http.client` with a fixed host, no `urlopen`)
- pip-audit: PASS
- gitleaks `dir .`: no leaks found (the test token is a non-secret placeholder)
- pre-commit run --all-files: PASS

## Safety-critical?
**Yes** (kill switch, remote commands, network). What could go wrong, and what covers it:
- **A stranger controls the bot.** `test_messages_from_other_chats_are_ignored` covers 5 chat variants.
- **A command increases risk or turns the kill switch off.** `test_every_other_command_does_nothing` covers 7 attempts; the kill switch stays on.
- **`/kill` doesn't stop trading.** Covered by `test_kill_turns_the_kill_switch_on_and_persists` and `test_kill_from_telegram_stops_entries_in_a_running_paper_session`.
- **The kill switch closes positions it shouldn't, or logs a false reason.** Covered by `test_a_manual_kill_blocks_entries_without_flattening_open_positions`.
- **The token leaks in errors.** `test_https_errors_never_contain_the_token` covers 5 failure modes, and the settings repr hides it.
- **A hung or failing network stops trading.** Every request has a timeout, and `test_a_failing_transport_never_raises` covers failures; the kill switch is set even if the reply fails.
- **The wrong host.** `test_https_transport_uses_the_fixed_host_and_a_timeout`.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs (the test token is a fake placeholder)
- [x] New inputs validated (updates are untrusted; strict shape checks; text is never executed)
- [x] Network calls have timeouts and use allowlisted hosts (api.telegram.org only, TLS verified)
- [x] Logs mask sensitive values (no token or chat id in any log or error)
- [x] New dependencies justified and pip-audit clean (none; standard library only)
- [x] bandit and gitleaks clean

## Known limitations / TODOs
- **Replay doesn't connect Telegram.** `paper --replay` is a simulation, so it doesn't use Telegram. A live feed session (item 19) should build the pair with `telegram_from_settings` and pass `notifier.send` as `alert` and `commands.poll` as `on_poll`.
- **Polling only:** `getUpdates` with no long-poll. Webhooks would need an exposed server, which the security rules avoid.
- **One chat:** a single configured chat; no per-user auth inside a group chat. Use a private chat with the bot.

## Commits
- `feat(alerts): telegram alerts with /status and /kill from the configured chat only`, the commit that adds this file.

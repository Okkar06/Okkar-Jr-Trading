# 028 - Premarket job and the advisory LLM news check (ROADMAP 15)

Pre-approved by the human on 2026-12-11 (items 12-20). Red line 1 (the LLM only advises OK/SKIP) and red line 4 (unparseable LLM output means no trade) apply, so the tests live in `tests/safety/`.

## Summary
- **`trading_bot/config/llm.yaml` + strict `LLMConfig`:**
  - the model and HTTPS `base_url` per provider (openai `gpt-4o-mini`, xai `grok-2-latest`; the same models as before, now from config);
  - `timeout_seconds: 10`, `max_headlines: 10`, `max_headline_chars: 300`, `max_reason_chars: 500`.

  Each `base_url` must be `https` on a host in `ALLOWED_LLM_HOSTS` (`api.openai.com`, `api.x.ai`), with no credentials and no custom port.
- **`LLMClient.news_check`:**
  - **Before any call:** an invalid symbol is SKIP. An unknown provider is SKIP.
  - **Headlines** go through `clean_headlines`: text only, control and format characters removed (including right-to-left overrides), whitespace collapsed, capped in count and length. The LLM sees only `{symbol, headlines}`.
  - **The answer** must match the strict `NewsDecision` exactly. `confidence` must be a number, not text, and an over-long reason is invalid. Anything else, any error, or a missing key gives SKIP.
- **`premarket/job.py` `check_watchlist`:**
  - the clock is a required keyword argument (injected; no wall-clock read);
  - one answer per symbol per New York date, cached;
  - a headline-source error, an LLM error, or an answer that isn't a `NewsDecision` gives SKIP.

  Its output is the `news` the paper loop already consumes. There it can only block a signal: SKIP, or no answer for the symbol, means no entry; OK never creates a trade.

## Branch
`feat/premarket-news`, from `main` (after item 14).

## Files changed
- New: `trading_bot/config/llm.yaml`.
- `trading_bot/config/loaders.py` (`LLMConfig`, `LLMProviderConfig`, `load_llm`, `ALLOWED_LLM_HOSTS`).
- `trading_bot/ai/client.py` (config, cleaning, strict answer, symbol check) and `trading_bot/premarket/job.py` (required clock, typed, fail closed on odd answers).
- New: `tests/safety/test_news_check.py` (34). The existing `tests/unit/test_ai_client.py` and the premarket clock safety test pass unchanged.
- `ARCHITECTURE.md` (new "Premarket news check" section, Configuration) and `docs/ROADMAP.md` (15 → in review).

## How to test
```
pytest -q tests/safety/test_news_check.py tests/unit/test_ai_client.py
pytest -q --cov=trading_bot --cov-report=json:coverage.json --cov-fail-under=80
python scripts/check_coverage_floors.py coverage.json
ruff check . && ruff format --check . && mypy trading_bot && pre-commit run --all-files
bandit -r trading_bot -ll && pip-audit && gitleaks dir . --redact=100 --no-banner
```
Revert test: `git stash push -- trading_bot/ai/client.py` makes the safety tests fail to import (`clean_headlines` and the config are missing).

## Check results
- ruff check: PASS
- ruff format --check: PASS
- mypy trading_bot: PASS (58 files)
- pytest: PASS, 740 passed (706 + 34). Coverage 96.12%.
- Per-module floors: PASS. risk 96.09%, execution 97.33%, stages 96.80%, fees.py 95.49%, sizing.py 100%.
- Revert test: fails as expected.
- bandit -ll: PASS
- pip-audit: PASS
- gitleaks `dir .`: no leaks found
- pre-commit run --all-files: PASS

## Safety-critical?
It touches red lines 1 and 4. What could go wrong, and what covers it:
- **Prompt injection or oversized input reaches the LLM.** Covered by `test_headlines_are_capped_cleaned_and_text_only` and `test_the_llm_receives_only_the_symbol_and_capped_headlines`.
- **An LLM answer acts as more than advice.** `test_any_answer_outside_the_schema_is_skip` (8 cases, including extra fields such as a quantity). `test_the_paper_loop_uses_the_premarket_answer_only_to_block`: SKIP means 0 trades, and OK means exactly the 1 trade the strategy makes on its own.
- **Calls to an unexpected host.** `test_llm_hosts_must_be_https_and_allowlisted` (6 URLs).
- **A failure gives OK.** Covered by `test_premarket_failures_and_odd_answers_are_skip`, `test_a_failing_headline_source_is_skip` and `test_a_missing_key_is_skip`.
- **Hidden clock use.** `test_the_premarket_job_needs_an_injected_clock`.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs (tests use a placeholder key)
- [x] New inputs validated (headlines cleaned and capped, strict answer schema, strict config); no eval/exec/pickle
- [x] Network calls have timeouts and use allowlisted hosts (`base_url` allowlist, timeout from config, no retries)
- [x] Logs mask sensitive values (logs show the symbol and error type, never the key or headlines)
- [x] New dependencies justified and pip-audit clean (none)
- [x] bandit and gitleaks clean

## Known limitations / TODOs
- **No headline source yet.** `check_watchlist` takes any `headline_provider(symbol)`. Tiger's news API, if any, would be wired in item 19. Until then, a session without a configured check passes `news=None`, which means no news check (not a block).
- **The model names are unchanged.** They may be retired by the providers; edit `llm.yaml` to change them.
- **The prompt** is a fixed text file (`ai/prompts/news_check.txt`). It never contains account data.

## Commits
- `feat(premarket): config-driven llm news check with capped headlines and host allowlist`, the commit that adds this file.

# 000 - Phase 0 audit and setup

## Summary
This branch audits the Copilot first draft and sets up the working process.
It adds the audit, project memory, Claude Code permission guardrails, nine
project skills, Copilot instructions, CI, pre-commit, Dependabot, a security
policy, a hardened `.gitignore`, dev tooling in `pyproject.toml` and the
roadmap. **No application code or tests were changed.** The audit found
several safety bugs, two of them S1 (early-close calendar and fail-open risk
defaults). Fixes are proposed as roadmap items 0.1 to 0.8 and wait for your
approval.

## Branch
`chore/phase0-setup` (from `main` at `50c175c`)

## Files changed
- `CLAUDE_CODE_KICKOFF.md` → `docs/CLAUDE_CODE_KICKOFF.md`: moved so the paths inside it resolve. Content unchanged.
- `docs/AUDIT.md` (new): check results, what works or is stubbed, tigeropen status, PLAN and safety gaps, security, test gaps, prioritized fix list.
- `docs/ROADMAP.md` (new): Phase 0, audit fixes 0.1 to 0.8, features 1 to 20, each with a status and a definition of done.
- `docs/handoff/000-setup.md` (new): this file.
- `CLAUDE.md` (new): project memory with red lines, commands, layout and skills. The backtest command was corrected to the real CLI (`--spec --csv`, `tests/data/sample_bars.csv`).
- `.claude/settings.json` (new): deny and allow rules from the kickoff (no reading `.env` or keys, no commit or push, no curl or wget).
- `.claude/skills/{backend,trading-safety,broker-tigeropen,testing-rules,commit-rules,security,ui,frontend-design,copilot-handoff}/SKILL.md` (new): from the kickoff with every rule kept. Small additions: config path `trading_bot/config/`; trading-safety says unknown inputs count as failures; security adds validation of file-path inputs; broker-tigeropen names the current `execution/tiger.py`; testing-rules notes the current flat test layout and the venv.
- `.github/copilot-instructions.md` (new; there was no existing file to merge with).
- `.github/workflows/ci.yml` (new): Python 3.11, `contents: read`, ruff, format, mypy, pytest with `--cov-fail-under=75`, bandit, pip-audit, and a separate gitleaks job.
- `.github/dependabot.yml` (new): weekly pip and github-actions updates.
- `.pre-commit-config.yaml` (new): ruff, ruff-format, gitleaks, large files, EOF, whitespace, check-yaml, detect-private-key.
- `.gitignore`: adds `.env.*` (keeping `.env.example`), `*.pem`, `*private_key*`, `tiger_openapi_config.properties`, `secrets/`, `logs/`, `*.log`, `graphify-out/`, `.mypy_cache/`, `.hypothesis/`, `.coverage*`, `htmlcov/`, build artifacts, `.claude/settings.local.json`.
- `SECURITY.md` (new): where secrets live and how to rotate Tiger and LLM keys after a leak.
- `pyproject.toml`: the dev extra gains pytest-cov, hypothesis, time-machine, mypy, types-PyYAML, bandit, pip-audit and pre-commit; ruff is pinned to `==0.17.6`. Adds a `[tool.mypy]` config with strict flags for risk/, execution/, stages/ and fees, and `[tool.coverage.run] branch = true`.

New dev dependencies (all dev-only, never imported by the bot):
- pytest-cov: coverage floors.
- hypothesis: property tests for sizing and fees.
- time-machine: fake time in tests.
- mypy and types-PyYAML: type checks.
- bandit: static security scan.
- pip-audit: dependency CVE scan.
- pre-commit: local hooks.

## Why
Kickoff Part B (Phase 0) and Part C. ROADMAP item 0.

## How to test
```
uv venv --python 3.11 .venv
uv pip install --python .venv/Scripts/python.exe -e ".[dev,data,ai,broker,schedule]"
.venv/Scripts/ruff check .
.venv/Scripts/ruff format --check .
.venv/Scripts/mypy trading_bot
.venv/Scripts/python -m pytest -q --cov=trading_bot --cov-report=term-missing
.venv/Scripts/bandit -r trading_bot -ll
.venv/Scripts/pip-audit
gitleaks detect --no-banner
```

## Check results
Run on Python 3.11.18 in `.venv`. The checks fail because of the existing
first-draft code. This branch changes no Python code.
- ruff check: **FAIL**, 20 findings (7 auto-fixable). See AUDIT section 1.
- ruff format --check: **FAIL**, 22 files would be reformatted.
- mypy: **FAIL**, 45 errors in 9 files: 25 baseline plus 20 from the new strict flags in safety modules.
- pytest: **PASS**, 20 passed. Coverage 59% with branch coverage (65% statements only). Below the 75% floor, so the CI coverage step would also fail.
- bandit -ll: PASS, no findings.
- pip-audit: PASS, no known vulnerabilities.
- gitleaks: **NOT RUN**, gitleaks is not installed locally. CI runs it.
- The new YAML and JSON files (`ci.yml`, `dependabot.yml`, `.pre-commit-config.yaml`, `.claude/settings.json`) parse cleanly.

## Safety-critical?
No code changed, so this branch has no runtime safety impact. The **audit**
documents S1 issues in the existing code. The most urgent:
- **Early-close calendar bug.** On 2024-11-29 the code allows entries after
  the 13:00 close and flattens at 15:50, after the market has closed, so live
  positions would be held overnight.
- **Fail-open risk defaults.** The risk engine approves an order when the
  caller omits the data age or halt status.
- **One failed flatten stops the rest.** A failure on one symbol leaves the
  other symbols unflattened.
- **No ApprovedOrder gate.** Nothing stops code from opening a position
  without passing the risk engine.

None of these can place real orders today, because live and paper modes both
refuse to start. All four must be fixed before item 13 (paper loop).

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs or docs. The `.env` and key files were not read.
- [x] New inputs validated; YAML safe_load; no eval/exec/pickle. No new runtime inputs. The audit flags the path traversal in `import_strategy` (item 0.7).
- [x] Network calls have timeouts and use allowlisted hosts. No new network code.
- [x] Logs mask sensitive values. No logging changes.
- [x] New dependencies justified and pip-audit clean (dev-only, listed above).
- [ ] bandit and gitleaks clean: bandit is clean; gitleaks was not run locally.

## Design plan
Not applicable.

## Known limitations / TODOs
- **`graphify-out/` is still tracked.** It was committed in `50c175c`. `.gitignore` now covers it, but the tracked files stay until they are removed from the index. That is included in the suggested commits below. It also contains `.graphify_root`, which holds an absolute local path.
- CI uses action version tags (`@v4`, `@v5`, `@v2`), not commit SHAs. Pinning to SHAs is part of roadmap item 1.
- The pre-commit hook revisions (`v0.17.6`, `v8.21.2`, `v5.0.0`) were chosen without network access. Run `pre-commit autoupdate` and review the diff.
- CI enforces only the overall 75% coverage floor. The 90% per-module floors are roadmap item 1.
- `gitleaks/gitleaks-action@v2` is free for personal accounts but needs a license key for organization-owned repos.
- The Tiger items marked `TODO(verify tigeropen)` are listed in AUDIT section 3. There are no tigeropen calls in the code today.
- `.claude/skills/graphify/` does not exist in the repo. graphify is installed as a user-level skill (`~/.claude/skills/graphify`), and the kickoff says not to write one here.

## Suggested commits
Not ready to commit yet: the commit rules say never commit while a check
fails, and ruff, format and mypy fail on the existing code. See question 1.

1.
```
chore(repo): move kickoff doc into docs/

Move CLAUDE_CODE_KICKOFF.md to docs/ so the relative paths it references
resolve.

Handoff: docs/handoff/000-setup.md
```
2.
```
chore(repo): stop tracking graphify-out and harden gitignore

Ignore secrets, key files, Tiger config, logs, coverage and tool caches.
Remove graphify-out/ from the index (git rm -r --cached graphify-out); it
is generated locally and must never be committed.

Handoff: docs/handoff/000-setup.md
```
3.
```
docs: add phase 0 audit, roadmap, project memory and security policy

Add docs/AUDIT.md, docs/ROADMAP.md, CLAUDE.md, SECURITY.md and handoff 000.

Handoff: docs/handoff/000-setup.md
```
4.
```
chore(config): add claude code permissions, skills and copilot instructions

Add .claude/settings.json guardrails, nine project skills and
.github/copilot-instructions.md.

Handoff: docs/handoff/000-setup.md
```
5.
```
ci: add ci workflow, pre-commit hooks, dependabot and dev tooling

Add CI (ruff, mypy, pytest with coverage floor, bandit, pip-audit,
gitleaks) with read-only permissions, pre-commit hooks, Dependabot, dev
extras and mypy config with strict flags for safety-critical modules.

Handoff: docs/handoff/000-setup.md
```

## Questions for the human
1. **How should this Phase 0 branch be committed while checks fail?** It changes no code, but ruff, format, mypy and coverage fail on the existing draft, and CI will be red. Options:
   - (a) Approve a one-time exception so Copilot commits Phase 0 as-is, then item 0.1 turns CI green.
   - (b) I do item 0.1 (format, lint autofix and type fixes, no behavior change) on this branch first.
   - I recommend **(a)**, so the audit and setup review stays separate from code changes.
2. **Unconfigured fees (item 0.8).** When `fees.yaml` is all zeros, should paper and backtest runs refuse to start, or run only with an explicit `--allow-zero-fees` flag? Also, please fill in `fees.yaml` from Tiger's fee schedule for your region. I will not guess those values.
3. **Approve items 0.1 to 0.8** (AUDIT section 7) as the next work, in that order? 0.3 to 0.6 are SAFETY items, so I will show you a plan for each before coding.
4. **Tiger module name.** The kickoff names `execution/tiger_broker.py`, but the code has `execution/tiger.py`. Rename it during item 19, or keep the current name?
5. **gitleaks.** Install it locally (e.g. `winget install gitleaks`) so the handoff checks can run it?

## Copilot review
<!-- left empty for Copilot -->

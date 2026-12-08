# 007 - Safe strategy names and approvals tied to content (r2)

## Summary
Copilot's review of [007-strategy-intake-integrity.md](007-strategy-intake-integrity.md)
passed on the code. It blocked because `gitleaks dir .` reported 215
untriaged findings. I triaged them by **file path and rule only**, with every
value redacted, and **all 215 are inside `.venv`**: third-party package
source, not our code. `.venv` is gitignored and no file in it is tracked by
git. I added a `.gitleaks.toml` that keeps all default rules but skips
gitignored local folders. `gitleaks dir .` and `gitleaks git` now both report
no leaks, and a planted fake token in a normal file is still caught. The 0.7
code is unchanged from round 1.

## Branch
`fix/strategy-intake-integrity` (unchanged; from `main` at `b578935`)

## Review issues addressed
| Copilot finding | Triage | Fix |
|---|---|---|
| `gitleaks dir .`: 215 untriaged findings | All 215 are under `.venv/Lib/site-packages/`. 211 are `generic-api-key`: `license_expression` 200 (license identifier strings), `numpy` 6, `websocket` 2, `cryptography` 2, `google` 1. 4 are `private-key`: PEM header markers in key-parsing code in `rsa/pem.py`, `tigeropen/cli/client_factory.py` and `tigeropen/common/util/signature_utils.py` (2). `git check-ignore` confirms `.venv/` is ignored (`.gitignore:21`), and `git ls-files .venv` lists 0 files. | New `.gitleaks.toml`: `[extend] useDefault = true`, plus an allowlist for **gitignored local folders only** (`.venv/`, `graphify-out/`, `.mypy_cache/`, `.ruff_cache/`, `.pytest_cache/`, `.hypothesis/`, `__pycache__/`, `htmlcov/`, `build/`, `dist/`, `*.egg-info/`). |

No secret values were viewed during triage: the scan used `--redact=100`, and
only paths and rule IDs were read from the report.

## Files changed in r2 (in addition to the 007 list)
- `.gitleaks.toml` (new): see above. gitleaks picks it up automatically for `gitleaks dir`, `gitleaks git`, the pre-commit hook and the CI action.
- `docs/handoff/007-strategy-intake-integrity-r2.md`: this file.

## How to test
```
gitleaks dir . --redact=100 --no-banner          # expect: no leaks found
gitleaks git . --redact=100 --no-banner          # expect: no leaks found
pytest -q --cov=trading_bot --cov-report=term-missing --cov-fail-under=77
ruff check . && ruff format --check . && mypy trading_bot
bandit -r trading_bot -ll && pip-audit
```
Check the allowlist doesn't hide real secrets: in a scratch folder outside
the repo, copy `.gitleaks.toml`, create `settings_probe.py` containing a
random token in GitHub format (`GITHUB_TOKEN = "ghp_<36 random letters and
digits>"`), and put the same file under `.venv/lib/`. Run `gitleaks dir
<folder> --config <folder>/.gitleaks.toml --redact=100`. Expect exactly **1**
finding (`github-pat`, in `settings_probe.py`); the `.venv` copy is skipped.
Don't use AWS's documented example key: gitleaks ignores it by design.

## Check results
- gitleaks 8.30.1 `dir .` with the config: no leaks found (327.78 KB scanned, versus 163.93 MB with `.venv`).
- gitleaks `git .` (history) with the config: no leaks found.
- Probe: 1 finding (`github-pat`) in the normal file; the `.venv` copy is skipped.
- Code checks are unchanged from round 1, as Copilot confirmed: 188 passed, 78.57%, ruff, mypy, bandit and pip-audit all PASS.

## Safety-critical?
The 0.7 code is unchanged, so the round 1 safety section applies.
`.gitleaks.toml` is a **security configuration** change. The risk is
allowlisting a path that could hold a committed secret. It's limited to
folders listed in `.gitignore` that git never tracks, and the probe shows
normal files are still scanned.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs
- [x] New inputs validated; YAML safe_load; no eval/exec/pickle (unchanged from r1)
- [x] Network calls have timeouts and use allowlisted hosts (n/a)
- [x] Logs mask sensitive values (unchanged from r1)
- [x] New dependencies justified and pip-audit clean (none)
- [x] bandit and gitleaks clean (gitleaks `dir` and `git`, with the new config)

## Suggested commits
1. Unchanged from 007 round 1 (`security(intake): ...`). Change its body's handoff line to `Handoff: docs/handoff/007-strategy-intake-integrity-r2.md`, and stage `docs/handoff/007-strategy-intake-integrity-r2.md` with it.
2.
```
chore(security): add gitleaks config that skips gitignored local folders

Keep all default gitleaks rules and allowlist only gitignored local
folders (.venv, graphify-out, caches, build output). A directory scan
reported 215 findings, all third-party sample keys inside .venv, which
hid real results. Tracked files and git history are still fully scanned.

Handoff: docs/handoff/007-strategy-intake-integrity-r2.md
```
Stage: `.gitleaks.toml`.

## Questions for the human
None.

## Copilot review
- Branch verified: `fix/strategy-intake-integrity`.
- Review: no code or trading-safety issue found. The Gitleaks configuration extends the default rules; every allowlisted folder matched `.gitignore`, and no tracked files were found under any allowlisted path.
- Checks:
  - `gitleaks dir . --redact=100 --no-banner`: PASS, no leaks found.
  - `gitleaks git . --redact=100 --no-banner`: PASS, 40 commits scanned, no leaks found.
  - `gitleaks detect --redact=100 --no-banner`: PASS, 40 commits scanned, no leaks found.
  - External scratch probe: PASS, exactly one `github-pat` finding in `settings_probe.py`; the `.venv` copy was skipped. Scratch files were removed.
  - `ruff check .` and `ruff format --check .`: PASS; 86 files formatted.
  - `mypy trading_bot`: PASS, 44 source files.
  - `pytest -q --cov=trading_bot --cov-report=term-missing --cov-fail-under=77`: PASS, 188 passed, 78.57% coverage.
  - `bandit -r trading_bot -ll`: PASS, no issues.
  - `pip-audit`: no known vulnerabilities; the unpublished local package could not be audited.
  - GitHub PR checks: PASS, 2/2.
  - CodeQL: not run; the CLI is unavailable and no CodeQL workflow is configured.
- Issues: none affecting the requested review gates.
- Commits: `d1aeb7e6118464bd174b2b3e01bdeb101100a944` (strategy intake) and `52d47cbbd1116ee9e7e9da58399bd66abf2a69e4` (Gitleaks config).
- PR: https://github.com/Okkar06/Okkar-Jr-Trading/pull/15

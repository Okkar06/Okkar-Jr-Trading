---
name: security
description: Use for any change involving secrets, configuration, dependencies, network calls, logging, file I/O, the dashboard, Telegram, CI, or LLM prompts, and as a checklist before every handoff.
---

# Security rules

## Secrets
- Secrets only from environment variables or files outside the repo. Use
  pydantic SecretStr. Never print, log, or include secrets in exceptions.
- .env is gitignored; .env.example has placeholders only.
- Never read .env or key files yourself (Claude Code permissions deny it).

## Input handling
- Treat as untrusted: strategy YAML specs, CSV files, broker API responses,
  news headlines, LLM outputs. Validate with pydantic schemas.
- yaml.safe_load only. No eval, exec, or pickle of external data.
- Any value used to build a file path (e.g. a strategy name) must be
  validated against a strict pattern; never let input escape its directory.

## LLM safety
- News text can contain prompt injection. The LLM gets only the headlines
  and symbol needed for its task: no secrets, no account details, no tools.
- Its output is parsed only as the strict OK/SKIP schema; anything else = SKIP.

## Network
- Only allowlisted hosts: Tiger OpenAPI, the configured LLM provider,
  Telegram. Explicit timeouts on every request. TLS verification on.

## Dashboard and Telegram
- Dashboard binds to 127.0.0.1 by default. Exposing it requires
  authentication (document how). It is read-only except the kill switch.
- Telegram bot accepts commands only from the configured chat id. Allowed
  commands: /status and /kill (kill only reduces risk). No command may
  increase risk, enable live trading, change stages, or promote strategies.

## Dependencies and CI
- Pinned dependencies, pip-audit in CI, Dependabot for pip and
  GitHub Actions. Pin GitHub Actions to versions (prefer commit SHAs).
- CI workflow permissions: `contents: read` unless more is required.

## Handoff security checklist (tick each)
- [ ] No secrets or real account data in code, tests, fixtures, logs, docs
- [ ] New inputs validated; YAML safe_load; no eval/exec/pickle
- [ ] Network calls have timeouts and use allowlisted hosts
- [ ] Logs mask sensitive values
- [ ] New dependencies justified and pip-audit clean
- [ ] bandit and gitleaks clean (or findings explained)

---
name: commit-rules
description: Use when writing suggested commits in a handoff (Claude Code) and when committing (GitHub Copilot). Defines commit format, what may never be committed, and branch rules.
---

# Commit rules

## Who commits
- Claude Code NEVER commits or pushes. It writes suggested commits in the
  handoff. GitHub Copilot commits after reviewing and re-running all checks.

## Format: Conventional Commits
- `type(scope): summary`
- types: feat, fix, test, refactor, docs, chore, ci, security, perf
- scope: the module, e.g. risk, execution, fees, data, strategies, intake,
  backtest, stages, ai, alerts, dashboard, config
- summary: imperative, lowercase, <= 72 characters, no trailing period
- body: what and why, and `Handoff: docs/handoff/NNN-name.md`
- footer `SAFETY-CRITICAL: yes` when the change touches trading-safety areas

## Commit hygiene
- One logical change per commit. Tests go in the same commit as the code.
- Never commit if any check fails. Never use --no-verify.
- Never commit: .env files, private keys, *.pem,
  tiger_openapi_config.properties, logs or databases with real account data,
  graphify-out/, large data files, notebooks with outputs containing data.

## Branches and PRs
- Branch names: feat/<short-name>, fix/<short-name>, chore/<short-name>.
- Never commit directly to main. Merge via PR after CI passes and the human
  approves.

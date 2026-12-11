---
name: commit-rules
description: Use whenever committing or pushing. Defines who commits, commit format, what may never be committed, and branch rules.
---

# Commit rules

## Who commits (since ROADMAP 0.8)
- Claude Code commits and pushes its own feature branches, only after every
  check in testing-rules passes and the handoff file is written.
- Since 2026-12-11 (human decision) Claude Code may merge its finished
  feature branches into main: `git merge --no-ff` (a merge commit, never
  squash or rebase), only after every check in testing-rules passes on the
  merged result, then `git push origin main`. Merge stacked branches in order.
- CI runs on every push to main. If it fails, fix forward on a new branch at
  once and tell the human.
- Claude Code never commits directly to main, never force-pushes, never
  rebases published branches or rewrites history, never uses --no-verify.
- SAFETY items still need the human's approval of the plan before coding.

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
- Never commit directly to main. Work reaches main only as a merge commit of
  a feature branch whose checks all passed.

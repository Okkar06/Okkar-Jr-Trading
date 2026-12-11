# 024 - Workflow: Claude merges finished branches into main

The human decided this on 2026-12-11 ("change the rule that I will allow you to merge into main directly").

## Summary
- **CLAUDE.md red line 9, the commit-rules skill and `.github/copilot-instructions.md`** now allow Claude Code to merge its finished feature branches into `main`. Conditions:
  - merge commits only (`git merge --no-ff`); no squash, rebase, force-push or `--no-verify`;
  - every check passes on the merged result first. These are the same commands CI's `checks` and `secrets` jobs run: ruff, format, mypy, pytest with coverage and floors, bandit, pip-audit, gitleaks, pre-commit;
  - stacked branches are merged in order.
- **CI** runs on every push to `main`. Claude cannot read CI results from this machine (no `gh`, and the API request was blocked by the permission system). If CI on `main` goes red, the human says so, and Claude fixes forward on a new branch.
- **Unchanged:**
  - SAFETY plans still need the human's approval before coding;
  - never commit directly to `main`, never run live mode;
  - every other red line.

## Branch
`chore/merge-rule`, stacked on `feat/backtester`.

## Files changed
`CLAUDE.md`, `.claude/skills/commit-rules/SKILL.md`, `.github/copilot-instructions.md`, this file.

## Check results
Docs-only change. The full check suite runs on the merged `main` before it is pushed (see the merge commits).

## Safety-critical?
It's a process change, not a code change. The human's manual merge is gone, so the remaining gate before `main` is the local check suite, which matches CI. What still protects `main`: all safety tests and coverage floors, the SAFETY plan approvals, and CI on `main` afterwards.

## Commits
- `chore(workflow): let claude merge finished branches into main`, the commit that adds this file.

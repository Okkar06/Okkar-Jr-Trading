# 008 - Workflow change: Claude Code commits, Copilot removed

## Summary
On 2026-12-08 the human (the only developer) decided that from ROADMAP 0.8
on, Claude Code tests, commits and pushes each feature branch itself, and the
human merges once CI (`checks` + `secrets`) is green. Copilot is no longer
part of the loop. SAFETY items still need the human's approval of the plan
before coding. This branch updates the rules, permissions and docs to match.
No application code changes.

## Branch
`chore/claude-commits-workflow`, stacked on `fix/strategy-intake-integrity`
(0.7, PR #15). Merge #15 first.

## Files changed
- `.claude/settings.json`:
  - Removed the blanket `git commit` and `git push` denies.
  - Now **denied**: pushing to main, force pushes (`--force`, `-f`, `--force-with-lease`), `commit --no-verify` / `-n`, `git merge` and `git rebase`. `reset --hard`, `rm -rf`, `curl` and `wget` stay denied, and every secret-file read deny is unchanged.
  - Now **allowed**: `git add`, `git commit -m/-F`, `git fetch`, `git show`, pushes of `fix/`, `feat/` and `chore/` branches, and `gitleaks dir/git`.
- `CLAUDE.md`: red line 9 now reads "commit and push only feature branches after all checks pass; never main, never merge, never force-push, never --no-verify; the human merges once CI is green". The workflow line now ends with commit → push → tell the human. The skill list says `handoff`.
- `.claude/skills/commit-rules/SKILL.md`: the "Who commits" section rewritten to match. The format, hygiene and branch rules are unchanged.
- `.claude/skills/copilot-handoff/` → `.claude/skills/handoff/`: renamed and rewritten as a record. It has a "Commits" section instead of "Copilot review", and a round starts by reading open questions and CI failures.
- `.github/copilot-instructions.md`: Copilot is not part of the workflow, and must not commit, push or edit unless the human asks in that conversation.
- `docs/CLAUDE_CODE_KICKOFF.md`: a dated process-change note at the top. The original text is kept as the record.
- `docs/ROADMAP.md`: the definition of done now says "CI green on the pushed branch" instead of "Copilot's review is clean". 0.7 is marked in review (PR #15).
- `docs/handoff/008-claude-commits-workflow.md`: this file.

## Why
The human's explicit instruction on 2026-12-08, with these choices:
- Claude commits and pushes, and the human merges.
- SAFETY items keep plan approval.
- No reviewer; CI is the gate.

## How to test
```
git diff --stat origin/fix/strategy-intake-integrity...HEAD   # only the files above
ruff check . && ruff format --check . && mypy trading_bot
pytest -q --cov=trading_bot --cov-fail-under=77
gitleaks dir . --redact=100 --no-banner
```

## Check results
See "Commits" below; the checks were run on this branch before committing.

## Safety-critical?
No trading code changed. The process change keeps the safety gates that
matter: SAFETY plans need the human's approval, every check must pass before
a commit, main is protected (no direct push, no merge by Claude Code, no
force push, no hook bypass), and the human merges. The removed gate is the
second-reviewer step.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs
- [x] New inputs validated; YAML safe_load; no eval/exec/pickle (n/a)
- [x] Network calls have timeouts and use allowlisted hosts (n/a)
- [x] Logs mask sensitive values (n/a)
- [x] New dependencies justified and pip-audit clean (none)
- [x] bandit and gitleaks clean
- Note: all `Read(...)` denies for `.env`, keys and Tiger config are unchanged.

## Known limitations / TODOs
- `gitleaks` is installed via winget but isn't on Claude Code's shell PATH. Its full path is used: `%LOCALAPPDATA%\Microsoft\WinGet\Links\gitleaks.exe`.
- Branch protection on main (1 approving review) may block your own merge, because GitHub doesn't let you approve your own PR. If so, either allow admins to bypass, or set the required approvals to 0 and keep the required status checks (`checks` and `secrets`).

## Commits
Filled in by the commit that adds this file (see `git log`).

## Questions for the human
1. Branch protection: as the only developer, you can't approve your own PRs. Do you want to change the rule to "require status checks `checks` and `secrets`" with 0 required approvals?

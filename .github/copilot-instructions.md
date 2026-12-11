# Instructions for GitHub Copilot

Since ROADMAP 0.8 (2026-12-08), Copilot is **not part of this repo's
workflow**. Claude Code writes, tests, commits and pushes feature branches;
since 2026-12-11 it also merges them into main itself, after every check
(the same as CI `checks` and `secrets`) passes. The handoff files in docs/handoff/ are the record of each change.

If you are asked about this repo anyway:
- Do not commit, push, merge or edit files unless the human explicitly asks
  you to in that conversation.
- Follow the red lines in CLAUDE.md and the rules in .claude/skills/
  (trading-safety, security, testing-rules, commit-rules) for any suggestion.
- Never commit to main, never use --no-verify, never commit secrets or
  graphify-out/.

Project context: docs/PLAN.md (spec), docs/AUDIT.md (known issues in the
first draft), docs/ROADMAP.md (feature order and status), CLAUDE.md (red
lines and commands).

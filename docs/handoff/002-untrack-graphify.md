# 002 - Untrack graphify-out

## Summary
`graphify-out/` (the generated knowledge graph and its cache) was committed in
`50c175c`. It has been in `.gitignore` since Phase 0, but ignoring a path does
not untrack files that are already in git. This branch removes all 69 files
from the index. The files stay on disk, so the local graph keeps working.
Among them is `.graphify_root`, which holds an absolute local path.

## Branch
`chore/untrack-graphify` (from `main` at `773c1e1`)

## Files changed
- `graphify-out/**` (69 files): removed from the index with `git rm -r --cached graphify-out`, which is already staged. Not deleted from disk.
- `docs/ROADMAP.md`: items 0 and 0.1 → done (merged in PR #2); 0.2 → in review.
- `docs/handoff/002-untrack-graphify.md`: this file.

## Why
ROADMAP item 0.2. Commit rules: never commit `graphify-out/`.

## How to test
```
git ls-files graphify-out          # prints nothing after the commit
git check-ignore graphify-out/graph.json   # prints the path (ignored)
```

## Check results
- ruff check: PASS
- ruff format --check: PASS
- mypy trading_bot: PASS
- pytest: PASS, 20 passed. Coverage 59.01%, which meets the 58% ratchet.
- bandit -ll: PASS
- pip-audit: PASS
- gitleaks: NOT RUN (not installed locally)

## Safety-critical?
No. Only the git index and docs change.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs (this removes a local path from the repo)
- [x] New inputs validated; YAML safe_load; no eval/exec/pickle (n/a)
- [x] Network calls have timeouts and use allowlisted hosts (n/a)
- [x] Logs mask sensitive values (n/a)
- [x] New dependencies justified and pip-audit clean (none)
- [ ] bandit and gitleaks clean: bandit is clean; gitleaks was not run locally

## Design plan
Not applicable.

## Known limitations / TODOs
- The files remain in git history (`50c175c` onwards). They contain no secrets, only the absolute local path in `.graphify_root`, so a history rewrite isn't worth it.

## Suggested commits
1.
```
chore(repo): stop tracking graphify-out

graphify-out/ is generated locally and is listed in .gitignore; remove it
from the index so it is no longer committed. Files stay on disk. Mark
roadmap items 0 and 0.1 done.

Handoff: docs/handoff/002-untrack-graphify.md
```

## Questions for the human
None.

## Copilot review
<!-- left empty for Copilot -->

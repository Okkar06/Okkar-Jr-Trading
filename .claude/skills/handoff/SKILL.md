---
name: handoff
description: Use at the end of every feature or fix to write the handoff record in docs/handoff/ before committing, and at the start of a round to read the latest handoff and any follow-ups.
---

# Handoff record

Since ROADMAP 0.8 the handoff is the record of each change for the human
(the only developer). Claude Code writes it, commits it with the change and
pushes the branch; the human merges once CI (`checks` + `secrets`) is green.

Write `docs/handoff/NNN-<feature>.md` (NNN = next number; follow-up fixes use
NNN-<feature>-r2, -r3...). Template:

```
# NNN - <feature>
## Summary            (2-4 sentences, plain English)
## Branch             fix|feat|chore/<name>, and what it is stacked on
## Files changed      (list, with one line each on what changed)
## Why                (link to PLAN.md / ROADMAP.md item; plan approval for SAFETY items)
## How to test        (exact commands, including a revert test for SAFETY items)
## Check results      (summary of each check from testing-rules)
## Safety-critical?   yes/no - if yes, what could go wrong and which tests cover it
## Security checklist (from the security skill, ticked)
## Design plan        (UI features only)
## Known limitations / TODOs (incl. TODO(verify tigeropen) items)
## Commits            (hash + message of each commit on the branch)
## Questions for the human
```

When starting a new round, read the latest handoff's "Questions for the
human" and any CI failure on the pushed branch first, and address them
before anything else.

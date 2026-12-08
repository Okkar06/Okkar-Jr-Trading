---
name: copilot-handoff
description: Use at the end of every feature or fix to write the handoff file for GitHub Copilot, and at the start of a round to read Copilot's review notes.
---

# Copilot handoff

Write `docs/handoff/NNN-<feature>.md` (NNN = next number; fixes after review
use NNN-<feature>-r2, -r3...). Template:

```
# NNN - <feature>
## Summary            (2-4 sentences, plain English)
## Branch             feat/<name>
## Files changed      (list, with one line each on what changed)
## Why                (link to PLAN.md / ROADMAP.md item)
## How to test        (exact commands)
## Check results      (summary of each check from testing-rules)
## Safety-critical?   yes/no - if yes, what could go wrong and which tests cover it
## Security checklist (from the security skill, ticked)
## Design plan        (UI features only)
## Known limitations / TODOs (incl. TODO(verify tigeropen) items)
## Suggested commits  (ordered; full conventional commit messages)
## Questions for the human
## Copilot review     (left empty for Copilot)
```

When starting a new round, read the latest "Copilot review" section first and
address every issue listed before anything else.

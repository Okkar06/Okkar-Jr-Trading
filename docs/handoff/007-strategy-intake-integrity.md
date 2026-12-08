# 007 - Safe strategy names and approvals tied to content

## Summary
This closes two holes in strategy intake.

**Path traversal.** A spec's `name` became a file name with no checks, so a
crafted spec (for example `name: ../../escape`) could write a file outside
`strategies/specs/`. Names must now be a safe slug, and every spec path is
checked to stay inside the specs folder.

**Stale approvals.** An approved strategy kept its approval when its rules
changed without a version bump, whether it was re-imported or its file was
edited directly. The registry now stores a fingerprint of the validated rules.
Changing the rules under the same version resets the strategy to `CANDIDATE`.
An approved strategy whose file no longer matches its fingerprint is not
eligible for paper or live mode.

## Branch
`fix/strategy-intake-integrity` (from `main` at `b578935`, which includes
0.5 and 0.6)

## Files changed
- `trading_bot/strategies/spec_engine.py`:
  - `STRATEGY_NAME_PATTERN = ^[a-z0-9][a-z0-9-]{0,63}$`, enforced on `StrategySpec.name`.
  - New `spec_fingerprint(spec)`: a SHA-256 of the validated spec as canonical JSON, so comments and formatting don't change it.
- `trading_bot/intake/pipeline.py`:
  - `_spec_path(name)` rejects any name that isn't a safe slug, or that resolves outside `SPECS_DIR`.
  - `import_strategy`:
    - stores `content_sha256`;
    - with the same version but a different fingerprint, resets the status to `CANDIDATE` with the reason "Spec content changed without a version bump", and **keeps `holdout_uses`**;
    - skips the copy when the source already is the stored file (this used to crash with `SameFileError`).
  - `validate_strategy` checks the name first, before reading anything. A fingerprint mismatch resets the status to `CANDIDATE`, and the fingerprint is recorded.
  - `eligible_strategies` also requires `_approved_content_matches`: a fingerprint must be present, and the file must exist, parse and match it. Otherwise the strategy is not eligible, and a warning is logged.
- `tests/safety/test_strategy_intake_integrity.py` (new): 28 tests (see "Safety-critical?").
- `tests/test_cli_intake.py`: `test_paper_and_live_strategy_approval_threshold` now writes the three spec files and their fingerprints in its setup, because eligibility checks the file on disk. **Its two assertions are unchanged. Approved by the human.**
- `README.md`, `docs/PORTING_GUIDE.md`: document the name rule and that changing an approved strategy's rules needs a version bump.
- `docs/ROADMAP.md`: 0.5 and 0.6 → done (merged); 0.7 → in review.

## Why
ROADMAP item 0.7. AUDIT section 5 (path traversal, confirmed) and S1 item 9
(approved specs can change without a version bump). The plan was approved
with the recommended options: the slug pattern above; keep the holdout record
on a content change; a missing or mismatched fingerprint means not eligible,
plus the setup change to the one existing test.

## How to test
```
pytest -q tests/safety/test_strategy_intake_integrity.py tests/test_cli_intake.py
pytest -q --cov=trading_bot --cov-report=term-missing --cov-fail-under=77
ruff check . && ruff format --check . && mypy trading_bot
bandit -r trading_bot -ll && pip-audit
```
Revert test: `git stash push trading_bot/intake/pipeline.py`, then
`pytest -q tests/safety/test_strategy_intake_integrity.py`. Expect **12 failed
and 16 passed**. The 16 are the name-rule tests on the spec model (still
enforced by `spec_engine.py`, which isn't stashed) plus behavior that
shouldn't change. Restore with `git stash pop`. Stashing `spec_engine.py`
instead makes the test file fail to import, because `spec_fingerprint` is
new.

## Check results
- ruff check: PASS
- ruff format --check: PASS (84 files)
- mypy trading_bot: PASS (44 files)
- pytest: PASS, 188 passed (160 + 28 new). Coverage 78.57%. Ratchet unchanged at 77.
- Revert test: 12 failed, 16 passed (as expected).
- bandit -ll: PASS
- pip-audit: PASS
- gitleaks: NOT RUN (not installed locally)
- No CRLF in changed files.

## Safety-critical?
**Yes: SAFETY-CRITICAL CHANGE** (strategy lifecycle and promotion, plus a
security fix). What could go wrong, and what covers it:
- **A spec writes outside `specs/`.** Covered by `test_spec_name_must_be_a_safe_slug` (traversal, slashes, backslashes, uppercase, a leading hyphen, empty, 65 characters, spaces, dots), `test_import_with_traversal_name_writes_nothing` (no file written anywhere, registry unchanged) and `test_validate_rejects_unsafe_name_before_reading_files`.
- **Changed rules keep an old approval.** Covered by `test_changed_content_same_version_resets_approval_and_keeps_holdout`: a `LIVE_APPROVED` strategy re-imported with a different stop is reset to `CANDIDATE`, keeps its holdout record and is not eligible.
- **The spec file is edited behind the registry's back.** Covered by `test_direct_edit_of_approved_spec_file_makes_it_ineligible`, `test_deleted_spec_file_is_not_eligible`, `test_unparseable_spec_file_is_not_eligible`, `test_approval_without_fingerprint_is_not_eligible` and `test_unsafe_name_in_registry_is_not_eligible`.
- **Harmless edits remove approvals.** Covered by `test_formatting_only_change_keeps_approval`: a comment and reordered keys keep the approval and eligibility.
- **Existing lifecycle behavior breaks.** Covered by `test_version_bump_still_resets_to_candidate`, `test_reimporting_the_stored_spec_file_does_not_crash`, and the existing `test_strategy_version_change_resets_status` and `test_locked_holdout_cannot_be_used_twice` (both unchanged and passing).

The bot still never promotes. Approval remains a manual registry edit, and
this change can only *remove* eligibility. No risk limits, fees or stage
rules changed.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs
- [x] New inputs validated; YAML safe_load; no eval/exec/pickle (names validated; paths confined to `SPECS_DIR`)
- [x] Network calls have timeouts and use allowlisted hosts (n/a)
- [x] Logs mask sensitive values (warnings log only the strategy name and the error type)
- [x] New dependencies justified and pip-audit clean (none; `hashlib` is in the standard library)
- [ ] bandit and gitleaks clean: bandit is clean; gitleaks was not run locally

## Design plan
Not applicable.

## Known limitations / TODOs
- Approved strategies registered before this change have no fingerprint, so they are **not eligible** until re-imported and re-approved. The repo's `registry.yaml` is empty, so nothing is affected today.
- Registry status values and the registry schema aren't validated yet (item 12).
- The CLI shows a raw traceback for an invalid name. Friendlier CLI errors belong with the UI rules (item 18 / CLI work).

## Suggested commits
1.
```
security(intake): confine strategy names and tie approvals to content

Strategy names must be a lowercase slug and every spec path must stay in
the specs directory (path traversal). Store a SHA-256 fingerprint of the
validated rules in the registry: a content change without a version bump
resets the status to CANDIDATE (holdout record kept), and an approved
strategy whose spec file no longer matches is not eligible. Fix a crash
when re-importing the stored spec file. Add red-line tests and document
the rules.

Handoff: docs/handoff/007-strategy-intake-integrity.md
SAFETY-CRITICAL: yes
```
Stage: `trading_bot/strategies/spec_engine.py`, `trading_bot/intake/pipeline.py`,
`tests/safety/test_strategy_intake_integrity.py`, `tests/test_cli_intake.py`,
`README.md`, `docs/PORTING_GUIDE.md`, `docs/ROADMAP.md`,
`docs/handoff/007-strategy-intake-integrity.md`.

## Questions for the human
1. Next is **0.8**: what happens when `fees.yaml` is all zeros. You already have the real Tiger schedule in the root `fees.yaml`, so one option is to make the bot refuse to run with all-zero fees and point it at your file. I'll bring a plan with options.

## Copilot review
- Branch verified: `fix/strategy-intake-integrity`.
- Review: no trading-safety issue found in the changed implementation or tests.
- Checks:
  - Focused tests: PASS, 32 passed.
  - Revert test: PASS, 12 failed and 16 passed as expected; `pipeline.py` was restored and safety tests passed afterward.
  - Full suite: PASS, 188 passed; 78.57% coverage (77% threshold).
  - Ruff check/format, mypy, Bandit, and pip-audit: PASS. pip-audit could not audit the unpublished local package.
  - `gitleaks detect --no-banner`: PASS, 38 commits scanned, no leaks.
  - `gitleaks dir . --no-banner`: FAIL, 215 findings. Findings were not triaged; secret values were not inspected.
  - Redacted Gitleaks scans of all eight changed files: PASS, no findings.
  - CodeQL: not run; review is blocked before commit.
- Issue: The workspace-wide Gitleaks findings remain unresolved. Do not commit, push, or open a PR until they are safely triaged. No commit or PR was made.

# 013 - Only risk-approved orders reach the broker (ROADMAP 7a)

## Summary
Before this change, `PaperBroker.submit_market_order` was public and took raw
arguments, so any code could open a position without the risk engine, and
exits weren't required to reduce positions. Now a broker executes **only an
`ApprovedOrder`**: signed with HMAC-SHA256 by the risk engine, unaltered, and
not executed before.
- `RiskEngine.approve_entry` runs every existing entry check and issues the order.
- `RiskEngine.approve_exit` issues **reduce-only** closes. It's allowed while the kill switch is on (closing reduces risk), but it can never grow or flip a position.

Every path now goes through approval: entries, stops and targets, the
end-of-day flatten, the drawdown emergency flatten and `flatten_all`.
Part 7b (risk state from the broker, total exposure cap, persisted kill
switch) follows on its own branch.

## Branch
`feat/approved-orders`, stacked on `feat/fee-aware-sizing` → `feat/stage-fee-rules`
→ `feat/tiger-fee-model`. Merge in that order.

## Why a signature, not just a private constructor
The trading-safety skill asks for an ApprovedOrder that "only the risk engine
can construct (e.g. private constructor or signed token)". In Python, a
private-constructor token is copied by `dataclasses.replace(order,
quantity=1000)`, so an approved order could be enlarged after approval. An
HMAC over all fields, with a random per-process key, makes any change
detectable. The broker also remembers executed decision IDs, so an order
can't be replayed.

## Files changed
- `trading_bot/risk/approval.py` (new):
  - `ApprovedOrder`: frozen; its `repr` never shows the signature.
  - `_sign()` (risk engine only) and `verify()` (brokers).
  - Shape checks: an entry is buy/short, an exit is sell/cover, quantity is positive and finite, and a decision ID is present.
  - `QUANTITY_EPSILON` moved here.
- `trading_bot/risk/engine.py`: `approve_entry(stop_loss, take_profit, **checks)` → `(order | None, reason)`, and `approve_exit(symbol, position_quantity, quantity, reason)` → order, or `ValueError` if it isn't reduce-only. `assess_entry` and all limits are unchanged.
- `trading_bot/execution/paper.py`:
  - **`submit_market_order` removed**. The public method is `execute(order, fill_price)`: it verifies the order, refuses replays, then calls the private `_fill`, which holds the unchanged fill, fee and P&L logic.
  - `flatten_all(next_bar_opens, *, risk, alert)` approves each close.
- `trading_bot/execution/engine.py`: `enter()` uses `approve_entry` + `execute`, and logs the `decision_id`. Stop/target exits, `flatten` and `_emergency_flatten` go through `_approved_close` → `approve_exit` → `execute`.
- `trading_bot/execution/base.py`: `BrokerInterface.execute(order, fill_price)`.
- `trading_bot/execution/tiger.py`: `execute()` verifies the order first, then still refuses (placement is disabled).
- `tests/order_helpers.py` (new): test-only `approved(...)` and `place(broker, ...)`, which sign setup orders with the same arguments as the old `submit_market_order`. It's the only place outside the risk engine that calls `_sign`; the source scan covers `trading_bot/`.
- `tests/safety/test_approved_orders.py` (new): 31 tests (see "Safety-critical?").
- Existing tests, with the **human-approved** setup migration:
  - 45 `broker.submit_market_order(` calls became `place(broker, ` with the same arguments.
  - `FlakyBroker` overrides `_fill` instead of `submit_market_order`.
  - Two monkeypatch tests patch `execute`.
  - Three `flatten_all(...)` calls pass `risk=RiskEngine()`.
  - Two lines that test the broker's own input validation (the "hold" side and quantity 0) call `_fill` directly, because a signed order can't carry those values.
  - The Tiger test sends a signed order.

  **No assertion or `pytest.raises` line changed.** Verified with `git diff -U0 tests | grep '^-'`: the only removed lines are call lines.
- `ARCHITECTURE.md`: the order path. `docs/ROADMAP.md`: 7 → in progress (7a in review).

## Why
ROADMAP item 7, AUDIT S1 item 1. The plan was approved with the recommended
options: split into 7a/7b, migrate the test setup through a helper (no
assertion changes), total exposure cap 100%, daily loss including unrealized,
and kill-switch reset by an explicit CLI command only. The last three are 7b.

## How to test
```
pytest -q tests/safety/test_approved_orders.py
pytest -q --cov=trading_bot --cov-report=term-missing --cov-fail-under=80
ruff check . && ruff format --check . && mypy trading_bot
bandit -r trading_bot -ll && pip-audit && gitleaks dir . --redact=100 --no-banner
git diff -U0 origin/feat/fee-aware-sizing -- tests | grep '^-' | grep -E 'assert|raises'   # expect nothing
```
Revert test: `git stash push trading_bot/risk/engine.py trading_bot/execution/paper.py trading_bot/execution/engine.py trading_bot/execution/tiger.py`,
then `pytest -q tests/safety/test_approved_orders.py`. Expect **28 failed and 3
passed**. The 3 are a source scan and two shape checks that the old code
also satisfies. Restore with `git stash pop`.

## Check results
- ruff check: PASS
- ruff format --check: PASS (101 files)
- mypy trading_bot: PASS (48 files; strict flags on risk and execution)
- pytest: PASS, 313 passed (282 + 31 new). Coverage 84.39%; `risk/engine.py` 98%, `execution/paper.py` 99%, `risk/approval.py` 86%.
- Revert test: 28 failed, 3 passed (as expected).
- bandit -ll: PASS
- pip-audit: PASS
- gitleaks `dir .`: no leaks found

## Safety-critical?
**Yes: SAFETY-CRITICAL CHANGE** (the core order path). What could go wrong,
and what covers it:
- **Code reaches the broker without the risk engine.** Covered by:
  - `test_broker_refuses_raw_orders` (tuple, dict, string, None);
  - `test_paper_broker_has_no_raw_order_method`;
  - `test_nothing_bypasses_execute_to_fill_orders`, a source scan: no module except `paper.py` touches `_fill`;
  - `test_tiger_adapter_also_refuses_raw_orders`.
- **Some other module issues approvals.** Covered by `test_no_module_outside_the_risk_engine_can_sign_orders` and `test_no_module_constructs_approved_orders_directly`, source scans over `trading_bot/`.
- **An approved order is changed or forged.** Covered by `test_broker_refuses_unsigned_and_forged_orders` and `test_broker_refuses_an_approved_order_altered_afterwards` (quantity ×1000, symbol, side, target, decision ID).
- **An order is replayed.** Covered by `test_broker_refuses_to_execute_the_same_order_twice`.
- **Approval skips a check.** Covered by `test_approve_entry_refuses_when_any_check_fails` (CRASH, unknown data age, fees, market closed) and `test_kill_switch_blocks_entries`. `approve_entry` calls the unchanged `assess_entry`.
- **An exit grows or flips a position.** Covered by `test_exit_can_never_grow_or_flip_a_position` and `test_an_exit_order_cannot_open_a_position`.
- **Positions can't be closed during a kill switch.** Covered by `test_exits_are_allowed_while_the_kill_switch_is_on`, plus the existing flatten tests.
- **End to end.** Covered by `test_executor_entry_and_exit_both_go_through_approved_orders` (distinct decision IDs), and all existing executor, flatten, close-side and fee tests pass unchanged.

The signing key is random per process and never stored, logged or printed.
No risk limits, fee values or stage rules changed.

## Security checklist
- [x] No secrets or real account data in code, tests, fixtures, logs, docs (the HMAC key is generated in memory; `repr` hides the signature)
- [x] New inputs validated; YAML safe_load; no eval/exec/pickle (orders are verified before execution)
- [x] Network calls have timeouts and use allowlisted hosts (n/a)
- [x] Logs mask sensitive values (the decision log records `decision_id` only)
- [x] New dependencies justified and pip-audit clean (none; `hmac`, `hashlib`, `secrets` and `uuid` are in the standard library)
- [x] bandit and gitleaks clean

## Known limitations / TODOs
- Python can't fully stop a determined in-process caller from importing `_sign`. The protection is the signature, the source-scan tests and code review: an accident or a careless change is caught, while deliberate misuse would show up in review.
- The executed-ID memory lasts the broker's lifetime. Persistent order IDs and reconciliation with the real broker are item 8.
- 7b next: risk state from the broker (not the caller), a total exposure cap of 100%, daily loss including unrealized P&L, and a persisted kill switch, peak equity and trade count, with reset only via `trading-bot reset-kill-switch --confirm`.

## Commits
- `feat(risk): brokers execute only signed risk-approved orders`, the commit that adds this file (see `git log feat/approved-orders`).

## Questions for the human
1. Four branches are now waiting, in order: `feat/tiger-fee-model` → `feat/stage-fee-rules` → `feat/fee-aware-sizing` → `feat/approved-orders`. Merging them keeps the stack short.

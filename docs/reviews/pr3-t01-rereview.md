# PR #3 re-review (ChatGPT assignment 5, head d2e040b)

Verdict: **REQUEST CHANGES** — do not merge d2e040b yet.

ChatGPT accepted all three Freebuff design choices (5-minute rollover slack with documentation; reject new chats at the 500-session cap; remove save() outright) and marked items 1-6, 8, 10 addressed. Items 7, 9, 11 remain partial due to one critical bypass, independently reproduced by the lead:

**commit() still permits budget refunds.** `_check_no_refund()` only rejects an `hour_sends` decrease when `hour_started` is unchanged. Committing `State(phase="idle", hour_started=1000.0, hour_sends=100)` then `State(phase="idle", hour_started=1001.0, hour_sends=0)` is accepted — a one-second timestamp change refunds a spent hourly budget without any legitimate rollover. Lead reproduction: "BYPASS CONFIRMED: refund accepted" (2026-12-11).

## Remaining work order (4 items)

1. Close the hourly-counter bypass: validate `hour_started` changes against the prior persisted window and the approved rollover policy (state-owned rollover with explicit time validation). A one-second change must not reset `hour_sends`.
2. Enforce session monotonicity: a commit must not un-park a session (`parked=True` -> `False`) or undo protected session state without a state-owned operation.
3. Persisted-commit tests through `StateStore.commit()`: normal rollover, 60m / 65m / just-beyond-65m boundaries, forward jumps, backward-then-forward, attempted arbitrary counter resets.
4. Document single-writer behavior: StateStore does not support concurrent writers; T10 (launchd) must enforce a single daemon instance. Also document the 500-session cap consequence for operators.

ChatGPT expects to approve once the bypass is closed and its regression test passes, without reopening the broader T01 review. Monterey hardware evidence remains T00a's job.

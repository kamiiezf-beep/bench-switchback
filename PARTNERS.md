# Partner protocol

This project is built by a three-agent team under one lead, coordinated
by the repository owner. The repository is the shared memory: if it is not in
the repo, it did not happen. Coordination happens in the open: work orders
are GitHub issues, reviews are PR comments, decisions land in DECISIONS.md.

## Roles

### Muse — team lead

- Leads the team: sets the path, issues work orders to Freebuff, directs
  ChatGPT's reviews, and makes the final call after review.
- Helps Freebuff directly: precise work orders, unblocking, and feedback
  on every PR.

- Owns Monterey compatibility facts. Every compatibility claim needs a source
  or a hardware test; UNKNOWN stays UNKNOWN until tested.
- Owns the repository: scaffold, task packets, integration, releases.
- Verifies harness output: runs tests, checks diffs against the task packet,
  rejects work that does not meet acceptance criteria.
- Keeps DECISIONS.md current.

### ChatGPT — reviewer/advisor (under the lead)

- Independently reviews SPEC.md and ARCHITECTURE.md before implementation.
  Output: critique, missing edge cases, Monterey risks, test-matrix gaps.
- Reviews each Freebuff PR for correctness and simplicity. Nobody merges
  their own unreviewed work.
- Owns documentation clarity: README, install steps, troubleshooting.
- Flags any place where the plan assumes something Monterey cannot do.
- Disagrees with evidence and sources; the lead decides after review.

### Freebuff — live coder

- Implements one work order at a time. Work orders are GitHub issues
  labeled `freebuff`, written by the lead from TASKS.md packets.
- Follows AGENTS.md (operating spec + project constraints). Runs the
  tests named in the packet. Stops and reports when a packet's
  assumptions turn out false on Monterey.
- Opens a PR per work order; never pushes to `main` directly.

### Owner

- Approves repository creation, merges, and any change to scope.
- Runs the hardware tests on the Monterey Mac and reports results in
  docs/test-plan.md.

## Working rules

1. One task packet = one branch = one PR. Small enough to review in one pass.
2. Every PR states: task packet ID, what changed, tests run with output,
   Monterey assumptions touched.
3. Partner review is required before merge. Review comments are resolved in
   the PR, not in chat.
4. Decisions go in DECISIONS.md with date and reason. Superseded decisions
   are marked, not deleted.
5. No credentials in the repo, ever. WARP registrations, proxy credentials,
   and API keys live outside git.
6. Plain language in docs. Explain a technical term the first time it
   appears.

## Handoff format (partner to partner)

```
TASK: <packet id or topic>
STATE: <what is true now, with evidence>
ASK: <the exact decision or review needed>
BLOCKED BY: <what, and who can unblock it>
```

## Current assignments

- Muse (lead): converge the team on one starting path, issue Freebuff
  work orders, verify every PR, keep DECISIONS.md current.
- ChatGPT: architecture review and client-compatibility verification are
  committed under `docs/reviews/`. Next: agree or counter the lead's
  proposed starting path, then review Freebuff PRs as they land.
- Freebuff: first work order is T01 (config/state/CLI/doctor), issued as
  a GitHub issue. One work order at a time.
- Owner: T00 hardware tests (issue #1) on the 2016 MacBook Pro.

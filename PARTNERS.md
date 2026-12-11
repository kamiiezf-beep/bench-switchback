# Partner protocol

This project is built by two AI partners and one build harness, coordinated
by the repository owner. The repository is the shared memory: if it is not in
the repo, it did not happen.

## Roles

### Partner 1 — Muse (lead)

- Owns Monterey compatibility facts. Every compatibility claim needs a source
  or a hardware test; UNKNOWN stays UNKNOWN until tested.
- Owns the repository: scaffold, task packets, integration, releases.
- Verifies harness output: runs tests, checks diffs against the task packet,
  rejects work that does not meet acceptance criteria.
- Keeps DECISIONS.md current.

### Partner 2 — ChatGPT (reviewer)

- Independently reviews SPEC.md and ARCHITECTURE.md before implementation.
  Output: critique, missing edge cases, Monterey risks, test-matrix gaps.
- Reviews each harness PR for correctness and simplicity. One partner writes,
  the other reviews; nobody merges their own unreviewed work.
- Owns documentation clarity: README, install steps, troubleshooting.
- Flags any place where the plan assumes something Monterey cannot do.

### Build harness — Freebuff / DeepSeek Harness

- Implements one task packet at a time from TASKS.md.
- Follows AGENTS.md. Runs the tests named in the packet. Stops and reports
  when a packet's assumptions turn out false on Monterey.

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

- Muse: scaffold + task packets (this commit), GitHub connection, harness
  handoff pack.
- ChatGPT: first assignment — architecture review of SPEC.md and
  ARCHITECTURE.md, Monterey risk list, test-matrix gaps. Deliver as a PR
  adding `docs/reviews/chatgpt-architecture-review.md` or as review comments
  on the scaffold PR.
- Harness: starts after the scaffold PR is approved. First packet: T01.

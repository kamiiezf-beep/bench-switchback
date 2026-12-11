# Harness handoff pack

How the build phase runs once partner review approves the scaffold. The
harness implements; Muse verifies; ChatGPT reviews; the owner merges.

## Choose the harness

### Option A — Freebuff Cloud (recommended first)

Freebuff Cloud runs agents on a connected GitHub repository, so nothing
needs to install on the Monterey Mac. Connect
`kamiiezf-beep/bench-switchback`, then give it one task packet at a time
from TASKS.md. Freebuff's included models cover DeepSeek-class coding
models; no API key is required for the free catalog. Note: Freebuff is
ad-funded and its terms describe using messages, traces, and files to run
the service — this repository is public, so keep anything private out of
it (already a repo rule).

### Option B — Freebuff CLI on the Mac

```
npm install -g freebuff
cd ~/bench-switchback
freebuff
```

Needs Node. On Monterey, test Node 20 LTS first; newer Node lines raise
the macOS floor (Node 24 is reported at macOS 13.5+). If `freebuff` fails
to launch on Monterey, fall back to Option A — do not spend the build
budget fighting the toolchain.

### Option C — DeepSeek Harness (dsh)

DeepSeek Harness reads `AGENTS.md` from the workspace root, which this
repository already provides. Start it in the repo directory and point it
at one task packet. Verify the current install command against the
harness's own docs at handoff time; it is a developer preview and its
interfaces change. Reasonix (`npm i -g reasonix`) is a DeepSeek-native
alternative with the same Node caveat as Option B.

## First prompt (any harness)

```
Read AGENTS.md, SPEC.md, ARCHITECTURE.md, and TASKS.md. Implement task
packet T01 only. Write the tests named in the packet first, then the
code. Run: python3 -m unittest discover -s tests. Open a pull request
from a branch named t01-config-state-cli. In the PR description state:
the packet ID, what changed, the test output, and any Monterey
assumptions you touched. If a packet assumption turns out false, stop
and report it in the PR instead of working around it silently.
```

## Review loop

1. Harness opens a PR for one packet. No direct pushes to `main`.
2. Muse verifies: tests pass from a clean checkout, diff stays inside
   the packet, Monterey constraints in AGENTS.md hold.
3. ChatGPT reviews the PR for correctness and simplicity.
4. Owner merges. Muse updates TASKS.md status and DECISIONS.md if the
   packet changed a decision.

## Stop conditions

- A packet's Monterey assumption fails on hardware (see
  docs/test-plan.md). Mark the packet blocked; partners re-plan.
- The harness needs a credential, a root action, or a scope change.
  Stop and ask the owner.
- Tests pass but `doctor` would lie. Fix honesty before merging.

## Packet order

T01 → T02 → T03, then T05/T06 (Tor and pool do not depend on hardware
tests), T04 after the WARP hardware test passes, T07 → T08 → T10.
T09 stays gated until the `drafts.sqlite` lockout keys are confirmed.
T11 and T12 are later.

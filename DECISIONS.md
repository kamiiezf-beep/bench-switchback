# Decisions

Newest first. Superseded decisions are marked, not deleted.

## 2026-12-11 — Rollover is a state-owned operation; one writer per ledger

Review finding on PR #3: `commit` accepted a one-second change of
`hour_started` with `hour_sends` reset to zero, which refunded a spent
hourly budget. Closed by moving the rollover policy into
`State.window_at` and checking every claimed window on write: the
window may not move backwards, a move inside the hour is refused, a
move within `CLOCK_JUMP_SLACK_S` (300 s) past the hour resets, and a
larger jump restarts the window with the spent count kept. A parked
session cannot be un-parked by `commit`; recovery will land with the
session-recovery packet. An uninitialized window (`hour_started = 0`)
starts at the supplied time and keeps any recorded sends, so
initializing it cannot refund a budget; the first send now sets
`hour_started` itself. `commit` also enforces the session cap on
hand-built states. `StateStore` is documented as single-writer,
with T10 enforcing one daemon instance. The 500-session cap never
evicts: at the cap a new chat is refused, so operators must retire a
record before another chat can be tracked.

## 2026-12-11 — Browser lane review adopted

ChatGPT's browser-lane review (docs/reviews/browser-lane-review.md)
is adopted: routing policy stays separate from state-machine
ownership; strict-mode vocabulary is proxy_required /
explicit_direct_allowed / blocked with no implicit DIRECT in
generated PAC; SOCKS5 remote DNS is explicit and verified; the
WebRTC/UDP limit of a TCP proxy is documented, not hidden. Browser
pins: Firefox ESR 140.x primary; Chrome pinned to 150 on Monterey
(151+ requires macOS 13, verified by the lead); Chromium derivatives
UNKNOWN until checked. T15 stays after the core; T00a gains browser
launch checks. T01 gains documented forward-compatibility only:
versioned config schema and strict-mode semantics.

## 2026-12-11 — Consensus starting path; pi-bansos is not route authority

Lead and reviewer converged (docs/reviews/consensus-starting-path.md):
Freebuff builds T01 now (with the state-machine ownership contract
and honest UNKNOWN doctor checks), owner+Muse run T00a, then T03 →
T02 → T00b. ChatGPT countered the lead's lean pi-bansos option and
the lead accepts: pi-bansos's KiloCode fallback changes the upstream
provider and its rotation lifecycle would compete with our single
state machine, so bench-switchback owns routes itself and T04 stays.
T00 splits into T00a (launch compatibility) and T00b (proxy
enforcement after T02) to remove a circular dependency.

## 2026-12-11 — Browser lane adopted from the owner's project notes

The owner's Google Doc ("Projects") defines bench-switchback also as a
browser tool for cloud AIs and web builders (Grok, Gab AI, Venice AI,
Uncensored.chat), with per-target routing over WARP profiles plus Tor.
Adopted as SPEC section 8 and packet T15: the client-agnostic proxy
core serves browsers via CONNECT/SOCKS5 listeners and per-target
rules; a browser extension/userscript is a later convenience layer.
The owner's notes also added binding rules now in AGENTS.md: verify
IP/country/ASN, tests never write the production drafts file, tests
run with no network and no real Tor/WARP, timestamped single-line
logs, and evidence-backed definition of done. The notes say "MacBook
Pro 2014"; the confirmed target from the owner's About This Mac
screenshot is the 2016 model, which stays the target of record.

## 2026-12-11 — Team structure: Muse leads, Freebuff is the live coder

Owner's direction: the team works as a group under one lead. Muse
leads (path, work orders, verification), ChatGPT reviews/advises under
the lead, Freebuff implements as the live coder from lead-issued work
orders (GitHub issues labeled `freebuff`), owner approves merges and
runs hardware tests. AGENTS.md keeps the owner's Jax operating
specification and appends the binding bench-switchback project
constraints, since Freebuff reads AGENTS.md for project rules.

## 2026-12-11 — Client candidates ranked for T00

From assignment 2 (docs/reviews/client-compatibility-review.md): Pi 1.0
+ Node 22.19.x + pi-bansos leads (explicit CONNECT config required;
direct fallback must be rejected); Aider + Python 3.12 is the control;
amstel8/opencode-legacy-cpu (OpenCode 2.4.5, documented macOS 12 runs)
is the OpenCode-shaped candidate with a runtime-provenance caveat;
official OpenCode 1.x is excluded (Bun macOS 13 floor);
leohenon/opencode-v1-legacy-cpu does not exist (404) and is removed.
Node 24+ is rejected on Monterey. No candidate is proxy-compliant
until the no-bypass test passes on hardware.

## 2026-12-11 — Partner review adopted; T00 gates the build

ChatGPT's architecture review (docs/reviews/) is adopted in full. T00
(target-machine compatibility spike) gates T02 and T04: no client is
assumed to run on Monterey until proven on the 2016 MacBook Pro,
including the proxy-bypass test. CLI-first is confirmed (no FastAPI
dashboard in v1). The PyPI "opencode-unlimited" recommendation is
retracted as unverified; `opencode-v1-legacy-cpu` exists but its
Monterey suitability is unknown until tested. Rotation success is three
separate proofs: route changed, exit verified, service accepted.

## 2026-12-11 — Proxy-only, userspace routes, no TUN

Monterey cannot run the official WARP client, and a macOS TUN needs Apple
entitlements. v1 is proxy-only: `wgcf` + `wireproxy` for WARP, Tor NEWNYM,
and a verified proxy pool. Fail-closed happens at the CONNECT proxy.

## 2026-12-11 — Python 3.12, standard library first

python.org universal2 installers support Monterey on both architectures.
MacPorts is the package manager of record; Homebrew is Tier 3 on Monterey.

## 2026-12-11 — Resume follows bench-away

The resume guards, budgets, stall parking, and kill switch come from
bench-away (kamiiezf-beep/bench-away), which already solves unattended
continuation for OpenCode. This project adds the Monterey rotation half.

## 2026-12-11 — Lockout clearing ships disabled

The exact `drafts.sqlite` lockout keys on macOS are unconfirmed. The module
stays off until a real Monterey install confirms them (task T09 gate).

## 2026-12-11 — Build by task packets

Muse and ChatGPT partner on spec, review, and verification. A coding harness
(Freebuff or DeepSeek Harness) implements one packet at a time from
TASKS.md, with partner review before merge.

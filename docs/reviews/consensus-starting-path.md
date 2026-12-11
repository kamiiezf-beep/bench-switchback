# Consensus starting path — agreed 2026-12-11

Team: Muse (lead), ChatGPT (reviewer), Freebuff (live coder), owner
(approves merges, runs hardware tests). The lead proposed a path;
ChatGPT agreed on three points and countered one. The lead accepts
the counter. This is the single agreed path.

## The path

1. **Freebuff: T01 now.** Config with typed validation and
   unknown-key rejection; versioned state with atomic writes;
   corrupt or incomplete state parks fail-closed on restart; working
   `status` and a complete minimal `doctor` (checks that cannot run
   yet report UNKNOWN, never pass). T01 establishes the state-machine
   ownership contract: the state module defines the persisted schema
   and legal transition vocabulary, and no other module may write
   state directly. Tests first: config, state, corruption, restart,
   CLI, and interrupted-atomic-write safety. No network routes, no
   proxy, no resume, no lockout work in this PR.
2. **Owner + Muse: T00a.** On the 2016 MacBook Pro: machine identity,
   Node 22.19.x pinned, Pi launches, Aider control, amstel8 legacy
   build check. Raw output recorded in issue #1.
3. **Freebuff: T03, then T02.** Egress verification contract (IP,
   country, ASN from outside), then the CONNECT proxy with resource
   caps.
4. **Owner + Muse: T00b.** With the proxy existing: real client
   traffic must reach 127.0.0.1:41987, and must fail when the proxy
   stops. No direct fallback under any failure.
5. **Then routes and guard:** T05 (Tor), T06 (pool), T04 (WARP,
   gated on the hardware WARP test), T07 (guard), T08 (resume),
   T10 (launchd), T15 (browser lane), T13/T14 close-out. T09 stays
   gated on confirmed `drafts.sqlite` keys.

T00 is split into T00a (runtime/launch compatibility; gates
route-specific work) and T00b (proxy enforcement acceptance; gates
client integration) to remove the circular dependency where the
bypass test needs the proxy that T00 was gating.

## The counter we adopted: pi-bansos is not route authority

pi-bansos (verified at version 0.9.5) already implements wgcf +
wireproxy WARP rotation, which is useful prior art. But it is not
trusted infrastructure for bench-switchback:

- Its fallback replays through the KiloCode gateway, changing the
  upstream provider. That is provider switching, not route recovery,
  and it breaks the "service accepted" proof.
- It owns its own rotation lifecycle. Two rotation authorities would
  fight; bench-switchback keeps exactly one state-machine owner.
- Supporting a proxy is not enforcing one. Its relay failure can fall
  back to direct upstream.

Boundary: Pi is the client candidate; pi-bansos may be studied and
its network components reused only after independent verification.
bench-switchback owns state, proxy, verification, routes, and
session lifecycle. T04 (our own WARP route) stays in the plan.

## Dependency rules (now in AGENTS.md)

- T01 implements no network routes.
- T02 does not own session recovery.
- T03 does not mutate state independently.
- Only the state machine commits transitions.
- T00 results are recorded with raw output.
- Every compatibility claim carries a version and evidence.
- Never silently bypass the configured proxy.

## Browser lane

The owner's project notes add browser-based cloud AIs (Grok, Gab AI,
Venice AI, Uncensored.chat) and web builders as targets. Adopted as
SPEC section 8 / packet T15: per-target routing rules over the same
proxy core, SOCKS5 listener beside CONNECT, PAC generation for
Chromium-family browsers. This strengthens the client-agnostic core:
browsers need no client-compatibility spike, only routing rules.

## Review flow

Freebuff opens the PR → Muse verifies (tests from a clean checkout,
diff against the packet) → ChatGPT reviews → owner merges.

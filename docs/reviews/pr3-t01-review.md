# PR #3 review — T01 (assignment 4, 2026-12-11)

Reviewer: ChatGPT. Reviewed commit: 3ff792c. Verdict: **request
changes**. Lead response: all 11 required changes adopted, including
the one point where the reviewer disagreed with the lead
(`parked -> idle` removal — the reviewer is right: the edge
contradicts the state module's own recovery contract and traps
future callers).

## Required changes (consolidated work order for Freebuff)

1. `status` read-only: non-mutating load; CLI test proving a corrupt
   ledger stays at its original path after `status`.
2. Config schema version: top-level version validated, unsupported
   versions rejected, T15 migration boundary documented.
3. Strict-mode vocabulary as constants/docs: `proxy_required`,
   `explicit_direct_allowed`, `blocked`; unknown target and missing
   route blocked by default; direct requires explicit authorization.
   Keep separate from `ProxyConfig.strict` runtime behavior.
4. Egress UNKNOWN wording in plain language (T03/T04 gates named).
5. Pool URL hardening: reject username/password credentials (work
   order: no credentials in config); malformed URLs return
   validation issues, never uncaught exceptions. Selecting `pool`
   with no nodes is rejected or marked incomplete.
6. Remove `parked -> idle`; recovery only via `checking_route`.
   Keep `failed -> parked`. Add explicit safety assertions (the
   transition table must not be its own only oracle).
7. Enforce ownership at the commit API: no supported path persists
   an arbitrary State or bypasses the transition graph. Phase,
   send, stall, rotation, and session-park mutations commit through
   state-owned operations. Test that an illegal transition cannot be
   persisted through the public API.
8. Harden ledger validation: required fields enforced, exact int
   version type, negative counters and non-finite timestamps
   rejected, source phase validated in `transition()`, corrupt-file
   naming collision-free, truncated temp file ignored on load,
   directory-fsync failure outcome documented/tested.
9. Budget integrity: forward clock jumps must not refund the hourly
   allowance (conservative policy + tests, incl. backward-then-
   forward); session eviction must not refund a session budget
   (reject new tracking at cap or keep a durable budget record).
10. Doctor honesty: binary checks distinguish found vs runnable;
    Tor control labeled as TCP listener unless protocol-verified;
    proxy-port and client-log checks claim only what they prove;
    IPv6 loopback handled by the port probe or explicitly rejected;
    summary states exit 0 does not mean fully verified; probe side
    effects documented.
11. Tests for all of the above (status side effect, schema versions,
    pool credentials/parsing, transition bypass, ledger validation,
    clock jumps, session cap, doctor claim narrowing, IPv6 probe).

## Accepted as-is

- Budget numbers (40/session, 100/hour) remain provisional
  assumptions until the owner approves them.
- Doctor creating the state directory while probing writability,
  with the side effect documented.
- Monterey fit: no blocking incompatibility found in code; real
  Monterey execution remains T00a's job.

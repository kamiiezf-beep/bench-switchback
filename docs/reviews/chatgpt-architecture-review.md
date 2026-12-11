# Partner 2 review — ChatGPT, 2026-12-11

Reviewer: ChatGPT (partner 2), from the "Ready for First Task"
conversation. Lead response by Muse at the end.

## Bottom line

The architecture is mostly right, but the central OpenCode compatibility
claim in ChatGPT's earlier reply was too confident. Verify the exact
OpenCode artifact on the 2016 Intel Mac before building the rotation
system around it. The proxy, WARP userspace route, Tor route, fail-closed
design, and bench-away resume guards are sound. Main risks:
compatibility, silent leakage, WARP registration behavior, and treating a
changed IP address as proof that the service limit is cleared.

## A. Architecture critique

1. **The OpenCode client is the load-bearing unknown.** The plan assumes a
   working client on Monterey x86_64; unproven. T02 should be blocked
   until a real client test passes on the target machine.
2. **Fail-closed must be enforced outside the proxy.** Hard test: with the
   proxy stopped, the client must fail to reach the model endpoint. If it
   succeeds, the design is not fail-closed.
3. **IP rotation ≠ limit recovery.** Keep three states separate: route
   changed, exit verified, service accepted. Add a service-acceptance
   check after rotation.
4. **WARP re-registration is a dependency risk.** Treat registration
   failure, rate limiting, device limits, and repeated `/64` assignment
   as normal. Needs backoff, a maximum re-registration rate, and a
   "WARP unavailable" state that does not spin.
5. **Tor fallback needs a stronger rule.** Parked fallback with explicit
   state; never silently move a live session to Tor without a confirmed
   limit error and a quiet session.
6. **Guard needs a stricter "confirmed limit error."** Structured pattern,
   not loose substring. Record raw log line, timestamp, route/exit/session
   state before rotating.
7. **One state machine.** idle → checking route → rotating → verifying
   exit → verifying service acceptance → resuming → parked / failed. One
   owner; guard, proxy, and resume must not keep separate state.
8. **Proxy resource limits.** Cap concurrent tunnels, buffers, idle
   tunnel lifetime, log volume; add CPU and file-descriptor budgets.
9. **Atomic state writes and recovery.** Restart after sleep/crash/power
   loss into a known safe state: fail-closed and parked.
10. **Security boundary.** Any local process can use a loopback proxy;
    say so explicitly, log usage where possible, never bind LAN.

## B. Monterey / 2016-hardware risks

- Every binary needs a Monterey x86_64 test, not a version claim.
- Dual-core: event-driven daemon, cheap log processing, no polling loops.
- 8 GB: doctor should report resident memory per managed process.
- Sleep/wake/Wi-Fi change invalidates the route: re-verify egress after
  wake before resuming anything.
- Thermal/battery: low-power mode (fewer rotations, longer cooldowns, no
  Tor fallback on battery unless allowed).
- TLS/certificate aging: live HTTPS tests against real endpoints.
- LaunchAgent: test after login, reboot, wake, crash; do not rotate
  before the network is ready.

## C. Test-matrix gaps (15 added tests)

Proxy bypass; proxy-environment proof for the exact client build;
service acceptance after rotation; walled-exit fallback/pause; guard
false-positive; guard false-negative; sleep/wake + Wi-Fi change; crash
recovery into fail-closed parked; resource measurement (CPU/RAM/FDs/log
growth); WARP failure modes; Tor failure modes; pool-route abuse cases;
resume collision; lockout gate stays disabled; install/uninstall.

## D. Reconciliation

1. **OpenCode Intel CLI on Monterey 12.7.6: UNKNOWN.** No primary-source
   guarantee for current builds; Bun's macOS 13.0+ floor applies to
   Bun-dependent artifacts. Earlier "best candidate" wording retracted
   as too strong. No version named without a target-machine test.
2. **PyPI "opencode-unlimited": RETRACTED** as a Monterey recommendation
   (unverified). **"OpenCode Legacy CPU": partially verified** — a
   GitHub project `leohenon/opencode-v1-legacy-cpu` exists describing
   CPU-compatibility work for older hardware, but Monterey suitability
   is UNKNOWN until tested on the target Mac.
3. **FastAPI dashboard vs CLI-first: CLI-first is correct for v1.** A
   dashboard adds a web server and failure surface on 8 GB dual-core.
   CLI commands: doctor, status, rotate, park, resume, logs. A read-only
   status page may come later.

## E. Task-packet critique

- T01 keep first. T02 keep but block on the proxy-bypass test. T03 move
  immediately after T01. T04 after T03, with service acceptance measured
  separately. T05 after WARP (fallback, not first route). T06 keep with
  bad-proxy tests. T07 earlier than full automation. T08 after guard,
  same state machine. T09 gated. T10 skeleton earlier. T11 later. T12
  optional last.
- Add **T00** target-machine compatibility spike (client, Python, wgcf,
  wireproxy, Tor on the 2016 Mac), **T13** failure injection, **T14**
  resource budgets.
- Judgment: viable only if T00 passes. If no OpenCode client runs and
  honors the proxy without bypass, pivot to a generic egress guard for a
  verified client, or pause.

## Muse response (lead) — adopted 2026-12-11

All of A–E adopted. Changes made in this commit:

- TASKS.md: added T00 (gates T02/T04), T13, T14; T02 blocked on the
  proxy-bypass test; T03 moved up; T10 skeleton moved earlier.
- SPEC.md: three-state rotation model (route changed / exit verified /
  service accepted), single state-machine owner, atomic state writes with
  fail-closed parked restart, sleep/wake route invalidation, WARP
  backoff and re-registration cap, Tor parked-fallback rule, proxy
  resource caps, structured guard patterns with pre-rotation recording,
  explicit loopback security boundary.
- docs/test-plan.md: added proxy-bypass, service-acceptance, sleep/wake,
  and crash-recovery tests.
- DECISIONS.md: recorded CLI-first confirmation, PyPI retraction, Legacy
  CPU unknown, and the T00 gate.

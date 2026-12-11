# Task packets

One packet = one branch = one PR. Packets are ordered; later packets assume
earlier ones merged. Each packet lists scope, acceptance criteria, and the
tests that must exist. The harness stops and reports if an assumption fails
on Monterey.

## T00 — Target-machine compatibility spike (split into T00a and T00b)

- **T00a (gates route-specific work):** run docs/test-plan.md Tests 1–5
  on the 2016 MacBook Pro. Prove the runtime and client launch:
  Node 22.19.x pinned, Pi launches, Aider control, amstel8 legacy
  build, Python, `wgcf`, `wireproxy`, and Tor on Monterey 12.7.6
  x86_64. Record raw output in issue #1.
- **T00b (gates client integration acceptance; runs after T02):** the
  proxy-enforcement tests — real client traffic reaches
  127.0.0.1:41987, and the client fails when the proxy stops. No
  direct fallback under any failure.
- Accept: results recorded in docs/test-plan.md with versions; a client
  is named as verified, or the project pivots to a generic egress guard
  for a verified client.
- Tests: the hardware tests themselves; record raw output.

## T01 — Config, state, CLI, doctor

- Scope: `config.py` (typed validation, defaults from SPEC.md,
  unknown keys rejected, versioned schema that can grow a routing
  section by migration), `state.py` (versioned schema, single
  state-machine owner with a legal transition table, atomic writes,
  corrupt/incomplete state parks fail-closed on restart), `cli.py`
  with working `status` and a complete minimal `doctor` (checks that
  cannot run yet report UNKNOWN with the gate named, never pass).
  Strict-mode semantics defined in config: unknown target blocked,
  missing route blocked, direct routing only when explicitly
  authorized (`proxy_required` / `explicit_direct_allowed` /
  `blocked`). No network routes, proxy, resume, or lockout work.
- Accept: config rejects unknown keys and wrong types; state survives
  a restart and parks fail-closed on corruption; only `state.py`
  writes state; `doctor` prints one line per check with
  PASS/FAIL/UNKNOWN and exits 1 only on FAIL.
- Tests: config validation, every legal transition plus illegal
  cases, corruption, interrupted atomic write, startup recovery,
  CLI and doctor behavior. unittest only, no network.

## T02 — CONNECT proxy (blocked on T00 proxy-bypass test)

- Scope: `proxy.py`. HTTP CONNECT listener, keepalive both sockets, drain on
  upstream FIN, per-edge failure counting, strict mode, resource caps
  (concurrent tunnels, buffers, idle lifetime, log volume).
- Accept: a client can fetch HTTPS through the proxy to a local test server;
  a finished response is not turned into a reset; strict mode fails closed.
- Tests: fake upstream over loopback; reset-avoidance case; strict-mode case.

## T03 — Egress verification

- Scope: `egress.py` verification helper (work order 2 moved it out of
  `routes/base.py`). Fetch several independent egress-check endpoints through
  a route and parse exit address, country, ASN, family, /64 and `warp=on`.
- Accept: unverified exits are reported as unverified, never as success.
  Disagreement is reported, not averaged.
- Tests: canned responses, malformed response, timeout, quorum, /64.

## T04 — WARP userspace route

- Scope: `routes/warp.py`. Drive `wgcf` (register, generate) and
  `wireproxy` (start, stop, restart). Rotation re-registers and verifies the
  `/64` changed.
- Accept: on Monterey hardware, doctor's WARP primitive test passes twice in
  a row with different `/64`s. Blocked until the hardware test in
  docs/test-plan.md passes.
- Tests: fake `wgcf`/`wireproxy` binaries on PATH; rotation state machine.

## T05 — Tor route

- Scope: `routes/tor.py`. Attach to 9050/9150, control port 9051/9151,
  `SIGNAL NEWNYM`, wait for a different exit, 75 s cooldown.
- Accept: rotation changes the exit or reports failure honestly after the
  wait budget.
- Tests: fake control-port server; cooldown enforcement.

## T06 — Pool route

- Scope: `routes/pool.py`. Parse node list (lines or commas), rotate to the
  next node, verify exit before counting.
- Accept: a dead node is retired after its failure budget; a verified node
  becomes active.
- Tests: node parsing, retirement, verify-before-count.

## T07 — Guard

- Scope: `guard.py`. Tail the client log, match confirmed limit patterns,
  quiet-window rule for WARP, two-walled-exits rule, launch scan for chats
  stuck on the limit error.
- Accept: a synthetic limit line triggers one rotation; a transient 5xx
  triggers none; two walled verified exits trigger the fallback/pause.
- Tests: log fixtures for each case, quiet-window timing.

## T08 — Resume

- Scope: `resume.py`. bench-away guards: settle window, cooldown, budgets,
  stall parking, permission-wait guard, kill switch file.
- Accept: the guard table in bench-away's README holds here, case by case.
- Tests: port the bench-away test cases to this module's interface.

## T09 — Lockout clearing (gated)

- Gate: exact `drafts.sqlite` lockout keys confirmed from a real Monterey
  OpenCode Desktop install. Do not start before the gate clears.
- Scope: `lockout.py`. Backup first, refuse while the file is held open,
  delete only the confirmed keys.
- Tests: fixture database; history rows untouched.

## T10 — launchd and install

- Scope: LaunchAgent template, install/uninstall scripts, state directory
  setup, `doctor` final pass.
- Accept: fresh install on Monterey reaches a passing `doctor` for the
  routes the machine supports; uninstall leaves no agent behind.
- Tests: plist lint, install dry-run.

## T11 — Relay route (later)

- Scope: `relay://` pool entries, TLS CONNECT to a user-owned VPS relay,
  sticky egress block with rotation on burn.
- Accept: relay rotation verifies like every other route.

## T13 — Failure injection

- Scope: scripted failure tests: proxy stopped (client must fail),
  WARP registration failure and repeated `/64`, Tor NEWNYM with no exit
  change, sleep/wake with Wi-Fi change, daemon killed mid-rotation
  (restart must land fail-closed and parked), pool node that lies about
  its exit.
- Accept: every injected failure ends in a named, parked, or recovered
  state — never a spin, never a silent direct connection.

## T14 — Resource budgets

- Scope: measure CPU, RAM, open file descriptors, log growth, battery,
  and thermal behavior on the target machine during a long session.
  `doctor` reports resident memory per managed process.
- Accept: budgets in SPEC.md hold with the client, browser, Tor, and
  wireproxy all running.

## T15 — Browser lane: per-target routing

- Scope: `routing.py` per-target rules (host/pattern → route) in config,
  a SOCKS5 listener beside the CONNECT proxy, a PAC file generator for
  Chromium-family browsers, and setup docs for Firefox (native SOCKS5
  profile) and Chromium (PAC/extension). Rotation verifies IP,
  country, and ASN. No resume step for browser targets.
- Accept: a browser pointed at the local listener reaches a test target
  through the configured route; changing the rule changes the verified
  exit; unknown targets are blocked in strict mode; SOCKS5 remote DNS
  explicitly enabled and verified; WebRTC/STUN leakage documented and
  tested; generated PAC contains no unintended DIRECT; dedicated
  profile + launcher tested; rotation does not migrate existing
  connections.
- Tests: rule matching (exact, suffix, wildcard, IDN, ports, trailing
  dots, overlapping rules, ambiguous-match failure), strict-mode
  rejection cases, SOCKS5 handshake against a local test server, PAC
  output snapshot asserting no DIRECT fallback. No network in tests.

## T12 — GUI shell (later, optional)

- Scope: pywebview Cocoa shell over the CLI status API. No pythonnet.
- Accept: runs on Monterey's system WebKit; degrades gracefully.

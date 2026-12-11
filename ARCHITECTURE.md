# Architecture

## Request path

```
coding agent (OpenCode / pi / Aider)
        |
        v  HTTPS_PROXY=http://127.0.0.1:41987
local CONNECT proxy (keepalive, edge failover, stream accounting)
        |
        +-- warp-userspace   wireproxy SOCKS5    fresh /64 via wgcf
        +-- tor              127.0.0.1:9050      fresh IPv4 exit via NEWNYM
        +-- pool             node 1, 2, 3...     verified upstream
        +-- relay (later)    TLS CONNECT         block owned by you
```

The client sees an HTTP proxy because Bun ignores `socks5://` proxy
variables. Everything upstream of the CONNECT proxy may speak SOCKS5.

## Module map

| Module | Responsibility |
| --- | --- |
| `proxy.py` | CONNECT proxy, keepalive, edge failover, strict mode |
| `routes/base.py` | route interface, egress verification |
| `routes/warp.py` | wgcf register/generate, wireproxy lifecycle |
| `routes/tor.py` | daemon attach/start, NEWNYM, exit wait |
| `routes/pool.py` | node list, next-node rotation, exit verify |
| `guard.py` | log watching, limit detection, rotation decisions |
| `lockout.py` | drafts.sqlite lockout clearing (disabled until keys confirmed) |
| `resume.py` | bench-away-style guarded resume |
| `doctor.py` | environment checks, one line per check |
| `config.py` | config load/validate, typed keys only |
| `state.py` | persisted ledger: sends, rotations, stuck sessions |
| `egress.py` | outside proof of the exit: sources, quorum, /64, typed failures |
| `cli.py` | `doctor`, `start`, `stop`, `status`, `rotate`, `test-egress` |

## State ledger

`state.py` owns the versioned ledger and is the only writer. A write goes
through `StateStore.commit(state)`, which re-reads the file and refuses any
change the transition table, the counter rules or the rollover policy does not
allow. Reading is open to every module.

- Budgets only grow. The hourly window may move forward only along the policy
  in `State.window_at`: a rollover within the five-minute slack after the hour
  (`CLOCK_JUMP_SLACK_S = 300.0`) resets the count, a larger forward jump
  restarts the window and keeps the spent count, and a backward move is
  refused. A one-second move is not a rollover.
- A parked session cannot be un-parked by a write. Recovery re-checks the
  route first; that operation lands with the session-recovery packet.
- The session table holds at most 500 chats (`MAX_SESSIONS`) and never evicts,
  because eviction would refund a session budget. At the cap, tracking a new
  chat fails with `StateError`. An operator who reaches 500 tracked chats must
  reset or finish one before another chat can be tracked.
- One writer per ledger. `StateStore` does not lock the file, so two daemons on
  the same state path lose writes and can interleave budgets. T10 enforces a
  single daemon instance (lock or pid check); until T10, starting a second
  writer is unsupported.

## Egress verification

`egress.py` proves the current exit from outside: address, family, country and
ASN. It verifies only. It never rotates and never writes state; a caller hands
the result to the state machine, which commits it through `StateStore.commit`.

- Sources are HTTPS and independent by host, from the `egress` config section.
  A quota asks each source through the route's SOCKS5/HTTP endpoint, or direct
  when no route is set.
- Quorum is a majority of the configured sources and is a floor, not a vote:
  every usable answer must agree on the exit address, country, ASN and warp
  flag. Disagreement is a typed failure that carries every answer. Nothing is
  averaged and no majority hides a lying source. `verify_exit` repeats the
  config gate itself (two independent hosts, majority quorum, positive
  timeout), so a hand-built config cannot buy a verified exit.
- A change is compared on a key derived from the verified address, not from
  the metadata beside it. `compare_exit` returns a machine-readable status:
  `changed`, `unchanged`, or `unverified`. Inconsistent family or prefix
  metadata, an unparsable address, and a missing or unparsable recorded exit
  all give `unverified`; they are never reported as `unchanged`. Callers must
  treat `unverified` as fail-closed: no rotation decision may rest on it. The
  boolean `changed` is a convenience that is true only for `changed`.
- Answers are JSON objects or `key=value` lines (Cloudflare trace). Country is
  read only from ISO-style keys; a full country name is never guessed.
- IPv6 is recorded with its /64 prefix, and a change is compared on the /64;
  IPv4 is compared on the address. An exit is changed only against the
  recorded previous exit or an explicitly expected value.
- One request has one deadline. Each socket operation gets only the time left
  in it, so a peer that trickles one byte per timeout cannot extend a fetch.
- Failures are values with a kind: `unreachable`, `timeout`, `malformed`,
  `disagreement`, `quorum_not_met`, `incomplete`, `invalid_config`. No
  exception escapes `verify_exit`, and no failure is reported as a verified
  exit.

## Rotation pipeline

1. Guard sees a confirmed limit pattern in the client log.
2. If the route is WARP, wait for the session to go quiet.
3. Route rotates. Egress is verified from outside; unverified rotations do
   not count.
4. If the verified new exit is also walled, count it. Two walled verified
   exits in a row: WARP falls back to Tor; other routes pause for the
   allowance window.
5. Clear lockout rows (when enabled), reload the client if needed, resume
   waiting chats under the bench-away guards.
6. Record everything in the state ledger. A restart must not reset budgets.

## What is deliberately not ported from Switchback

- Windows scheduled tasks, registry touches, PyInstaller `.exe`, SmartScreen
  handling. macOS equivalents: launchd, `~/Library/Application Support`.
- Linux systemd units and sudoers allowlists. macOS equivalent: LaunchAgent.
- Full-tunnel TUN and the `pf` kill switch. Proxy-only in v1; fail-closed
  happens at the CONNECT proxy in strict mode.
- The official WARP client and `warp-cli`. Unavailable on Monterey, and its
  proxy mode is MASQUE-only in current builds, which conflicts with
  Switchback's WireGuard guidance anyway.

## Failure rules

- A rotation that cannot verify its exit is a failed rotation, not a success.
- A dead provider must not spin: three no-answer idles park the session.
- Auto-repair only does safe things: restart a stopped proxy, restart
  wireproxy, retire a dead pool node. It never changes the selected route,
  clears chats, or deletes registrations on its own.
- Every guard has a test. Guards are ordered cheapest first.

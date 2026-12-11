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
| `cli.py` | `doctor`, `start`, `stop`, `status`, `rotate`, `test-egress` |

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

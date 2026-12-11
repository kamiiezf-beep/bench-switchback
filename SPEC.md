# Specification

## Goal

On macOS Monterey (12.x), Intel or Apple Silicon, keep a coding-agent session
moving across free-tier limit walls by rotating the egress address requests
leave from, then resuming the waiting chat. One command installs it, one
command checks it, one file stops it.

## Target hardware

MacBook Pro 13-inch (2016), dual-core Intel i5, 8 GB RAM, Monterey 12.7.6,
x86_64. Budgets: daemon idle RAM under 150 MB, no component may assume a
VM, and every external binary needs an x86_64 build. Apple Silicon support
is welcome but never at the cost of the Intel path.

## Non-goals

- No full-tunnel TUN mode and no NetworkExtension. Proxy mode only.
- No kernel or root requirement for the default routes. Userspace only.
- No GUI in v1. CLI plus a status command. A pywebview shell is a later task.
- No claim that rotation always works. If every reachable exit shares a spent
  allowance, the wall is real and the tool must say so.

## Components

### 1. Local CONNECT proxy

- Listens on `127.0.0.1:41987` (configurable).
- Accepts HTTP CONNECT, forwards to the active route's upstream.
- Keeps TCP alive on both sockets, drains the client on upstream FIN so a
  finished response is not turned into a reset.
- Tracks per-edge failures and fails over to the next edge in the route.
- Strict mode: fail the request instead of falling back to a direct
  connection. Off by default.

### 2. Routes

Each route implements: `start()`, `rotate() -> new_exit`, `current_exit()`,
`health()`. A rotation counts only after the new exit address is verified
from outside (egress check), never on the route's own say-so.

- **warp-userspace**: `wgcf` registers a free WARP account and generates a
  WireGuard profile; `wireproxy` serves it as a local SOCKS5/HTTP proxy.
  Rotation = re-register, regenerate, restart wireproxy, verify the `/64`
  changed. Needs UDP 2408 egress.
- **tor**: attach to Tor Browser on 9150 or run the Expert Bundle daemon on
  9050. Rotation = `SIGNAL NEWNYM` on the control port (9051/9151), wait for
  a different exit. Expect shared, often pre-spent exits.
- **pool**: user-supplied SOCKS5/HTTP nodes, one per line. Rotation = next
  node, exit verified before it counts.
- **relay**: later task. A `relay://` string in the pool config, CONNECT
  tunnel to a VPS the user owns.

### 3. Guard

- Watches the client log (`~/.local/share/opencode/log/opencode.log` for
  OpenCode; pluggable log patterns for other clients).
- Decides when a limit error is real: a structured error pattern, not a
  loose substring match, and never a transient 5xx. Before rotating it
  records the raw log line, timestamp, and route/exit/session state.
- One state machine owns every transition: idle, checking route,
  rotating, verifying exit, verifying service acceptance, resuming,
  parked, failed. Guard, proxy, and resume read state; only the state
  machine writes it.
- Rotation has three separate proofs: route changed, exit verified from
  outside, and service accepted a request. A verified exit that the
  service still walls is a walled exit, not a success.
- Sleep, wake, and network changes invalidate the route. After wake the
  daemon re-verifies egress before resuming anything.
- WARP re-registration is rate-capped with backoff. Registration
  failure, repeated `/64`, and Cloudflare-side refusal land in a named
  "WARP unavailable" state, never a retry spin.
- Tor is a parked fallback: it engages only on a confirmed limit error
  with a quiet session, never as a silent mid-session swap.
- WARP rotations wait for the session to go quiet first, because reconnecting
  resets live sockets. Tor and pool rotations are immediate, with a 75 s
  cooldown.
- If two confirmed new addresses both come back walled, the allowance is not
  following the address: on WARP, fall back to Tor; otherwise pause for the
  allowance window, then resume waiting chats.
- On launch, scan for chats whose last message is the limit error and queue
  them.

### 4. Lockout clearing

- OpenCode Desktop writes lockout rows into
  `~/Library/Application Support/ai.opencode.desktop/drafts.sqlite`.
- After a verified rotation, delete only the lockout keys. Never touch chat
  history. Back the file up before the first edit, and refuse to edit while
  OpenCode holds it open.
- Exact key names are an open task: confirm from a real Monterey install
  before shipping this component. Until confirmed, this component ships
  disabled.

### 5. Resume

- Send `continue` to the chat that was waiting, following the bench-away
  guards: settle window, cooldown, per-session and hourly budgets, stall
  detection (three no-answer idles park the session), permission-wait guard,
  archived/child/fork guard, and the `.opencode/away.off` kill switch.
- Where the client exposes a server API, use it. AppleScript/`osascript`
  reload is the fallback for Desktop.

### 6. Doctor

`bench-switchback doctor` checks, and reports pass/fail per line:

- macOS version and architecture (`sw_vers`, `uname -m`)
- Python version
- `wgcf` and `wireproxy` present and runnable
- Tor daemon reachable, control port answers
- proxy port free or owned by us
- egress check returns `warp=on` on the WARP route
- client log path exists; client version and its macOS floor
- stale pause/lock files

### 7. Persistence

- launchd LaunchAgent (user) for the guard. No root daemon in v1.
- State in `~/Library/Application Support/bench-switchback/`, written
  atomically on every transition. After sleep, crash, or power loss the
  daemon restarts fail-closed and parked, then re-verifies egress.
- Kill switch file checked every guard tick.
- The proxy binds loopback only and is never exposed on a LAN interface.
  Any local process can use a loopback proxy; v1 accepts that boundary
  explicitly and logs proxy usage where the OS allows.

## Acceptance criteria for v1

1. On a Monterey machine, `doctor` passes the WARP primitive test: egress
   shows `warp=on`, re-register changes the `/64`.
2. A limit error in the client log triggers exactly one verified rotation,
   then one resume, with the session quiet rule honored on WARP.
3. Tor rotation changes the exit and the guard respects the 75 s cooldown.
4. Kill switch stops all sends within one tick.
5. All tests pass with `python3 -m unittest discover -s tests`.
6. Nothing in the default path needs root, a TUN device, or the official
   WARP client.

### 8. Browser lane (per-target routing)

The same proxy core serves browser-based cloud AIs (for example Grok,
Gab AI, Venice AI, Uncensored.chat) and web builders, not only coding
clients. Browsers already speak HTTP CONNECT and SOCKS5, so this lane
needs routing rules, not a new engine:

- Per-target rules map a host or host pattern to a route (WARP, Tor,
  pool). Rules live in config. Routing policy only answers "which
  route is requested?"; the state machine authorizes transitions and
  remains the only transition authority. Route changes never silently
  migrate existing TCP connections.
- Strict-mode semantics: every target resolves to `proxy_required`,
  `explicit_direct_allowed`, or `blocked`. Unknown target, missing
  route, unavailable route, pending verification, handshake failure,
  invalid PAC output, and in-progress transitions reject. Generated
  PAC never contains an implicit `DIRECT` fallback. Host matching
  normalizes case, trailing dots, IDN, ports, and IP literals; exact
  beats suffix beats wildcard; ambiguous matches fail closed; no
  substring matching.
- A SOCKS5 listener sits beside the CONNECT listener for browsers and
  tools that prefer SOCKS5, with remote DNS explicitly enabled and
  verified (never rely on browser defaults). Firefox ESR 140.x is
  the primary browser (native per-profile SOCKS5). Chromium-family
  browsers use `--proxy-server` or a generated PAC file from a
  dedicated profile and documented launcher; Chrome is pinned to 150
  on Monterey (151+ requires macOS 13).
- Honest boundary: a TCP proxy cannot contain UDP. WebRTC/STUN
  traffic may bypass the proxy; browser mode is not a full-tunnel
  leak-proof mechanism without root/TUN. v1 documents this, tests it
  with a controlled STUN endpoint, and ships a strict browser
  profile that restricts WebRTC where practical.
- Rotation for a browser target verifies IP, country, and ASN from
  outside, same as the coding-client path. There is no resume step
  for browsers; the guard rotates on owner command or on a detected
  limit response pattern for that target.
- A browser extension or userscript is a later convenience layer for
  one-click rotation and per-tab routing; v1 ships the listeners,
  rules, and setup docs.

## Open questions

- Which client runs on Monterey in practice (older OpenCode, pi Node lane,
  Aider)? Hardware test decides. See docs/test-plan.md.
- Exact `drafts.sqlite` lockout keys on macOS.
- Whether `wgcf` registration still succeeds from Monterey networks in 2026.
- Node floor for pi on Monterey.

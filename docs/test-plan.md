# Monterey hardware test plan

Run these on the actual Monterey Mac, in order. Record results here with
date, macOS version, and architecture. Each test gates a task packet.

Machine: MacBook Pro 13-inch (2016, Four Thunderbolt 3 Ports), 2.9 GHz
Dual-Core Intel Core i5, 8 GB RAM, Intel Iris Graphics 550 · macOS:
Monterey 12.7.6 (21H1320) · Arch: x86_64 (confirm with Test 1)

## Test 1 — Identify the machine (1 min)

```
sw_vers
uname -m
```

Result: _pending_

## Test 2 — Does current OpenCode run? (2 min)

```
curl -fsSL https://opencode.ai/install | bash
opencode --version
```

Expected on Monterey: a loader/minimum-version failure, confirming the
macOS 13 floor. If it runs, record the version — it changes the plan.

Result: _pending_

## Test 3 — Userspace WARP primitive (5 min) — gates T04

Download `wgcf` and `wireproxy` darwin binaries for your architecture, then:

```
wgcf register --accept-tos
wgcf generate
wireproxy -c wgcf-profile.conf   # adjust to the generated profile name
curl -x socks5h://127.0.0.1:1080 https://www.cloudflare.com/cdn-cgi/trace
```

Pass: output shows `warp=on` and an IPv6 egress. Then re-register and
confirm the `/64` changed.

Result: _pending_

## Test 4 — Tor primitive (3 min) — gates T05

Run the Tor Expert Bundle daemon, then:

```
curl --socks5-hostname 127.0.0.1:9050 https://check.torproject.org/api/ip
printf 'AUTHENTICATE\r\nSIGNAL NEWNYM\r\nQUIT\r\n' | nc 127.0.0.1 9051
curl --socks5-hostname 127.0.0.1:9050 https://check.torproject.org/api/ip
```

Pass: the exit address changes after NEWNYM.

Result: _pending_

## Test 5 — Client candidates (4 min)

Try, in order, and record which install and launch:

- pi (Node lane): record the Node version that installs.
- Aider: `curl -LsSf https://aider.chat/install.sh | sh`, then `aider --version`.
- Older OpenCode builds, if Tests 2 fails: record the last version that
  launches.

Result: _pending_

## Test 6 — Proxy bypass (gates T02)

With a client running through the proxy, stop the proxy and make the
client send a request. Pass: the request fails. If it succeeds, the
client has a direct path and the design is not fail-closed.

Result: _pending_

## Test 7 — Service acceptance

After a verified rotation, send one harmless request through the new
exit. Pass: the provider accepts it. A changed IP with a still-walled
service is a walled exit, not a success.

Result: _pending_

## Test 8 — Sleep, wake, crash

Rotate once, sleep the Mac, wake it on a different Wi-Fi network if
possible, and confirm the daemon re-verifies egress before resuming.
Then kill the daemon mid-rotation and confirm it restarts fail-closed
and parked.

Result: _pending_

## Decision after tests

- Test 3 passes → build the WARP route first (T04).
- Test 3 fails, Test 4 passes → Tor-first build; WARP via UTM path.
- Both fail (blocked UDP/Tor) → UTM Linux VM path or paid BYOK path.

# Client compatibility verification — assignment 2, 2026-12-11

Reviewer: ChatGPT (partner 2). Independent spot-checks by Muse (lead)
in the last section. Target: 2016 Intel MacBook Pro, x86_64, Monterey
12.7.6.

## Verdicts

| Candidate | Monterey | Proxy |
| --- | --- | --- |
| Pi 1.0 + Node 22.19.x + pi-bansos 0.9.2 | Safe (pinned Node 22) | Explicit config required |
| Aider + Python 3.12 | Safe | Unknown until runtime test |
| OpenCode legacy forks | See below | Unverified |
| Official OpenCode 1.x | Not safe (Bun floor) | Documented, with caveats |

## Findings

1. **Official OpenCode 1.x: excluded.** Inspected tags pin Bun 1.3.0
   (v1.0.0) and 1.3.5 (v1.1.47); Bun's documented macOS floor is 13.0.
   The 2016 i5 clears Bun's CPU floor (Nehalem+), but Monterey is below
   the OS floor. Mach-O deployment targets remain UNKNOWN (not
   extracted). No Monterey-compatible official 1.x found; do not spend
   T00 time on it except as an explicitly exploratory test.
2. **Pi + pi-bansos: lead candidate, conditional.** Pi 1.0 needs Node
   22.19+; Node 22 was tested/released on macOS 11 and ships a darwin
   x64 binary, while Node 24 prebuilds require macOS 13.5 — pin
   22.19.x, reject Node 24+. Pi documents an `httpProxy` setting.
   pi-bansos documents `BANSOS_OPENCODE_PROXY=http://127.0.0.1:41987`
   for HTTP CONNECT routing, **but its default behavior talks directly
   to upstream and it supports direct fallback** — that fails our
   strict rule by default. Pass requires explicit proxy config plus a
   verified no-direct-fallback test with every request observed at our
   listener.
3. **Aider: Python control candidate.** Python 3.12 universal2 supports
   macOS 10.13+. Proxy compliance across its LiteLLM/provider HTTP
   paths is UNKNOWN until tested.
4. **Legacy forks are three different projects; do not merge evidence.**
   - `leohenon/opencode-v1-legacy-cpu`: not inspectable (see Muse
     check below). Blocked.
   - `amstel8/opencode-legacy-cpu`: patched-Bun legacy builds with
     documented macOS 12.7.6 execution on Core 2 Duo/Xeon hardware.
     Runtime provenance limitation: the original Bun/JSC build tree is
     unavailable, so the runtime is not reproducible from preserved
     materials. Conditional.
   - `davenport651/opencode-legacy-cpu`: Node-runtime rebuild, archived,
     superseded by official v2 Node builds per its README.

## Strict T00 acceptance rule

A candidate passes only if every external provider request goes through
`127.0.0.1:41987` and no failure condition causes direct fallback.
Testing only the first model-list request is insufficient. Key tests:
runtime identity (pinned x86_64 build), OS launch, proxy environment,
explicit client proxy setting, proxy outage (requests must fail),
NO_PROXY scope, long streaming response, restart persistence, extension
traffic (discovery + inference), interrupted-connection recovery.

## Ranking for T00

1. Pi 1.0 + Node 22.19.x + pi-bansos 0.9.2 (disable/reject direct
   fallback)
2. Aider + Python 3.12
3. amstel8 legacy fork (provenance caveat)
4. Official OpenCode 1.x — excluded

Compatibility is not certification: no candidate is proxy-compliant
until the no-bypass test passes on the target machine.

## Muse verification (lead, 2026-12-11, via GitHub API)

- `leohenon/opencode-v1-legacy-cpu`: **404 Not Found** — the repository
  does not exist at that path. ChatGPT's earlier URL was wrong; the
  candidate is removed, not merely unknown.
- `amstel8/opencode-legacy-cpu`: real. Its README states the fork now
  starts from upstream **OpenCode 2.4.5**, current build targets macOS
  12 Monterey Intel x86_64 with a Penryn-compatible runtime, checked
  on Core 2 Duo T9900 and Xeon X5690 under macOS 12 with a real prompt
  and the terminal UI exercised. Stronger Monterey evidence than the
  review's release table; the custom-runtime provenance caveat stands.
  Our 2016 i5 (AVX2) is well above the Penryn floor this fork targets.
- `davenport651/opencode-legacy-cpu`: exists (README present).

Adopted: ranking above with amstel8 as the OpenCode-shaped candidate;
Node 22.19.x pinned for Pi; official 1.x excluded; leohenon removed.

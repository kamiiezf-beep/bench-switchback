# Monterey compatibility evidence

Researched 2026-12-11. "Yes" means the vendor floor is at or below macOS 12;
it does not mean observed running on Monterey hardware. Unknowns stay
unknown until the hardware tests in test-plan.md run.

## Blocked on Monterey

| Piece | Floor | Source |
| --- | --- | --- |
| OpenCode Desktop (current, 2.5.1) | macOS 13+ | vendor compatibility listings |
| Bun (OpenCode CLI runtime) | macOS 13.0+ | bun.sh/docs/installation |
| Cloudflare WARP / One client (current) | macOS 15+ | Cloudflare support lifecycle |
| Colima | macOS 13+ | colima.run/docs/faq |
| Docker Desktop (current) | current + two previous macOS | Docker docs |

## Works on Monterey

| Piece | Notes |
| --- | --- |
| Tor Browser (current) | macOS 10.15+, universal |
| Tor Expert Bundle | macOS x86_64 and aarch64 builds; NEWNYM is OS-agnostic |
| Python 3.11–3.13 | python.org universal2, macOS 10.13+ |
| pywebview (Cocoa) | system WebKit via PyObjC; pythonnet is Windows-only |
| MacPorts 2.12.6 | Monterey installer still published |
| UTM 5 | macOS 12+; the Linux VM fallback path |
| Aider | Python 3.10–3.12 |

## Workarounds and unknowns

- **wgcf + wireproxy**: Go binaries, userspace WireGuard, no TUN or root.
  The pi-bansos project already automates this hop on macOS x64/arm64, but
  Monterey specifically is untested.
- **pi (Node lane)**: Monterey status depends on the Node floor; untested.
- **Older OpenCode**: the last Monterey-safe version is not documented. A
  2.4.1 note mentions a macOS 12 SQLite fix, which conflicts with the 13+
  gate. Hardware test decides.
- **Older WARP client**: last Monterey build not identified in primary
  sources. Do not plan around it.
- **Homebrew**: Tier 3 on Monterey and on all Intel macOS. Bottles are rare;
  expect source builds.

## Target machine

MacBook Pro 13-inch (2016), 2.9 GHz Dual-Core Intel Core i5, 8 GB RAM,
Monterey 12.7.6. This machine cannot upgrade past Monterey, and 8 GB of RAM
on a dual-core CPU makes a Linux VM tight. Native userspace parts are
therefore the main path; the VM is a fallback, not the plan. All binaries
must have x86_64 builds.

## Paths on Monterey

1. **This project**: userspace rotation + a Monterey-runnable client.
   Lightest on this hardware, but the client question is still open.
2. **UTM Linux VM** running Switchback's Linux edition. Most faithful, but
   tight on 8 GB RAM: budget a 3–4 GB VM and expect slow builds.
3. **Aider + BYOK/Go**: no rotation, no terms risk, costs money.

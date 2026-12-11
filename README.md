# bench-switchback

A macOS Monterey (macOS 12) edition of the Switchback idea: keep an OpenCode
session moving when the free-tier limit wall appears, by rotating the network
exit the requests leave from and resuming the chat that was waiting.

Switchback ([Shadowy_Sphinx/opencode-unlimited](https://gitlab.com/Shadowy_Sphinx/opencode-unlimited),
MIT) does this on Windows and Linux. It does not run on macOS, and Monterey
adds three extra floors: current OpenCode Desktop needs macOS 13+, Bun needs
macOS 13.0+, and the current Cloudflare WARP client needs macOS 15+. This
project rebuilds the mechanism from parts that still work on Monterey:

- a local HTTP CONNECT proxy (Bun ignores `socks5://` proxy variables, so the
  proxy the client sees must speak HTTP CONNECT)
- userspace WARP rotation with `wgcf` + `wireproxy` (no official WARP client,
  no TUN, no root)
- Tor circuit rotation with `SIGNAL NEWNYM`
- a custom proxy pool with verified exits
- a guard that watches OpenCode's log for limit errors and rotates only when
  a rotation is real
- resume through the [bench-away](https://github.com/kamiiezf-beep/bench-away)
  pattern: send the next prompt on idle, with guards, budgets, and a kill
  switch

Status: **scaffold**. The spec, architecture, and task packets are in place so
a coding harness (Freebuff, DeepSeek Harness, or similar) can build the
implementation task by task. See [TASKS.md](TASKS.md) and the
[harness handoff pack](docs/harness-handoff.md).

## Who is building this

Two AI partners plus a build harness, coordinated through this repository:

- **Partner 1 — Muse**: repository lead. Monterey compatibility research,
  architecture, integration, and verification.
- **Partner 2 — ChatGPT**: independent reviewer. Architecture critique, edge
  cases, test design, and documentation clarity.
- **Build harness — Freebuff / DeepSeek Harness**: implements the task packets
  in [TASKS.md](TASKS.md) once the scaffold is approved.

The working agreement is in [PARTNERS.md](PARTNERS.md). Harness instructions
are in [AGENTS.md](AGENTS.md).

## Monterey reality check

Read [docs/monterey-compatibility.md](docs/monterey-compatibility.md) first.
The short version: Tor and Python still support Monterey; OpenCode, Bun, and
WARP do not. A Monterey-runnable client (Aider, an older OpenCode build, or
the Node lane of pi) is required for the rotator to be useful, and that is
still an open hardware test. See [docs/test-plan.md](docs/test-plan.md).

## Layout

```
src/bench_switchback/   Python package (proxy, guard, routes, doctor)
tests/                     stdlib unittest suite, no dependencies
scripts/                   Monterey hardware test script
launchd/                   LaunchAgent templates
docs/                      compatibility evidence and test plan
```

## Credit

The rotation-and-resume mechanism, route design, and guard rules come from
Switchback by Avatar (Shadowy_Sphinx), MIT-licensed. This project keeps that
credit and license. The resume guards follow bench-away by kamiiezf-beep.

## License

MIT. See [LICENSE](LICENSE).

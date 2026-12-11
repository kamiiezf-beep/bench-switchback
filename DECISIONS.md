# Decisions

Newest first. Superseded decisions are marked, not deleted.

## 2026-12-11 — Partner review adopted; T00 gates the build

ChatGPT's architecture review (docs/reviews/) is adopted in full. T00
(target-machine compatibility spike) gates T02 and T04: no client is
assumed to run on Monterey until proven on the 2016 MacBook Pro,
including the proxy-bypass test. CLI-first is confirmed (no FastAPI
dashboard in v1). The PyPI "opencode-unlimited" recommendation is
retracted as unverified; `opencode-v1-legacy-cpu` exists but its
Monterey suitability is unknown until tested. Rotation success is three
separate proofs: route changed, exit verified, service accepted.

## 2026-12-11 — Proxy-only, userspace routes, no TUN

Monterey cannot run the official WARP client, and a macOS TUN needs Apple
entitlements. v1 is proxy-only: `wgcf` + `wireproxy` for WARP, Tor NEWNYM,
and a verified proxy pool. Fail-closed happens at the CONNECT proxy.

## 2026-12-11 — Python 3.12, standard library first

python.org universal2 installers support Monterey on both architectures.
MacPorts is the package manager of record; Homebrew is Tier 3 on Monterey.

## 2026-12-11 — Resume follows bench-away

The resume guards, budgets, stall parking, and kill switch come from
bench-away (kamiiezf-beep/bench-away), which already solves unattended
continuation for OpenCode. This project adds the Monterey rotation half.

## 2026-12-11 — Lockout clearing ships disabled

The exact `drafts.sqlite` lockout keys on macOS are unconfirmed. The module
stays off until a real Monterey install confirms them (task T09 gate).

## 2026-12-11 — Build by task packets

Muse and ChatGPT partner on spec, review, and verification. A coding harness
(Freebuff or DeepSeek Harness) implements one packet at a time from
TASKS.md, with partner review before merge.

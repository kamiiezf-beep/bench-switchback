# Browser lane review — assignment 3, 2026-12-11

Reviewer: ChatGPT. Lead response: all changes adopted.

## Verdicts

- Per-target routing: **approve with changes**.
- T15 ordering: **keep after the coding-client core**.
- Freebuff work order 1 (T01): **proceed**, with documented
  forward-compatibility requirements only.

## Adopted changes

1. **Policy is not ownership.** The routing module only answers
   "which route is requested for this destination?" The state machine
   authorizes transitions; the route manager executes them; the
   verifier proves the exit; the proxy enforces. Route changes never
   silently migrate existing TCP connections — new connections use
   the new route, existing ones finish or fail explicitly.
2. **Strict fail-closed semantics.** Route vocabulary:
   `proxy_required`, `explicit_direct_allowed`, `blocked`. Unknown
   target, missing route, unavailable route, pending verification,
   handshake failure, invalid PAC output, and in-progress transitions
   all reject in strict mode. Generated PAC never contains an implicit
   `DIRECT` fallback.
3. **Host matching is normalized and deterministic.** Case, trailing
   dots, IDN, explicit ports, IPv4/IPv6 literals normalized; exact
   beats suffix beats wildcard; ambiguous equal-priority matches fail
   closed; no substring matching.
4. **DNS:** SOCKS5 remote DNS is explicitly enabled and verified
   (Firefox defaults changed at 128; never rely on defaults). DoH is
   tested separately.
5. **WebRTC/UDP boundary stated plainly:** a TCP proxy cannot contain
   UDP. Browser mode is not a full-tunnel leak-proof mechanism
   without root/TUN. v1 documents this, tests with a controlled STUN
   endpoint, and ships a strict browser profile that restricts
   WebRTC where practical. No profile is called "isolated" without
   test proof.
6. **Browser pins for Monterey:** Firefox ESR 140.x (minimum macOS
   10.15; current ESR line) is the primary browser lane. Chrome 150
   is the last Monterey-supported Chrome (151+ requires macOS 13;
   independently verified by the lead against Chrome release
   reporting). Chromium derivatives (Edge — also capped at 150 —
   Brave, Vivaldi) are UNKNOWN until each build floor is checked.
   Chromium proxy flags (`--proxy-server`, `--proxy-pac-url`) work
   without an extension but are launch-scoped; v1 uses a dedicated
   profile plus a documented launcher.
7. **T00a gains browser launch checks:** Firefox ESR 140.x launches,
   Chrome 150 launches, Firefox SOCKS5 profile works, Chromium
   `--proxy-server` and PAC selection work.
8. **T01 forward-compatibility (documented, not implemented):**
   versioned config schema that can grow a routing section without
   destructive migration; strict-mode semantics defined now; the
   state ledger exposes no arbitrary writes to future route/browser
   components.

## T15 acceptance additions

SOCKS5 remote DNS verified; WebRTC/STUN leakage documented and
tested; generated PAC contains no unintended DIRECT; dedicated
profile + launcher tested; rotation does not migrate existing
connections; target matching covers IDN, ports, trailing dots,
subdomains, and overlapping rules.

# Instructions for coding agents

You are building bench-switchback: a macOS Monterey (12.x) tool that
rotates the network exit a coding agent's requests leave from, then resumes
the waiting chat. Read SPEC.md and ARCHITECTURE.md before writing code.

## Hard constraints

- Target: macOS 12 Monterey. Primary machine is a 2016 Intel MacBook Pro
  (dual-core i5, 8 GB RAM, x86_64); keep the daemon under 150 MB idle RAM
  and require x86_64 builds for every external binary. Python 3.12,
  standard library only unless a task packet says otherwise.
- No root, no TUN, no NetworkExtension, no official Cloudflare WARP client.
- Nothing may assume macOS 13+ APIs, Bun, or current Homebrew bottles.
  MacPorts and python.org universal2 installers are the supported toolchains.
- Every rotation must verify its new exit from outside before it counts.
- Never edit `drafts.sqlite` until the lockout-keys task confirms the keys
  from a real install. The lockout module ships disabled until then.
- Never commit credentials, WARP profiles, or API keys.

## How to work

1. Take exactly one task packet from TASKS.md. Stay inside its scope.
2. Write the tests named in the packet first. Guards are ordered cheapest
   first, and every guard has a test.
3. Run `python3 -m unittest discover -s tests` and paste the result in your
   PR description.
4. If a packet assumption is false on Monterey, stop, write what you found in
   the PR, and mark the packet blocked. Do not work around a false assumption
   silently.
5. Keep modules small and single-purpose. Match the module map in
   ARCHITECTURE.md.

## Style

- Plain, direct code. Short functions. Comments explain why, not what.
- Config keys are typed and validated; unknown keys are rejected.
- Errors say what failed and what to try next, in plain words.
- Docs use plain language and explain technical terms on first use.

## Definition of done (per packet)

- Tests in the packet pass, full suite passes.
- `doctor` still runs and reports honestly.
- README or docs updated if behavior changed.
- PR description follows the format in PARTNERS.md.

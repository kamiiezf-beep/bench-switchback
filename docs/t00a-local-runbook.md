# T00a local runbook — 2016 MacBook Pro, Monterey 12.7.6

Owner + local Freebuff run this on the target machine. Record raw
output for every step in issue #1. A step passes only with its raw
output attached; "it worked" without output does not count.

Lane rule: local Freebuff owns hardware checks only. It does not
edit the `t01-config-state-cli` branch (cloud Freebuff owns PR #3)
and does not push code. Results go to issue #1 as comments.

## Step 0 — Machine identity

```
sw_vers
uname -m
sysctl -n machdep.cpu.brand_string
```

Pass: macOS 12.7.6, x86_64.

## Step 1 — Freebuff itself

```
freebuff --version   # or: record the Desktop app version
node --version
npm --version
```

Record exact versions. Note: Freebuff running at all is evidence
about its runtime floor; record which Node it uses.

## Step 2 — Node pin for Pi

Pi 1.0+ requires Node >= 22.19. Node 24+ needs macOS 13.5+, so the
pin is the latest 22.x.

```
node --version
```

Pass: v22.19.x or later 22.x. If Node is 24+, stop and report —
do not downgrade anything without the lead's go-ahead.

## Step 3 — Pi launch

Install Pi per its official instructions, then:

```
pi --version
pi --help | head -20
```

Pass: launches and prints a version on Monterey. Record the exact
Pi version and install method.

## Step 4 — Aider control

```
python3 --version
aider --version
```

Pass: Python 3.12.x and Aider launches. Record versions. (Aider's
proxy compliance is UNKNOWN and is tested in T00b, not here.)

## Step 5 — wgcf + wireproxy egress

Download the darwin x86_64 builds of wgcf and wireproxy. Register a
throwaway WARP profile, start wireproxy, then through its SOCKS5:

```
curl -s --socks5-hostname 127.0.0.1:<port> https://api.ipify.org
curl -s https://api.ipify.org
```

Pass: the two IPs differ and the proxied IP is a Cloudflare exit.
Record both IPs, the wgcf/wireproxy versions, and whether the exit
IPv6 /64 changes after re-registering once.

Never commit the WARP profile or any credential to the repo.

## Step 6 — Tor NEWNYM

Start Tor (Expert Bundle or MacPorts), confirm SOCKS works, send
SIGNAL NEWNYM on the control port, re-check the exit:

```
curl -s --socks5-hostname 127.0.0.1:9050 https://api.ipify.org
```

Pass: exit IP changes after NEWNYM (allow Tor's rate limit; wait
and retry once). Record Tor version and both IPs.

## Step 7 — Browser launch checks

- Firefox ESR 140.x launches; record exact version. In a test
  profile, set SOCKS5 to 127.0.0.1:9050 with remote DNS on
  (network.proxy.socks_remote_dns = true) and load a page.
- Chrome 150 launches; record exact version. Chrome 151+ requires
  macOS 13 and must not be installed.
- Chromium `--proxy-server` accepted on launch; `--proxy-pac-url`
  with a trivial PAC file selects the proxy.

## Step 8 — T01 doctor on real hardware (after PR #3 merges)

```
git clone https://github.com/kamiiezf-beep/bench-switchback
cd bench-switchback
python3 -m unittest discover -s tests
PYTHONPATH=src python3 -m bench_switchback.cli doctor
```

Pass: 76+ tests OK; doctor prints PASS/FAIL/UNKNOWN lines with
macOS and architecture PASS. Paste the full doctor output into
issue #1. This is T01's "doctor runs on macOS 12" acceptance.

## Reporting

One comment per step on issue #1: command, raw output, pass/fail.
Stop and report immediately if any step needs root, a system
extension, or a macOS upgrade — those are out of bounds by design.

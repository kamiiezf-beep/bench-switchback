#!/bin/sh
# Monterey hardware tests 1-2 from docs/test-plan.md. Read-only checks.
set -u

echo "== Test 1: machine =="
sw_vers 2>/dev/null || echo "sw_vers not available (not macOS?)"
uname -m
python3 --version 2>/dev/null || echo "python3 not found"

echo
echo "== Test 2: OpenCode present? =="
if command -v opencode >/dev/null 2>&1; then
  opencode --version || echo "opencode exists but failed to run"
else
  echo "opencode not installed. See docs/test-plan.md Test 2."
fi

echo
echo "== Route primitives present? =="
for tool in wgcf wireproxy tor; do
  if command -v "$tool" >/dev/null 2>&1; then
    echo "$tool: $(command -v "$tool")"
  else
    echo "$tool: not found"
  fi
done

echo
echo "Record results in docs/test-plan.md."

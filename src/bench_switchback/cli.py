"""Command line entry point. Scaffold: doctor and status report honestly
about what is not built yet instead of pretending."""

import platform
import sys


def doctor() -> int:
    checks = [
        ("macOS", platform.mac_ver()[0] or "not macOS"),
        ("architecture", platform.machine()),
        ("python", platform.python_version()),
        ("wgcf", "not checked yet (task T04)"),
        ("wireproxy", "not checked yet (task T04)"),
        ("tor", "not checked yet (task T05)"),
        ("proxy", "not built yet (task T02)"),
    ]
    for name, value in checks:
        print(f"{name}: {value}")
    return 0


def status() -> int:
    print("bench-switchback scaffold: no routes running yet. See TASKS.md.")
    return 0


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    command = argv[0] if argv else "status"
    if command == "doctor":
        return doctor()
    if command == "status":
        return status()
    print(f"unknown command: {command}. Try: doctor, status")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

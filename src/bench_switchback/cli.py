"""Command line entry point: doctor and status."""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

from .config import app_home, load_config
from .doctor import FAIL, PASS, UNKNOWN, format_check, probe_environment, run_checks
from .state import StateStore

USAGE = "usage: bench-switchback [--config PATH] {doctor,status}"


def _stamp(value: float | None) -> str:
    if not value:
        return "never"
    return datetime.fromtimestamp(value).strftime("%Y-%m-%d %H:%M:%S")


def doctor(config_path: Path | None = None) -> int:
    results = run_checks(probe_environment(config_path))
    for result in results:
        print(format_check(result))
    passed = sum(1 for result in results if result.status == PASS)
    failed = sum(1 for result in results if result.status == FAIL)
    unknown = sum(1 for result in results if result.status == UNKNOWN)
    print(f"{len(results)} checks: {passed} passed, {failed} failed, {unknown} unknown")
    if failed:
        print("exit 1: one or more checks FAILED")
    else:
        print(f"exit 0 means no FAIL; {unknown} unknown check(s) are not verification")
    return 0 if failed == 0 else 1


def status(config_path: Path | None = None) -> int:
    config, config_issues = load_config(config_path)
    # status is read-only: a corrupt ledger is reported, never moved aside.
    loaded = StateStore(app_home() / "state.json").load(preserve_corrupt=False)
    state = loaded.state
    route = state.route or (config.route.name if config else "unknown")
    hourly = config.resume.hourly_budget if config else "?"
    parked = sum(1 for session in state.sessions.values() if session.parked)
    print(f"phase: {state.phase}")
    print(f"route: {route}")
    print(f"exit: {state.exit_ip or 'none'}")
    print(f"hour sends: {state.hour_sends}/{hourly}")
    print(f"sessions: {len(state.sessions)} tracked, {parked} parked")
    print(f"rotations: {len(state.rotations)}")
    print(f"updated: {_stamp(state.updated_at)}")
    if state.note:
        print(f"note: {state.note}")
    issues = [*config_issues, *loaded.issues]
    for issue in issues:
        print(f"error: {issue}", file=sys.stderr)
    return 1 if issues else 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    config_path: Path | None = None
    command: str | None = None
    index = 0
    while index < len(argv):
        token = argv[index]
        if token in ("-h", "--help"):
            print(USAGE)
            return 0
        if token == "--config":
            if index + 1 >= len(argv):
                print(USAGE, file=sys.stderr)
                return 2
            config_path = Path(argv[index + 1])
            index += 2
            continue
        if command is not None:
            print(f"unexpected argument: {token}", file=sys.stderr)
            print(USAGE, file=sys.stderr)
            return 2
        command = token
        index += 1

    command = command or "status"
    if command == "doctor":
        return doctor(config_path)
    if command == "status":
        return status(config_path)
    print(f"unknown command: {command}. Try: doctor, status", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

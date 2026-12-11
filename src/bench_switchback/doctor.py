"""Readiness report: one line per check, PASS, FAIL or UNKNOWN.

A check that cannot run yet reports UNKNOWN. It never reports PASS, because a
doctor that says PASS without looking is worse than no doctor. FAIL means the
check ran and the machine is not ready.
"""

from __future__ import annotations

import platform
import shutil
import socket
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from .config import Config, app_home, load_config
from .state import StateStore

PASS = "PASS"
FAIL = "FAIL"
UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class Environment:
    macos_version: str
    architecture: str
    python_version: str
    config_issues: tuple[str, ...]
    state_writable: bool
    state_issues: tuple[str, ...]
    binaries: Mapping[str, str | None]
    proxy_port_free: bool
    tor_control_reachable: bool
    client_log: Path
    client_log_exists: bool
    kill_switch: Path
    kill_switch_engaged: bool
    lockout_enabled: bool
    guard_pattern_configured: bool
    route: str


@dataclass(frozen=True)
class CheckResult:
    name: str
    status: str
    detail: str

    @property
    def ok(self) -> bool:
        return self.status == PASS


def format_check(result: CheckResult) -> str:
    return f"{result.status} {result.name}: {result.detail}"


def _major_minor(version: str) -> tuple[int, int]:
    parts = []
    for piece in version.split(".")[:2]:
        digits = "".join(ch for ch in piece if ch.isdigit())
        if not digits:
            return (0, 0)
        parts.append(int(digits))
    while len(parts) < 2:
        parts.append(0)
    return (parts[0], parts[1])


def run_checks(env: Environment) -> tuple[CheckResult, ...]:
    results: list[CheckResult] = []

    mac_ok = bool(env.macos_version) and _major_minor(env.macos_version)[0] >= 12
    results.append(
        CheckResult(
            "macOS",
            PASS if mac_ok else FAIL,
            env.macos_version or "not macOS (Monterey 12.x is the target)",
        )
    )

    arch_ok = env.architecture in ("x86_64", "arm64")
    results.append(
        CheckResult("architecture", PASS if arch_ok else FAIL, env.architecture or "unknown")
    )

    if _major_minor(env.python_version) >= (3, 12):
        results.append(CheckResult("python", PASS, env.python_version))
    else:
        results.append(
            CheckResult(
                "python",
                FAIL,
                f"{env.python_version} (3.12+ is required)",
            )
        )

    results.append(
        CheckResult(
            "config",
            PASS if not env.config_issues else FAIL,
            "valid" if not env.config_issues else "; ".join(env.config_issues),
        )
    )

    state_ok = env.state_writable and not env.state_issues
    if state_ok:
        state_detail = "writable"
    else:
        reasons = []
        if not env.state_writable:
            reasons.append("state directory not writable")
        reasons.extend(env.state_issues)
        state_detail = "; ".join(reasons)
    results.append(CheckResult("state", PASS if state_ok else FAIL, state_detail))

    for name in ("wgcf", "wireproxy", "tor"):
        path = env.binaries.get(name)
        results.append(CheckResult(name, PASS if path else FAIL, path or "not found on PATH"))

    results.append(
        CheckResult(
            "tor control",
            PASS if env.tor_control_reachable else FAIL,
            "reachable"
            if env.tor_control_reachable
            else "no listener on the configured control port",
        )
    )

    results.append(
        CheckResult(
            "proxy port",
            PASS if env.proxy_port_free else FAIL,
            "free" if env.proxy_port_free else "already in use",
        )
    )

    results.append(
        CheckResult(
            "egress",
            UNKNOWN,
            "no route built yet; egress verification lands in T03 (warp=on in T04)",
        )
    )

    results.append(
        CheckResult(
            "client log",
            PASS if env.client_log_exists else FAIL,
            str(env.client_log) if env.client_log_exists else f"missing: {env.client_log}",
        )
    )

    results.append(
        CheckResult(
            "process memory",
            UNKNOWN,
            "no managed processes yet; per-process RSS lands in T14",
        )
    )

    if env.kill_switch_engaged:
        results.append(CheckResult("kill switch", FAIL, f"engaged: {env.kill_switch}"))
    else:
        results.append(CheckResult("kill switch", PASS, "not engaged"))

    if env.lockout_enabled:
        results.append(
            CheckResult("lockout", FAIL, "enabled before drafts.sqlite keys are confirmed")
        )
    else:
        results.append(CheckResult("lockout", PASS, "disabled by design (T09 gate holds)"))

    if env.guard_pattern_configured:
        results.append(CheckResult("guard pattern", PASS, "configured"))
    else:
        results.append(
            CheckResult(
                "guard pattern",
                UNKNOWN,
                "no confirmed limit pattern; the guard will not rotate (T07 gate)",
            )
        )

    return tuple(results)


def _port_free(host: str, port: int) -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind((host, port))
    except OSError:
        return False
    finally:
        sock.close()
    return True


def _reachable(host: str, port: int, timeout: float = 0.3) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _writable(home: Path) -> bool:
    try:
        home.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=home, prefix=".doctor-"):
            pass
    except OSError:
        return False
    return True


def probe_environment(config_path: Path | None = None) -> Environment:
    config, config_issues = load_config(config_path)
    cfg = config or Config()
    home = app_home()
    loaded = StateStore(home / "state.json").load(preserve_corrupt=False)
    log_path = Path(cfg.guard.log_path).expanduser()
    kill_switch = Path(cfg.resume.kill_switch).expanduser()
    return Environment(
        macos_version=platform.mac_ver()[0],
        architecture=platform.machine(),
        python_version=platform.python_version(),
        config_issues=tuple(config_issues),
        state_writable=_writable(home),
        state_issues=loaded.issues,
        binaries={name: shutil.which(name) for name in ("wgcf", "wireproxy", "tor")},
        proxy_port_free=_port_free(cfg.proxy.host, cfg.proxy.port),
        tor_control_reachable=_reachable(cfg.proxy.host, cfg.tor.control_port),
        client_log=log_path,
        client_log_exists=log_path.exists(),
        kill_switch=kill_switch,
        kill_switch_engaged=kill_switch.exists(),
        lockout_enabled=cfg.lockout.enabled,
        guard_pattern_configured=bool(cfg.guard.limit_pattern),
        route=cfg.route.name,
    )

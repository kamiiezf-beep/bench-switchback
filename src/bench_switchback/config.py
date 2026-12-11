"""Typed configuration: TOML in, frozen dataclasses out.

Unknown keys and type errors are failures, not warnings. A config typo that
silently keeps a default port sends traffic somewhere the operator did not
choose, and a proxy that starts on the wrong port is worse than one that
refuses to start.

The file carries `schema_version` (defaults to 1 when absent). A newer file
than this build supports is refused with an upgrade message. An older file is
upgraded through `_MIGRATIONS`, so a future routing section is added by
migration, never by rewriting the operator's file.
"""

from __future__ import annotations

import os
import re
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

ROUTE_NAMES = ("warp-userspace", "tor", "pool")
POOL_SCHEMES = ("socks5", "socks5h", "http", "https")
LOOPBACK_HOSTS = ("127.0.0.1", "::1", "localhost")

# Strict-mode vocabulary. Documented here now; the proxy and routing modules
# enforce it later. In every mode an unknown target, a missing or unavailable
# route, a failed handshake and an in-progress transition are blocked. The
# modes differ only in whether an explicitly authorized target may leave
# without a route.
# - proxy_required: every request needs a route. No direct egress, ever.
# - explicit_direct_allowed: direct egress only for targets the operator lists
#   explicitly. Nothing is authorized by default.
# - blocked: no egress at all (kill switch).
STRICT_PROXY_REQUIRED = "proxy_required"
STRICT_EXPLICIT_DIRECT = "explicit_direct_allowed"
STRICT_BLOCKED = "blocked"
STRICT_MODES = (STRICT_PROXY_REQUIRED, STRICT_EXPLICIT_DIRECT, STRICT_BLOCKED)

CONFIG_SCHEMA_VERSION = 1

EGRESS_PROXY_SCHEMES = ("socks5", "socks5h", "http")
# Three independent flat-answer sources. ipinfo's `org` carries the ASN,
# ipapi has a flat `asn`, and the Cloudflare trace adds the warp flag.
DEFAULT_EGRESS_SOURCES = (
    "https://ipinfo.io/json",
    "https://ipapi.co/json",
    "https://www.cloudflare.com/cdn-cgi/trace",
)

# version -> function upgrading a raw config table to the next version. A
# future routing section lands here as version 2, so an existing config keeps
# working instead of being rejected or rewritten by hand.
_MIGRATIONS: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {}


def app_home() -> Path:
    override = os.environ.get("BENCH_SWITCHBACK_HOME")
    if override:
        return Path(override).expanduser()
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "bench-switchback"
    return Path.home() / ".local" / "share" / "bench-switchback"


def default_config_path() -> Path:
    return app_home() / "bench-switchback.toml"


@dataclass(frozen=True)
class ProxyConfig:
    host: str = "127.0.0.1"
    port: int = 41987
    strict_mode: str = STRICT_PROXY_REQUIRED
    max_tunnels: int = 64
    idle_timeout_s: int = 120
    buffer_bytes: int = 65536


@dataclass(frozen=True)
class RouteConfig:
    name: str = "warp-userspace"


@dataclass(frozen=True)
class TorConfig:
    socks_port: int = 9050
    control_port: int = 9051
    cooldown_s: int = 75
    newnym_wait_s: int = 30


@dataclass(frozen=True)
class PoolConfig:
    nodes: tuple[str, ...] = ()


@dataclass(frozen=True)
class GuardConfig:
    log_path: str = "~/.local/share/opencode/log/opencode.log"
    limit_pattern: str = ""
    quiet_window_s: int = 30
    walled_limit: int = 2


@dataclass(frozen=True)
class ResumeConfig:
    settle_s: int = 15
    cooldown_s: int = 120
    session_budget: int = 40
    hourly_budget: int = 100
    stall_limit: int = 3
    kill_switch: str = "~/.opencode/away.off"


@dataclass(frozen=True)
class EgressConfig:
    sources: tuple[str, ...] = DEFAULT_EGRESS_SOURCES
    quorum: int = 2
    timeout_s: int = 5
    max_body_bytes: int = 65536
    # Empty means direct. A route supplies its own SOCKS5/HTTP endpoint.
    proxy: str = ""


@dataclass(frozen=True)
class LockoutConfig:
    enabled: bool = False
    db_path: str = "~/Library/Application Support/ai.opencode.desktop/drafts.sqlite"


@dataclass(frozen=True)
class Config:
    proxy: ProxyConfig = field(default_factory=ProxyConfig)
    route: RouteConfig = field(default_factory=RouteConfig)
    tor: TorConfig = field(default_factory=TorConfig)
    pool: PoolConfig = field(default_factory=PoolConfig)
    guard: GuardConfig = field(default_factory=GuardConfig)
    resume: ResumeConfig = field(default_factory=ResumeConfig)
    lockout: LockoutConfig = field(default_factory=LockoutConfig)
    egress: EgressConfig = field(default_factory=EgressConfig)


Validator = Callable[[Any], "str | None"]


def _ok(_value: Any) -> str | None:
    return None


def _int_range(low: int, high: int) -> Validator:
    def validate(value: Any) -> str | None:
        if not low <= value <= high:
            return f"must be {low}..{high}, got {value}"
        return None

    return validate


def _port(value: int) -> str | None:
    return _int_range(1, 65535)(value)


def _loopback(value: str) -> str | None:
    if value not in LOOPBACK_HOSTS:
        return f"must be a loopback address ({', '.join(LOOPBACK_HOSTS)}); never bind a LAN interface"
    return None


def _nonempty(value: str) -> str | None:
    if not value.strip():
        return "must not be empty"
    return None


def _route_name(value: str) -> str | None:
    if value not in ROUTE_NAMES:
        return f"must be one of {', '.join(ROUTE_NAMES)}, got {value!r}"
    return None


def _strict_mode(value: str) -> str | None:
    if value not in STRICT_MODES:
        return f"must be one of {', '.join(STRICT_MODES)}, got {value!r}"
    return None


def _nodes(value: list[Any]) -> str | None:
    for node in value:
        if not isinstance(node, str):
            return "every node must be a string"
        try:
            parts = urlsplit(node)
            port = parts.port
        except ValueError as exc:
            return f"node {node!r}: invalid URL ({exc})"
        if parts.scheme not in POOL_SCHEMES:
            return f"node {node!r}: scheme must be one of {', '.join(POOL_SCHEMES)}"
        if parts.username is not None or parts.password is not None:
            return f"node {node!r}: must not carry a username or password; keep credentials out of the config"
        if parts.path not in ("", "/") or parts.query or parts.fragment:
            return f"node {node!r}: must be scheme://host:port with no path, query or fragment"
        if not parts.hostname or port is None:
            return f"node {node!r}: needs a host and a port"
        if not 0 < port <= 65535:
            return f"node {node!r}: port out of range"
    return None


def _egress_sources(value: list[Any]) -> str | None:
    hosts: set[str] = set()
    for source in value:
        if not isinstance(source, str):
            return "every source must be a string"
        try:
            parts = urlsplit(source)
            parts.port
        except ValueError as exc:
            return f"source {source!r}: invalid URL ({exc})"
        if parts.scheme != "https":
            return f"source {source!r}: must be https; a plain-HTTP answer can be rewritten in transit"
        if parts.username is not None or parts.password is not None:
            return f"source {source!r}: must not carry credentials"
        if parts.fragment:
            return f"source {source!r}: must not carry a fragment"
        if not parts.hostname:
            return f"source {source!r}: needs a host"
        if parts.hostname in hosts:
            return (
                f"source {source!r}: duplicate host {parts.hostname!r}; "
                "quorum needs independent sources"
            )
        hosts.add(parts.hostname)
    return None


def _egress_proxy(value: str) -> str | None:
    if value == "":
        return None
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError as exc:
        return f"invalid proxy URL ({exc})"
    if parts.scheme not in EGRESS_PROXY_SCHEMES:
        return f"scheme must be one of {', '.join(EGRESS_PROXY_SCHEMES)}, got {parts.scheme!r}"
    if parts.username is not None or parts.password is not None:
        return "must not carry a username or password; keep credentials out of the config"
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        return "must be scheme://host:port with no path, query or fragment"
    if not parts.hostname or port is None:
        return "needs a host and a port"
    if not 0 < port <= 65535:
        return "port out of range"
    return None


def _limit_pattern(value: str) -> str | None:
    if value == "":
        return None
    try:
        pattern = re.compile(value)
    except re.error as exc:
        return f"invalid regex: {exc}"
    if pattern.search(""):
        return "matches empty text, so it would fire on every log line"
    return None


# Section -> key -> (type, validator, default). The default is not type
# checked: it is trusted code, the file is not.
_SPEC: dict[str, dict[str, tuple[type, Validator, Any]]] = {
    "proxy": {
        "host": (str, _loopback, "127.0.0.1"),
        "port": (int, _port, 41987),
        "strict_mode": (str, _strict_mode, STRICT_PROXY_REQUIRED),
        "max_tunnels": (int, _int_range(1, 1024), 64),
        "idle_timeout_s": (int, _int_range(5, 3600), 120),
        "buffer_bytes": (int, _int_range(4096, 1 << 20), 65536),
    },
    "route": {
        "name": (str, _route_name, "warp-userspace"),
    },
    "tor": {
        "socks_port": (int, _port, 9050),
        "control_port": (int, _port, 9051),
        "cooldown_s": (int, _int_range(0, 3600), 75),
        "newnym_wait_s": (int, _int_range(0, 300), 30),
    },
    "pool": {
        "nodes": (list, _nodes, ()),
    },
    "guard": {
        "log_path": (str, _nonempty, "~/.local/share/opencode/log/opencode.log"),
        "limit_pattern": (str, _limit_pattern, ""),
        "quiet_window_s": (int, _int_range(0, 600), 30),
        "walled_limit": (int, _int_range(1, 10), 2),
    },
    "resume": {
        "settle_s": (int, _int_range(0, 600), 15),
        "cooldown_s": (int, _int_range(0, 3600), 120),
        "session_budget": (int, _int_range(1, 1000), 40),
        "hourly_budget": (int, _int_range(1, 1000), 100),
        "stall_limit": (int, _int_range(1, 10), 3),
        "kill_switch": (str, _nonempty, "~/.opencode/away.off"),
    },
    "lockout": {
        "enabled": (bool, _ok, False),
        "db_path": (str, _nonempty, "~/Library/Application Support/ai.opencode.desktop/drafts.sqlite"),
    },
    "egress": {
        "sources": (list, _egress_sources, DEFAULT_EGRESS_SOURCES),
        "quorum": (int, _int_range(1, 10), 2),
        "timeout_s": (int, _int_range(1, 60), 5),
        "max_body_bytes": (int, _int_range(1024, 1 << 20), 65536),
        "proxy": (str, _egress_proxy, ""),
    },
}


def _check_section(
    name: str,
    raw: dict[str, Any],
    spec: dict[str, tuple[type, Validator, Any]],
    issues: list[str],
) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for key in raw:
        if key not in spec:
            issues.append(f"{name}.{key}: unknown key")
    for key, (expected, validate, default) in spec.items():
        if key not in raw:
            values[key] = default
            continue
        value = raw[key]
        # Exact type match: bool is not an int here, and "41987" is not a port.
        if type(value) is not expected:
            issues.append(
                f"{name}.{key}: expected {expected.__name__}, got {type(value).__name__}"
            )
            continue
        message = validate(value)
        if message:
            issues.append(f"{name}.{key}: {message}")
            continue
        values[key] = value
    return values


def _upgrade(raw: dict[str, Any], version: int) -> tuple[dict[str, Any] | None, list[str]]:
    while version < CONFIG_SCHEMA_VERSION:
        step = _MIGRATIONS.get(version)
        if step is None:
            return None, [
                f"schema_version {version}: no migration registered to {CONFIG_SCHEMA_VERSION}"
            ]
        raw = step(raw)
        version += 1
    return raw, []


def parse_config(raw: dict[str, Any]) -> tuple[Config | None, list[str]]:
    issues: list[str] = []
    if not isinstance(raw, dict):
        return None, ["config root must be a table"]
    raw = dict(raw)
    version = raw.pop("schema_version", CONFIG_SCHEMA_VERSION)
    if type(version) is not int:
        return None, [f"schema_version: expected int, got {type(version).__name__}"]
    if version > CONFIG_SCHEMA_VERSION:
        return None, [
            f"schema_version {version} is newer than this build supports "
            f"({CONFIG_SCHEMA_VERSION}); upgrade bench-switchback"
        ]
    if version < CONFIG_SCHEMA_VERSION:
        upgraded, migration_issues = _upgrade(raw, version)
        if upgraded is None:
            return None, migration_issues
        raw = upgraded
    for name in raw:
        if name not in _SPEC:
            issues.append(f"{name}: unknown section")
    sections: dict[str, dict[str, Any]] = {}
    for name, spec in _SPEC.items():
        section = raw.get(name, {})
        if not isinstance(section, dict):
            issues.append(f"{name}: expected a table")
            continue
        sections[name] = _check_section(name, section, spec, issues)
    if not issues and sections["route"]["name"] == "pool" and not sections["pool"]["nodes"]:
        issues.append(
            "route.name: 'pool' selected but pool.nodes is empty; add a node or choose another route"
        )
    if not issues:
        issues.extend(_egress_quorum_issues(sections["egress"]))
    if issues:
        return None, issues
    config = Config(
        proxy=ProxyConfig(**sections["proxy"]),
        route=RouteConfig(**sections["route"]),
        tor=TorConfig(**sections["tor"]),
        pool=PoolConfig(nodes=tuple(sections["pool"]["nodes"])),
        guard=GuardConfig(**sections["guard"]),
        resume=ResumeConfig(**sections["resume"]),
        lockout=LockoutConfig(**sections["lockout"]),
        egress=EgressConfig(
            sources=tuple(sections["egress"]["sources"]),
            quorum=sections["egress"]["quorum"],
            timeout_s=sections["egress"]["timeout_s"],
            max_body_bytes=sections["egress"]["max_body_bytes"],
            proxy=sections["egress"]["proxy"],
        ),
    )
    return config, []


def _egress_quorum_issues(section: dict[str, Any]) -> list[str]:
    """A quorum must be a majority of at least two independent sources."""
    count = len(section["sources"])
    quorum = section["quorum"]
    if count < 2:
        return ["egress.sources: at least 2 independent sources are required"]
    if quorum > count:
        return [f"egress.quorum: {quorum} is more than the {count} configured sources"]
    if quorum < count // 2 + 1:
        return [
            f"egress.quorum: {quorum} is not a majority of {count} sources; "
            "a minority could verify an exit"
        ]
    return []


def load_config(path: Path | None = None) -> tuple[Config | None, list[str]]:
    """Load config from `path`, or from the default location when None.

    A missing default file is not an error: defaults from SPEC.md apply. A
    missing file the operator named explicitly is an error, so a typo in
    `--config` cannot silently run the daemon on stock settings.
    """
    target = default_config_path() if path is None else Path(path).expanduser()
    try:
        text = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        if path is None:
            return Config(), []
        return None, [f"config file not found: {target}"]
    except OSError as exc:
        return None, [f"cannot read {target}: {exc}"]
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        return None, [f"{target}: invalid TOML: {exc}"]
    return parse_config(raw)

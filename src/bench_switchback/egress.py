"""Prove the current exit from outside: address, family, /64, country, ASN.

Verification only. This module never rotates a route and never writes state; a
caller hands the result to the T01 state machine, which commits it.

The check asks several independent HTTPS sources through one route: direct, or
the SOCKS5/HTTP proxy that the route supplies. A result is verified only when
at least `quorum` sources returned a usable answer and every usable answer
agrees on the exit address, country, ASN and warp flag. Disagreement is a typed
failure that carries every answer: it is reported, never averaged, and never
turned into a majority vote that hides a lying source.

Every failure is a value with a kind, so no exception escapes `verify_exit`.
`malformed` means a source answered but the answer is unusable; `unreachable`
and `timeout` mean it did not answer; `quorum_not_met` means too few usable
answers; `incomplete` means the usable answers carried no country or no ASN.

A comparison returns `changed`, `unchanged` or `unverified`, and `unverified`
is fail-closed: no rotation decision may rest on it.

An IPv6 exit is recorded with its /64 prefix, because a WARP rotation is proven
by a new /64, not by a new host address inside the same prefix. Source answers
are JSON objects or `key=value` lines (the Cloudflare trace format). Country is
read only from ISO-style keys or a two-letter value, never guessed from a full
country name, and ipinfo's coordinate `loc` is not mistaken for one.
"""

from __future__ import annotations

import ipaddress
import json
import re
import socket
import ssl
import time
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlsplit

from .config import EgressConfig

UNREACHABLE = "unreachable"
TIMEOUT = "timeout"
MALFORMED = "malformed"
DISAGREEMENT = "disagreement"
QUORUM_NOT_MET = "quorum_not_met"
INCOMPLETE = "incomplete"
INVALID_CONFIG = "invalid_config"

FAILURE_KINDS = (
    UNREACHABLE,
    TIMEOUT,
    MALFORMED,
    DISAGREEMENT,
    QUORUM_NOT_MET,
    INCOMPLETE,
    INVALID_CONFIG,
)

# Body text kept with an answer for the ledger and the doctor report.
MAX_RAW_CHARS = 4000

_ADDRESS_KEYS = ("ip", "address", "query")
_ISO_COUNTRY_KEYS = ("country_iso", "country_code", "countrycode")
_ASN_KEYS = ("asn", "as_number", "asn_number")
_ISO_COUNTRY = re.compile(r"^[A-Za-z]{2}$")
_AS_NUMBER = re.compile(r"^(?:AS)?(\d{1,10})$", re.IGNORECASE)
_AS_FROM_ORG = re.compile(r"^AS(\d{1,10})\b", re.IGNORECASE)


@dataclass(frozen=True)
class SourceAnswer:
    """One source's answer, parsed and normalized."""

    source: str
    address: str
    family: str
    prefix: str | None
    country: str | None
    asn: str | None
    warp: bool | None
    raw: str


@dataclass(frozen=True)
class VerifiedExit:
    """An exit that at least `quorum` agreeing sources reported."""

    address: str
    family: str
    prefix: str | None
    country: str
    asn: str
    warp: bool | None
    via: str
    sources: tuple[str, ...]
    answers: tuple[SourceAnswer, ...]
    checked_at: float
    # Sources that did not answer, kept so a verified exit still shows what
    # was missing ("2 of 3 sources agreed") instead of hiding it.
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class EgressFailure:
    kind: str
    detail: str
    answers: tuple[SourceAnswer, ...] = ()
    checked_at: float = 0.0


EgressResult = VerifiedExit | EgressFailure


CHANGED = "changed"
UNCHANGED = "unchanged"
UNVERIFIED = "unverified"
CHANGE_STATUSES = (CHANGED, UNCHANGED, UNVERIFIED)


@dataclass(frozen=True)
class ExitChange:
    """Machine-readable outcome of a comparison.

    `status` is the contract: `changed` and `unchanged` are proven results,
    while `unverified` means the comparison could not be trusted (no recorded
    exit, unparsable address, inconsistent family or prefix). Callers must
    treat `unverified` as fail-closed: no rotation decision may rest on it.
    `changed` is a convenience that is true only for `changed`.
    """

    status: str
    detail: str

    @property
    def changed(self) -> bool:
        return self.status == CHANGED


class _ParseError(ValueError):
    """A source answer that cannot be used."""


class Transport(Protocol):
    """Fetch one source over one route. Tests supply fakes with this shape."""

    def fetch(self, url: str, timeout_s: float, proxy: str | None, max_bytes: int) -> bytes: ...


class _FetchError(Exception):
    """A typed fetch failure that `verify_exit` turns into a value."""

    def __init__(self, kind: str, detail: str):
        super().__init__(detail)
        self.kind = kind
        self.detail = detail


def _fields_from_json(text: str) -> dict[str, Any]:
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise _ParseError(f"invalid JSON: {exc}") from None
    if not isinstance(data, dict):
        raise _ParseError("JSON answer is not an object")
    return {str(key).lower(): value for key, value in data.items()}


def _fields_from_text(text: str) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    for line in text.splitlines():
        name, separator, value = line.partition("=")
        if separator and name.strip():
            fields[name.strip().lower()] = value.strip()
    return fields


def _find(fields: dict[str, Any], names: tuple[str, ...]) -> Any:
    for name in names:
        value = fields.get(name)
        if value is not None and value != "":
            return value
    return None


def _country(fields: dict[str, Any]) -> str | None:
    for name in _ISO_COUNTRY_KEYS:
        value = fields.get(name)
        if value is None or value == "":
            continue
        if not isinstance(value, str) or not _ISO_COUNTRY.match(value.strip()):
            raise _ParseError(f"{name}: {value!r} is not a two-letter country code")
        return value.strip().upper()
    # `country` may be a full name, and ipinfo's JSON `loc` is a
    # latitude/longitude pair, so only a two-letter value is a country here.
    # A full name is not mapped: an unknown mapping is never guessed.
    for name in ("country", "loc"):
        value = fields.get(name)
        if isinstance(value, str) and _ISO_COUNTRY.match(value.strip()):
            return value.strip().upper()
    return None


def _asn(fields: dict[str, Any]) -> str | None:
    for name in _ASN_KEYS:
        value = fields.get(name)
        if value is None or value == "":
            continue
        if isinstance(value, int) and not isinstance(value, bool):
            value = str(value)
        match = _AS_NUMBER.match(value.strip()) if isinstance(value, str) else None
        if match is None:
            raise _ParseError(f"{name}: {value!r} is not an AS number")
        return f"AS{int(match.group(1))}"
    org = fields.get("org")
    if isinstance(org, str):
        match = _AS_FROM_ORG.match(org.strip())
        if match:
            return f"AS{int(match.group(1))}"
    return None


def _warp(fields: dict[str, Any]) -> bool | None:
    value = fields.get("warp")
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("on", "true", "1", "yes"):
            return True
        if text in ("off", "false", "0", "no"):
            return False
    raise _ParseError(f"warp: {value!r} is not on or off")


def parse_answer(source: str, body: bytes) -> SourceAnswer:
    """Parse one source body. Raises `_ParseError`, never another type."""
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise _ParseError(f"body is not UTF-8: {exc}") from None
    stripped = text.strip()
    if not stripped:
        raise _ParseError("empty body")
    fields = _fields_from_json(stripped) if stripped.startswith("{") else _fields_from_text(stripped)
    raw_address = _find(fields, _ADDRESS_KEYS)
    if raw_address is None:
        raise _ParseError("no exit address in the answer")
    try:
        address = ipaddress.ip_address(str(raw_address).strip())
    except ValueError:
        raise _ParseError(f"exit address {raw_address!r} is not an IP address") from None
    if address.version == 6:
        family = "ipv6"
        prefix = str(ipaddress.IPv6Network(f"{address}/64", strict=False))
    else:
        family = "ipv4"
        prefix = None
    return SourceAnswer(
        source=source,
        address=str(address),
        family=family,
        prefix=prefix,
        country=_country(fields),
        asn=_asn(fields),
        warp=_warp(fields),
        raw=text[:MAX_RAW_CHARS],
    )


def _agreed(answers: tuple[SourceAnswer, ...], field: str) -> tuple[Any, str | None]:
    values = [(answer.source, getattr(answer, field)) for answer in answers if getattr(answer, field) is not None]
    if not values:
        return None, None
    first = values[0][1]
    if any(value != first for _, value in values):
        listed = ", ".join(f"{source} -> {value}" for source, value in values)
        return None, f"sources disagree on {field}: {listed}"
    return first, None


def _clear_failure_kind(failures: list[tuple[str, str, str]]) -> str:
    kinds = {kind for _, kind, _ in failures}
    return kinds.pop() if len(kinds) == 1 else QUORUM_NOT_MET


def _config_issue(config: EgressConfig) -> str | None:
    """The rules a config must meet before it can verify anything.

    The parser enforces these for a config file. This check repeats them here
    because `verify_exit` is a public API: a hand-built EgressConfig must not
    buy a verified exit with a quorum the parser would have rejected.
    """
    sources = tuple(config.sources)
    if len(sources) < 2:
        return "at least two independent sources are required"
    hosts: set[str] = set()
    for source in sources:
        try:
            parts = urlsplit(source)
            parts.port
        except ValueError:
            return f"source {source!r} is not a valid URL"
        if parts.scheme != "https" or not parts.hostname:
            return f"source {source!r} must be https with a host"
        host = parts.hostname.lower()
        if host in hosts:
            return f"source {source!r} repeats host {host!r}; quorum needs independent sources"
        hosts.add(host)
    if config.quorum > len(sources):
        return f"quorum {config.quorum} is more than the {len(sources)} configured sources"
    if config.quorum < len(sources) // 2 + 1:
        return (
            f"quorum {config.quorum} is not a majority of {len(sources)} sources; "
            "a minority could verify an exit"
        )
    if config.timeout_s <= 0:
        return "timeout_s must be positive"
    if config.max_body_bytes <= 0:
        return "max_body_bytes must be positive"
    if config.proxy:
        return _proxy_issue(config.proxy)
    return None


def verify_exit(
    config: EgressConfig,
    transport: Transport | None = None,
    proxy: str | None = None,
    now: float | None = None,
) -> EgressResult:
    """Ask every configured source through one route and return a typed result.

    `transport=None` uses the real HTTPS client. `proxy=None` keeps the
    endpoint from the config; an explicit value overrides it, so a route can
    supply its own SOCKS5/HTTP endpoint.
    """
    checked_at = time.time() if now is None else now
    issue = _config_issue(config)
    if issue is not None:
        return EgressFailure(INVALID_CONFIG, f"egress config: {issue}", (), checked_at)
    sources = tuple(config.sources)
    endpoint = (config.proxy or None) if proxy is None else (proxy or None)
    quorum = config.quorum
    fetcher = transport or HttpTransport()

    answers: list[SourceAnswer] = []
    failures: list[tuple[str, str, str]] = []
    for source in sources:
        try:
            body = fetcher.fetch(source, float(config.timeout_s), endpoint, config.max_body_bytes)
        except _FetchError as exc:
            failures.append((source, exc.kind, exc.detail))
            continue
        except TimeoutError as exc:
            failures.append((source, TIMEOUT, str(exc) or "timed out"))
            continue
        except OSError as exc:
            failures.append((source, UNREACHABLE, f"{type(exc).__name__}: {exc}"))
            continue
        except Exception as exc:  # The contract: no transport error escapes.
            failures.append((source, UNREACHABLE, f"unexpected {type(exc).__name__}: {exc}"))
            continue
        if len(body) > config.max_body_bytes:
            failures.append(
                (source, MALFORMED, f"body is {len(body)} bytes, over the {config.max_body_bytes} limit")
            )
            continue
        try:
            answers.append(parse_answer(source, body))
        except _ParseError as exc:
            failures.append((source, MALFORMED, str(exc)))

    if len(answers) < quorum:
        detail = f"{len(answers)} of {len(sources)} sources usable, quorum is {quorum}"
        if failures:
            notes = "; ".join(f"{source}: {kind}: {text}" for source, kind, text in failures)
            detail = f"{detail} ({notes})"
        kind = _clear_failure_kind(failures) if failures else QUORUM_NOT_MET
        return EgressFailure(kind, detail, tuple(answers), checked_at)

    answers_tuple = tuple(answers)
    exits = {(answer.family, answer.address) for answer in answers_tuple}
    if len(exits) > 1:
        listed = ", ".join(f"{answer.source} -> {answer.address}" for answer in answers_tuple)
        return EgressFailure(
            DISAGREEMENT,
            f"sources disagree on the exit address: {listed}",
            answers_tuple,
            checked_at,
        )

    notes = tuple(f"{source}: {kind}: {text}" for source, kind, text in failures)
    country, conflict = _agreed(answers_tuple, "country")
    if conflict:
        return EgressFailure(DISAGREEMENT, conflict, answers_tuple, checked_at)
    asn, conflict = _agreed(answers_tuple, "asn")
    if conflict:
        return EgressFailure(DISAGREEMENT, conflict, answers_tuple, checked_at)
    warp, conflict = _agreed(answers_tuple, "warp")
    if conflict:
        return EgressFailure(DISAGREEMENT, conflict, answers_tuple, checked_at)

    missing = [name for name, value in (("country", country), ("asn", asn)) if value is None]
    if missing:
        return EgressFailure(
            INCOMPLETE,
            f"no source reported {' or '.join(missing)}; the exit is not fully proven",
            answers_tuple,
            checked_at,
        )

    first = answers_tuple[0]
    return VerifiedExit(
        address=first.address,
        family=first.family,
        prefix=first.prefix,
        country=country,
        asn=asn,
        warp=warp,
        via=endpoint or "direct",
        sources=tuple(answer.source for answer in answers_tuple),
        answers=answers_tuple,
        checked_at=checked_at,
        notes=notes,
    )


def exit_key(text: str) -> str | None:
    """Compare key for an exit: the /64 for IPv6, the address for IPv4."""
    try:
        value = ipaddress.ip_address(text.strip())
    except (AttributeError, ValueError):
        return None
    if value.version == 6:
        return str(ipaddress.IPv6Network(f"{value}/64", strict=False))
    return str(value)


def compare_exit(
    current: VerifiedExit,
    previous: str | None,
    expected: str | None = None,
) -> ExitChange:
    """An exit counts as changed only against a recorded or expected value.

    The comparison key comes from `current.address`, never from the metadata a
    caller supplied. A family or prefix that does not match the address is
    refused outright, so a hand-built VerifiedExit cannot claim a match or a
    change it does not have.
    """
    current_key = exit_key(current.address)
    if current_key is None:
        return ExitChange(
            UNVERIFIED, f"verified exit address {current.address!r} is not an IP address"
        )
    parsed = ipaddress.ip_address(current.address.strip())
    wanted_family = "ipv6" if parsed.version == 6 else "ipv4"
    wanted_prefix = (
        str(ipaddress.IPv6Network(f"{parsed}/64", strict=False)) if parsed.version == 6 else None
    )
    if current.family != wanted_family:
        return ExitChange(
            UNVERIFIED,
            f"verified exit metadata is inconsistent: family {current.family!r} "
            f"for {current.address}",
        )
    if current.prefix != wanted_prefix:
        return ExitChange(
            UNVERIFIED,
            f"verified exit metadata is inconsistent: prefix {current.prefix!r} "
            f"for {current.address}",
        )
    if expected is not None:
        wanted = exit_key(expected)
        if wanted is None:
            return ExitChange(UNVERIFIED, f"expected exit {expected!r} is not an IP address")
        if current_key == wanted:
            return ExitChange(CHANGED, f"exit matches the expected {expected}")
        return ExitChange(UNCHANGED, f"exit {current.address} does not match the expected {expected}")
    if previous is None:
        return ExitChange(UNVERIFIED, "no recorded previous exit: a change cannot be proven")
    recorded = exit_key(previous)
    if recorded is None:
        return ExitChange(UNVERIFIED, f"recorded previous exit {previous!r} is not an IP address")
    if current_key == recorded:
        return ExitChange(UNCHANGED, f"exit is unchanged at {current.address}")
    return ExitChange(CHANGED, f"exit changed from {previous} to {current.address}")


_MAX_HEAD = 65536
_MAX_LINE = 8192


def _remaining(deadline: float, timeout_s: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0.0:
        raise _FetchError(TIMEOUT, f"request exceeded its {timeout_s:g}s deadline")
    return remaining


def _send(sock: Any, data: bytes, deadline: float, timeout_s: float) -> None:
    sock.settimeout(_remaining(deadline, timeout_s))
    sock.sendall(data)


class _Reader:
    """Buffered reads over a socket, under one deadline for the whole request.

    Each read shrinks the socket timeout to the time left, so a peer that
    trickles one byte per timeout cannot extend the request forever.
    """

    def __init__(self, sock: Any, deadline: float, timeout_s: float, buffer: bytes = b""):
        self._sock = sock
        self._deadline = deadline
        self._timeout_s = timeout_s
        self._buffer = buffer

    def buffered(self) -> bool:
        return bool(self._buffer)

    def _fill(self) -> bool:
        self._sock.settimeout(_remaining(self._deadline, self._timeout_s))
        chunk = self._sock.recv(4096)
        if not chunk:
            return False
        self._buffer += chunk
        return True

    def read_until(self, marker: bytes, limit: int) -> bytes:
        while marker not in self._buffer:
            if len(self._buffer) > limit:
                raise _FetchError(MALFORMED, "response line is too large")
            if not self._fill():
                raise _FetchError(MALFORMED, f"response ended before {marker!r}")
        head, _, self._buffer = self._buffer.partition(marker)
        return head

    def read_exact(self, count: int) -> bytes:
        while len(self._buffer) < count:
            if not self._fill():
                raise _FetchError(MALFORMED, "response body is shorter than its declared length")
        body, self._buffer = self._buffer[:count], self._buffer[count:]
        return body

    def read_to_end(self, limit: int) -> bytes:
        while len(self._buffer) <= limit:
            if not self._fill():
                break
        if len(self._buffer) > limit:
            raise _FetchError(MALFORMED, f"response body is over the {limit} byte limit")
        body, self._buffer = self._buffer, b""
        return body


def _status_code(line: bytes) -> int:
    parts = line.split(None, 2)
    if len(parts) < 2 or not parts[0].startswith(b"HTTP/"):
        raise _FetchError(MALFORMED, f"bad status line {line[:80]!r}")
    try:
        return int(parts[1])
    except ValueError:
        raise _FetchError(MALFORMED, f"bad status code {parts[1]!r}") from None


def _read_chunked(reader: _Reader, max_bytes: int) -> bytes:
    body = bytearray()
    while True:
        line = reader.read_until(b"\r\n", 128)
        try:
            size = int(line.split(b";", 1)[0].strip(), 16)
        except ValueError:
            raise _FetchError(MALFORMED, f"bad chunk size {line[:32]!r}") from None
        if size == 0:
            while reader.read_until(b"\r\n", _MAX_LINE):
                pass
            return bytes(body)
        if len(body) + size > max_bytes:
            raise _FetchError(MALFORMED, f"chunked body is over the {max_bytes} byte limit")
        body += reader.read_exact(size)
        if reader.read_until(b"\r\n", 2):
            raise _FetchError(MALFORMED, "chunk is not terminated by CRLF")


def _read_response(sock: Any, max_bytes: int, deadline: float, timeout_s: float) -> bytes:
    reader = _Reader(sock, deadline, timeout_s)
    status = _status_code(reader.read_until(b"\r\n", _MAX_LINE))
    headers: dict[bytes, bytes] = {}
    head_size = 0
    while True:
        line = reader.read_until(b"\r\n", _MAX_LINE)
        head_size += len(line)
        if head_size > _MAX_HEAD:
            raise _FetchError(MALFORMED, "response headers are too large")
        if not line:
            break
        name, _, value = line.partition(b":")
        headers[name.strip().lower()] = value.strip()
    if status != 200:
        raise _FetchError(UNREACHABLE, f"source returned HTTP {status}")
    if b"chunked" in headers.get(b"transfer-encoding", b"").lower():
        return _read_chunked(reader, max_bytes)
    declared = headers.get(b"content-length")
    if declared is not None:
        try:
            count = int(declared)
        except ValueError:
            raise _FetchError(MALFORMED, f"bad Content-Length {declared!r}") from None
        if count < 0 or count > max_bytes:
            raise _FetchError(MALFORMED, f"Content-Length {count} is over the {max_bytes} byte limit")
        return reader.read_exact(count)
    return reader.read_to_end(max_bytes)


def _recv_exact(sock: Any, count: int, deadline: float, timeout_s: float) -> bytes:
    data = b""
    while len(data) < count:
        sock.settimeout(_remaining(deadline, timeout_s))
        chunk = sock.recv(count - len(data))
        if not chunk:
            raise _FetchError(UNREACHABLE, "proxy closed the connection mid-handshake")
        data += chunk
    return data


def _authority(host: str, port: int) -> str:
    if ":" in host:
        return f"[{host}]:{port}" if port != 443 else f"[{host}]"
    return host if port == 443 else f"{host}:{port}"


def _socks5_handshake(
    sock: Any, host: str, port: int, deadline: float, timeout_s: float
) -> None:
    _send(sock, b"\x05\x01\x00", deadline, timeout_s)
    version, method = _recv_exact(sock, 2, deadline, timeout_s)
    if version != 5:
        raise _FetchError(MALFORMED, f"SOCKS5 proxy answered version {version}")
    if method != 0:
        raise _FetchError(UNREACHABLE, "SOCKS5 proxy requires authentication; use a no-auth local proxy")
    try:
        name = host.encode("idna")
    except UnicodeError:
        raise _FetchError(MALFORMED, f"cannot encode host {host!r} for SOCKS5") from None
    if len(name) > 255:
        raise _FetchError(MALFORMED, "host name is too long for SOCKS5")
    _send(
        sock,
        b"\x05\x01\x00\x03" + bytes([len(name)]) + name + port.to_bytes(2, "big"),
        deadline,
        timeout_s,
    )
    reply = _recv_exact(sock, 4, deadline, timeout_s)
    if reply[0] != 5:
        raise _FetchError(MALFORMED, f"SOCKS5 reply has version {reply[0]}")
    if reply[1] != 0:
        raise _FetchError(UNREACHABLE, f"SOCKS5 connect failed with code {reply[1]}")
    address_type = reply[3]
    if address_type == 1:
        remainder = 4
    elif address_type == 4:
        remainder = 16
    elif address_type == 3:
        remainder = _recv_exact(sock, 1, deadline, timeout_s)[0]
    else:
        raise _FetchError(MALFORMED, f"SOCKS5 reply has address type {address_type}")
    _recv_exact(sock, remainder + 2, deadline, timeout_s)


def _http_connect(
    sock: Any, host: str, port: int, deadline: float, timeout_s: float
) -> None:
    # CONNECT always names the port, even 443; only a Host header may omit it.
    target = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
    _send(sock, f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode("ascii"), deadline, timeout_s)
    reader = _Reader(sock, deadline, timeout_s)
    status = _status_code(reader.read_until(b"\r\n", _MAX_LINE))
    while reader.read_until(b"\r\n", _MAX_LINE):
        pass
    if status != 200:
        raise _FetchError(UNREACHABLE, f"proxy CONNECT returned HTTP {status}")
    if reader.buffered():
        raise _FetchError(MALFORMED, "proxy sent data before the TLS handshake")


def _connect(host: str, port: int, timeout: float) -> Any:
    try:
        return socket.create_connection((host, port), timeout=timeout)
    except TimeoutError:
        raise _FetchError(TIMEOUT, f"connect to {host}:{port} timed out") from None
    except OSError as exc:
        raise _FetchError(UNREACHABLE, f"connect to {host}:{port}: {exc}") from None


def _proxy_issue(endpoint: str) -> str | None:
    try:
        parts = urlsplit(endpoint)
        port = parts.port
    except ValueError as exc:
        return f"egress proxy {endpoint!r} is not a valid URL ({exc})"
    if parts.scheme not in ("socks5", "socks5h", "http"):
        return f"egress proxy {endpoint!r} must use socks5, socks5h or http"
    if not parts.hostname or port is None:
        return f"egress proxy {endpoint!r} needs a host and a port"
    return None


def _proxy_connect(
    endpoint: str, host: str, port: int, timeout_s: float, deadline: float
) -> Any:
    issue = _proxy_issue(endpoint)
    if issue is not None:
        raise _FetchError(MALFORMED, issue)
    parts = urlsplit(endpoint)
    proxy_port = parts.port or (1080 if parts.scheme.startswith("socks5") else 8080)
    sock = _connect(parts.hostname, proxy_port, timeout_s)
    try:
        if parts.scheme.startswith("socks5"):
            _socks5_handshake(sock, host, port, deadline, timeout_s)
        else:
            _http_connect(sock, host, port, deadline, timeout_s)
    except BaseException:
        sock.close()
        raise
    return sock


def _request(host: str, port: int, path: str) -> bytes:
    request = (
        f"GET {path} HTTP/1.1\r\n"
        f"Host: {_authority(host, port)}\r\n"
        "User-Agent: bench-switchback-egress/1\r\n"
        "Accept: application/json, text/plain\r\n"
        "Accept-Encoding: identity\r\n"
        "Connection: close\r\n\r\n"
    )
    try:
        return request.encode("ascii")
    except UnicodeEncodeError:
        raise _FetchError(MALFORMED, "source URL contains non-ASCII characters") from None


class HttpTransport:
    """HTTPS GET, direct or through a SOCKS5/HTTP CONNECT proxy.

    One request per source, no connection reuse, no certificate bypass. The
    host name is always sent to the proxy, so a SOCKS5 endpoint resolves it
    (remote DNS), which is what a Tor or WARP endpoint needs.
    """

    def fetch(self, url: str, timeout_s: float, proxy: str | None, max_bytes: int) -> bytes:
        try:
            return self._fetch(url, timeout_s, proxy, max_bytes)
        except _FetchError:
            raise
        except TimeoutError:
            raise _FetchError(TIMEOUT, f"{url}: timed out after {timeout_s:g}s") from None
        except OSError as exc:
            raise _FetchError(UNREACHABLE, f"{url}: {type(exc).__name__}: {exc}") from None

    def _fetch(self, url: str, timeout_s: float, proxy: str | None, max_bytes: int) -> bytes:
        deadline = time.monotonic() + timeout_s
        try:
            parts = urlsplit(url)
            port = parts.port or 443
        except ValueError as exc:
            raise _FetchError(MALFORMED, f"source {url!r}: {exc}") from None
        if parts.scheme != "https":
            raise _FetchError(MALFORMED, f"source {url!r}: only https is allowed")
        host = parts.hostname
        if not host:
            raise _FetchError(MALFORMED, f"source {url!r}: no host")
        path = parts.path or "/"
        if parts.query:
            path = f"{path}?{parts.query}"
        sock = (
            _proxy_connect(proxy, host, port, timeout_s, deadline)
            if proxy
            else _connect(host, port, timeout_s)
        )
        try:
            sock.settimeout(_remaining(deadline, timeout_s))
            context = ssl.create_default_context()
            with context.wrap_socket(sock, server_hostname=host) as tls:
                _send(tls, _request(host, port, path), deadline, timeout_s)
                return _read_response(tls, max_bytes, deadline, timeout_s)
        finally:
            sock.close()

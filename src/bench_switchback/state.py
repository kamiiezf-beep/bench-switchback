"""Persisted ledger and the one owner of lifecycle transitions.

Contract: this module defines the versioned state schema and the only legal
transition vocabulary. No other module writes state directly; guard, proxy,
routes and resume ask for a transition through `State.transition` and persist
through `StateStore.save`. Reading is open to everyone.

Writes are atomic (temp file, fsync, rename, directory fsync). A leftover temp
file is never read, so an interrupted write leaves the previous state intact.
A corrupt, incomplete or wrong-version ledger is set aside and reported as a
parked state. A restart of a readable ledger lands parked with the exit
cleared, because the old egress is no longer proven. Budget counters survive:
a crash must not refund an allowance.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
HOUR_S = 3600.0
MAX_ROTATIONS = 200
MAX_SESSIONS = 500

PHASES = (
    "idle",
    "checking_route",
    "rotating",
    "verifying_exit",
    "verifying_service",
    "resuming",
    "parked",
    "failed",
)

# The legal graph. Anything not in this table is rejected. `parked` resumes
# only through a fresh route check, never straight back into a send.
TRANSITIONS: dict[str, frozenset[str]] = {
    "idle": frozenset({"checking_route", "parked", "failed"}),
    "checking_route": frozenset({"rotating", "idle", "parked", "failed"}),
    "rotating": frozenset({"verifying_exit", "parked", "failed"}),
    "verifying_exit": frozenset({"verifying_service", "rotating", "parked", "failed"}),
    "verifying_service": frozenset({"resuming", "rotating", "parked", "failed"}),
    "resuming": frozenset({"idle", "parked", "failed"}),
    "parked": frozenset({"checking_route", "idle", "failed"}),
    "failed": frozenset({"parked"}),
}


class StateError(ValueError):
    """The state file cannot be trusted as written."""


class IllegalTransition(ValueError):
    """The requested phase is not reachable from the current phase."""


@dataclass(frozen=True)
class Rotation:
    at: float
    route: str
    exit_ip: str | None
    verified: bool
    walled: bool


@dataclass(frozen=True)
class Session:
    sends: int = 0
    stalls: int = 0
    parked: bool = False
    parked_reason: str | None = None
    last_send: float | None = None


def _number(raw: dict[str, Any], key: str) -> float:
    value = raw.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise StateError(f"{key}: expected a number, got {type(value).__name__}")
    return float(value)


def _optional_number(raw: dict[str, Any], key: str) -> float | None:
    value = raw.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise StateError(f"{key}: expected a number or null")
    return float(value)


def _count(raw: dict[str, Any], key: str) -> int:
    value = raw.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise StateError(f"{key}: expected an integer, got {type(value).__name__}")
    return value


def _optional_text(raw: dict[str, Any], key: str) -> str | None:
    value = raw.get(key)
    if value is not None and not isinstance(value, str):
        raise StateError(f"{key}: expected a string or null")
    return value


@dataclass(frozen=True)
class State:
    phase: str = "idle"
    route: str | None = None
    exit_ip: str | None = None
    verified_at: float | None = None
    hour_started: float = 0.0
    hour_sends: int = 0
    sessions: dict[str, Session] = field(default_factory=dict)
    rotations: tuple[Rotation, ...] = ()
    note: str | None = None
    updated_at: float = 0.0

    def tick(self, now: float) -> State:
        """Roll the hourly window. A backwards clock keeps the old window,
        so a clock jump cannot refund a spent allowance."""
        if self.hour_started <= 0.0 or now - self.hour_started >= HOUR_S:
            return replace(self, hour_started=now, hour_sends=0, updated_at=now)
        return self

    def can_send(self, chat: str, session_budget: int, hourly_budget: int) -> str | None:
        """Return the refusal reason, or None when a send is allowed."""
        if self.hour_sends >= hourly_budget:
            return f"hourly budget spent ({self.hour_sends}/{hourly_budget})"
        session = self.sessions.get(chat)
        if session is None:
            return None
        if session.parked:
            return f"session parked: {session.parked_reason or 'no reason recorded'}"
        if session.sends >= session_budget:
            return f"session budget spent ({session.sends}/{session_budget})"
        return None

    def spend(self, chat: str, now: float) -> State:
        session = self.sessions.get(chat, Session())
        sessions = dict(self.sessions)
        sessions[chat] = replace(session, sends=session.sends + 1, last_send=now)
        return replace(
            self,
            hour_sends=self.hour_sends + 1,
            sessions=_trim_sessions(sessions),
            updated_at=now,
        )

    def stall(self, chat: str, now: float, limit: int) -> State:
        """Record a no-answer idle. At the limit, the session parks."""
        session = self.sessions.get(chat, Session())
        stalls = session.stalls + 1
        parked = stalls >= limit
        sessions = dict(self.sessions)
        sessions[chat] = replace(
            session,
            stalls=stalls,
            parked=parked,
            parked_reason="stalled: no answer after repeated resumes"
            if parked
            else session.parked_reason,
        )
        return replace(self, sessions=_trim_sessions(sessions), updated_at=now)

    def park_session(self, chat: str, reason: str, now: float) -> State:
        session = self.sessions.get(chat, Session())
        sessions = dict(self.sessions)
        sessions[chat] = replace(session, parked=True, parked_reason=reason)
        return replace(self, sessions=_trim_sessions(sessions), updated_at=now)

    def transition(self, phase: str, now: float, note: str | None = None) -> State:
        if phase not in PHASES:
            raise IllegalTransition(f"unknown phase: {phase!r}")
        if phase not in TRANSITIONS[self.phase]:
            raise IllegalTransition(f"{self.phase} -> {phase} is not a legal transition")
        return replace(self, phase=phase, note=note, updated_at=now)

    def with_rotation(self, rotation: Rotation, now: float) -> State:
        rotations = (self.rotations + (rotation,))[-MAX_ROTATIONS:]
        return replace(
            self,
            rotations=rotations,
            route=rotation.route,
            exit_ip=rotation.exit_ip if rotation.verified else None,
            verified_at=now if rotation.verified else None,
            updated_at=now,
        )

    def recover(self, now: float) -> State:
        """Restart path, allowed from any phase. The old exit is unproven."""
        return replace(
            self,
            phase="parked",
            exit_ip=None,
            verified_at=None,
            note="restart: re-verify egress before resuming",
            updated_at=now,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": SCHEMA_VERSION,
            "phase": self.phase,
            "route": self.route,
            "exit_ip": self.exit_ip,
            "verified_at": self.verified_at,
            "hour_started": self.hour_started,
            "hour_sends": self.hour_sends,
            "sessions": {
                chat: {
                    "sends": session.sends,
                    "stalls": session.stalls,
                    "parked": session.parked,
                    "parked_reason": session.parked_reason,
                    "last_send": session.last_send,
                }
                for chat, session in self.sessions.items()
            },
            "rotations": [
                {
                    "at": rotation.at,
                    "route": rotation.route,
                    "exit_ip": rotation.exit_ip,
                    "verified": rotation.verified,
                    "walled": rotation.walled,
                }
                for rotation in self.rotations
            ],
            "note": self.note,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> State:
        if not isinstance(raw, dict):
            raise StateError("state root must be an object")
        version = raw.get("version")
        if version != SCHEMA_VERSION:
            raise StateError(f"unsupported state version: {version!r}")
        phase = raw.get("phase")
        if not isinstance(phase, str) or phase not in PHASES:
            raise StateError(f"phase: expected one of {', '.join(PHASES)}")
        route = _optional_text(raw, "route")
        exit_ip = _optional_text(raw, "exit_ip")

        sessions_raw = raw.get("sessions", {})
        if not isinstance(sessions_raw, dict):
            raise StateError("sessions: expected an object")
        sessions: dict[str, Session] = {}
        for chat, item in sessions_raw.items():
            if not isinstance(chat, str) or not isinstance(item, dict):
                raise StateError("sessions: every entry needs a string key and an object value")
            parked = item.get("parked", False)
            if type(parked) is not bool:
                raise StateError(f"sessions.{chat}.parked: expected bool")
            sessions[chat] = Session(
                sends=_count(item, "sends"),
                stalls=_count(item, "stalls"),
                parked=parked,
                parked_reason=_optional_text(item, "parked_reason"),
                last_send=_optional_number(item, "last_send"),
            )

        rotations_raw = raw.get("rotations", [])
        if not isinstance(rotations_raw, list):
            raise StateError("rotations: expected a list")
        rotations: list[Rotation] = []
        for item in rotations_raw[-MAX_ROTATIONS:]:
            if not isinstance(item, dict):
                raise StateError("rotations: every entry must be an object")
            route_name = item.get("route")
            if not isinstance(route_name, str):
                raise StateError("rotations.route: expected a string")
            verified = item.get("verified")
            walled = item.get("walled")
            if type(verified) is not bool or type(walled) is not bool:
                raise StateError("rotations.verified/walled: expected bool")
            rotations.append(
                Rotation(
                    at=_number(item, "at"),
                    route=route_name,
                    exit_ip=_optional_text(item, "exit_ip"),
                    verified=verified,
                    walled=walled,
                )
            )

        return cls(
            phase=phase,
            route=route,
            exit_ip=exit_ip,
            verified_at=_optional_number(raw, "verified_at"),
            hour_started=_number(raw, "hour_started"),
            hour_sends=_count(raw, "hour_sends"),
            sessions=_trim_sessions(sessions),
            rotations=tuple(rotations),
            note=_optional_text(raw, "note"),
            updated_at=_number(raw, "updated_at"),
        )


def _trim_sessions(sessions: dict[str, Session]) -> dict[str, Session]:
    if len(sessions) <= MAX_SESSIONS:
        return sessions
    newest = sorted(sessions.items(), key=lambda item: item[1].last_send or 0.0, reverse=True)
    return dict(newest[:MAX_SESSIONS])


@dataclass(frozen=True)
class LoadResult:
    state: State
    issues: tuple[str, ...]
    fresh: bool


class StateStore:
    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self, preserve_corrupt: bool = True) -> LoadResult:
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return LoadResult(State(), (), True)
        except OSError as exc:
            return self._failed(f"state unreadable: {exc}", preserve_corrupt)
        try:
            state = State.from_dict(json.loads(text))
        except (ValueError, StateError) as exc:
            return self._failed(f"state corrupt: {exc}", preserve_corrupt)
        return LoadResult(state, (), False)

    def startup(self) -> LoadResult:
        """Daemon entry point: a readable ledger comes back parked.

        First run (no file) stays idle. A corrupt file is already parked by
        `load`. An already parked state is left alone rather than rewritten
        on every launch.
        """
        loaded = self.load()
        if loaded.fresh or loaded.issues or loaded.state.phase == "parked":
            return loaded
        state = loaded.state.recover(time.time())
        self.save(state)
        return LoadResult(state, (), False)

    def _failed(self, reason: str, preserve_corrupt: bool) -> LoadResult:
        issues = [reason]
        if preserve_corrupt:
            moved = self._set_aside()
            if moved:
                issues.append(f"corrupt state kept at {moved}")
        now = time.time()
        return LoadResult(
            State(phase="parked", note=reason, updated_at=now),
            tuple(issues),
            False,
        )

    def _set_aside(self) -> Path | None:
        # Overwriting a ledger we could not parse would destroy the only
        # evidence of what happened before the crash.
        target = self.path.with_name(self.path.name + ".corrupt")
        if target.exists():
            target = self.path.with_name(f"{self.path.name}.corrupt.{int(time.time())}")
        try:
            os.replace(self.path, target)
        except OSError:
            return None
        return target

    def save(self, state: State) -> None:
        parent = self.path.parent
        parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=parent, prefix=".state-", suffix=".tmp")
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(state.to_dict(), handle, indent=2, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.path)
        except OSError:
            try:
                tmp.unlink()
            except OSError:
                # The rename never happened, so the old state is intact and
                # the leftover temp path is ours alone.
                pass
            raise
        dir_fd = os.open(parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)

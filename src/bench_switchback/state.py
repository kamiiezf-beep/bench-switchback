"""Persisted ledger and the one owner of lifecycle transitions.

Contract: this module defines the versioned state schema and the only legal
transition vocabulary. No other module writes state directly. Phase, send,
stall, rotation and session-park changes are produced by the methods below and
persisted with `StateStore.commit`, which refuses a phase the transition table
does not allow from the phase on disk. Reading is open to everyone.

Writes are atomic (temp file, fsync, rename, directory fsync). A leftover temp
file is never read, so an interrupted write leaves the previous state intact.
A corrupt, incomplete or wrong-version ledger is set aside under a name that is
never reused and is reported as a parked state. A restart of a readable ledger
lands parked with the exit cleared, because the old egress is no longer proven.

Budget counters survive a restart: a crash must not refund an allowance. A
forward clock jump past the hour does not refund it either; the window restarts
at the new time and the spent count is kept, so at most the next hour is lost.
`State.window_at` is the one place that policy lives, and `commit` checks every
claimed window change against it, so a one-second move of `hour_started` cannot
reset the count. The window never moves backwards and never refunds.

The session table never evicts a tracked chat. At the cap, tracking a new chat
fails instead of dropping an old budget record. The cap is 500 chats; an
operator with more chats than that must finish or reset one of them, because a
new chat cannot be tracked until a record leaves the table.

One writer per ledger. `StateStore` reads and rewrites the whole file and does
not lock it, so two running daemons that share a state path will lose writes and
can interleave their budgets. T10 enforces a single daemon instance; until then
the caller owns that guarantee and must not start a second writer.

A directory fsync failure raises OSError after the rename. The new ledger is in
place at that point, but its survival of a power loss is not proven; callers
must treat durability as unknown rather than retry blindly.
"""

from __future__ import annotations

import json
import math
import os
import tempfile
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
HOUR_S = 3600.0
# A rollover later than this past the hour is treated as a clock jump, not as
# ordinary elapsed time, so a jump cannot refund the hourly allowance.
CLOCK_JUMP_SLACK_S = 300.0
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
    "parked": frozenset({"checking_route", "failed"}),
    "failed": frozenset({"parked"}),
}

REQUIRED_FIELDS = (
    "version",
    "phase",
    "hour_started",
    "hour_sends",
    "sessions",
    "rotations",
    "updated_at",
)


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


def _number(raw: dict[str, Any], key: str, minimum: float = 0.0) -> float:
    value = raw.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise StateError(f"{key}: expected a number, got {type(value).__name__}")
    number = float(value)
    if not math.isfinite(number):
        raise StateError(f"{key}: must be a finite number, got {value!r}")
    if number < minimum:
        raise StateError(f"{key}: must be >= {minimum}, got {number}")
    return number


def _optional_number(raw: dict[str, Any], key: str) -> float | None:
    value = raw.get(key)
    if value is None:
        return None
    return _number(raw, key)


def _count(raw: dict[str, Any], key: str) -> int:
    value = raw.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise StateError(f"{key}: expected an integer, got {type(value).__name__}")
    if value < 0:
        raise StateError(f"{key}: must be >= 0, got {value}")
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

    def window_at(self, now: float) -> tuple[float, int]:
        """Return `(hour_started, hour_sends)` this state must carry at `now`.

        The single owner of the rollover policy. `hour_started == 0` means the
        window never started; starting it keeps any recorded send, because
        clearing them there would refund a budget from a hand-built state. A
        backwards clock keeps the old window. A rollover within the slack after
        the hour resets the count: normal time passed. A larger jump cannot
        prove that an allowance was earned, so the window restarts at `now`
        with the spent count kept, which bounds the loss to one hour. `commit`
        compares a claimed window against this.
        """
        if self.hour_started == 0.0:
            return now, self.hour_sends
        elapsed = now - self.hour_started
        if elapsed < HOUR_S:
            return self.hour_started, self.hour_sends
        if elapsed > HOUR_S + CLOCK_JUMP_SLACK_S:
            return now, self.hour_sends
        return now, 0

    def tick(self, now: float) -> State:
        """Roll the hourly window without ever refunding a spent allowance."""
        started, sends = self.window_at(now)
        if started == self.hour_started and sends == self.hour_sends:
            return self
        return replace(self, hour_started=started, hour_sends=sends, updated_at=now)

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

    def _writable_sessions(self, chat: str) -> dict[str, Session]:
        """Copy the table, or refuse to drop a budget record at the cap."""
        if chat not in self.sessions and len(self.sessions) >= MAX_SESSIONS:
            raise StateError(
                f"session table full ({MAX_SESSIONS}): refusing to track {chat!r}; "
                "an eviction would refund a session budget"
            )
        return dict(self.sessions)

    def spend(self, chat: str, now: float) -> State:
        sessions = self._writable_sessions(chat)
        session = sessions.get(chat, Session())
        sessions[chat] = replace(session, sends=session.sends + 1, last_send=now)
        # The first send also starts the window, so a spent count never exists
        # without a window start to measure it against.
        started = self.hour_started if self.hour_started != 0.0 else now
        return replace(
            self,
            hour_started=started,
            hour_sends=self.hour_sends + 1,
            sessions=sessions,
            updated_at=now,
        )

    def stall(self, chat: str, now: float, limit: int) -> State:
        """Record a no-answer idle. At the limit, the session parks."""
        sessions = self._writable_sessions(chat)
        session = sessions.get(chat, Session())
        stalls = session.stalls + 1
        parked = stalls >= limit
        sessions[chat] = replace(
            session,
            stalls=stalls,
            parked=parked,
            parked_reason="stalled: no answer after repeated resumes"
            if parked
            else session.parked_reason,
        )
        return replace(self, sessions=sessions, updated_at=now)

    def park_session(self, chat: str, reason: str, now: float) -> State:
        sessions = self._writable_sessions(chat)
        session = sessions.get(chat, Session())
        sessions[chat] = replace(session, parked=True, parked_reason=reason)
        return replace(self, sessions=sessions, updated_at=now)

    def transition(self, phase: str, now: float, note: str | None = None) -> State:
        if phase not in PHASES:
            raise IllegalTransition(f"unknown phase: {phase!r}")
        if self.phase not in TRANSITIONS:
            # A hand-built State can carry a phase the table does not know.
            # Report that as an illegal transition, not a KeyError.
            raise IllegalTransition(f"unknown current phase: {self.phase!r}")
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
        missing = [key for key in REQUIRED_FIELDS if key not in raw]
        if missing:
            raise StateError(f"incomplete ledger: missing {', '.join(missing)}")
        version = raw["version"]
        if type(version) is not int or version != SCHEMA_VERSION:
            raise StateError(f"unsupported state version: {version!r}")
        phase = raw["phase"]
        if not isinstance(phase, str) or phase not in PHASES:
            raise StateError(f"phase: expected one of {', '.join(PHASES)}")
        route = _optional_text(raw, "route")
        exit_ip = _optional_text(raw, "exit_ip")

        sessions_raw = raw["sessions"]
        if not isinstance(sessions_raw, dict):
            raise StateError("sessions: expected an object")
        sessions: dict[str, Session] = {}
        for chat, item in sessions_raw.items():
            if not isinstance(chat, str) or not isinstance(item, dict):
                raise StateError("sessions: every entry needs a string key and an object value")
            parked = item.get("parked", False)
            if type(parked) is not bool:
                raise StateError(f"sessions.{chat}.parked: expected bool")
            for required in ("sends", "stalls"):
                if required not in item:
                    raise StateError(f"sessions.{chat}: missing {required}")
            sessions[chat] = Session(
                sends=_count(item, "sends"),
                stalls=_count(item, "stalls"),
                parked=parked,
                parked_reason=_optional_text(item, "parked_reason"),
                last_send=_optional_number(item, "last_send"),
            )
        if len(sessions) > MAX_SESSIONS:
            raise StateError(
                f"sessions: {len(sessions)} entries exceed the {MAX_SESSIONS} cap; "
                "refusing to drop budget records"
            )

        rotations_raw = raw["rotations"]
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
            sessions=sessions,
            rotations=tuple(rotations),
            note=_optional_text(raw, "note"),
            updated_at=_number(raw, "updated_at"),
        )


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
        self._write(state)
        return LoadResult(state, (), False)

    def commit(self, state: State) -> None:
        """Persist a state this module produced, and only along the graph.

        There is no public write of an arbitrary State. A phase change must be
        legal from the phase on disk, and a corrupt or unreadable ledger is
        never overwritten. Counters may only grow: the hourly window may move
        forward only as `State.window_at` allows, and a parked session cannot be
        un-parked by a write.

        One writer per path. Two processes committing to the same ledger will
        lose each other's writes; T10 enforces the single daemon instance.
        """
        if state.phase not in PHASES:
            raise IllegalTransition(f"unknown phase: {state.phase!r}")
        current = self.load(preserve_corrupt=False)
        if current.issues:
            raise StateError(
                "refusing to write over a corrupt ledger: " + "; ".join(current.issues)
            )
        previous = current.state.phase
        if previous not in TRANSITIONS:
            raise IllegalTransition(f"unknown current phase: {previous!r}")
        if state.phase != previous and state.phase not in TRANSITIONS[previous]:
            raise IllegalTransition(f"{previous} -> {state.phase} is not a legal transition")
        if current.fresh and state.phase not in ("idle", "parked"):
            raise IllegalTransition(f"first write must be idle or parked, not {state.phase!r}")
        self._check_no_refund(current.state, state)
        self._write(state)

    @staticmethod
    def _check_no_refund(previous: State, new: State) -> None:
        """A write may not give a spent allowance back.

        The operations above only add to counters. Refusing decreases keeps a
        hand-built State from laundering a budget through `commit`.
        """
        StateStore._check_hour_window(previous, new)
        if len(new.sessions) > MAX_SESSIONS:
            raise StateError(
                f"sessions: {len(new.sessions)} entries exceed the {MAX_SESSIONS} cap; "
                "refusing to drop budget records"
            )
        for chat, old in previous.sessions.items():
            session = new.sessions.get(chat)
            if session is None:
                raise StateError(f"sessions.{chat}: a tracked budget record cannot be dropped")
            if session.sends < old.sends or session.stalls < old.stalls:
                raise StateError(f"sessions.{chat}: counters cannot go down")
            if old.parked and not session.parked:
                # Un-parking needs a recovery operation that re-checks the
                # route. A plain write would skip that proof.
                raise StateError(
                    f"sessions.{chat}: a parked session cannot be un-parked by commit"
                )

    @staticmethod
    def _check_hour_window(previous: State, new: State) -> None:
        """A claimed window must match the rollover policy for its start time.

        The claimed `hour_started` is the only time a caller supplies here, so
        it is checked as the moment of rollover against the persisted window.
        A decrease is always refused: a clock that goes back cannot refund. A
        move inside the hour is refused outright, so shifting `hour_started` by
        a second cannot reset a count. A move within the slack of the hour
        resets, and a larger jump keeps the spent count.
        """
        if new.hour_started < previous.hour_started:
            raise StateError(
                f"hour_started cannot go backwards "
                f"({previous.hour_started} -> {new.hour_started})"
            )
        started, sends = previous.window_at(new.hour_started)
        if started != new.hour_started:
            raise StateError(
                f"hour_started {previous.hour_started} -> {new.hour_started} is not a legal "
                f"rollover; the window starts only after {HOUR_S:.0f}s"
            )
        if new.hour_sends < sends:
            raise StateError(
                f"hour_sends cannot go down across a window change "
                f"({previous.hour_sends} -> {new.hour_sends})"
            )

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
        """Move the unreadable ledger to a name no other move can reuse.

        The name is reserved with O_EXCL first, so two corruptions in the same
        second cannot overwrite each other's evidence.
        """
        counter = 0
        while True:
            suffix = ".corrupt" if counter == 0 else f".corrupt.{counter}"
            target = self.path.with_name(self.path.name + suffix)
            try:
                fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                counter += 1
                continue
            except OSError:
                return None
            os.close(fd)
            try:
                os.replace(self.path, target)
            except OSError:
                try:
                    target.unlink()
                except OSError:
                    # The empty reservation is ours; leaving it is harmless.
                    pass
                return None
            return target

    def _write(self, state: State) -> None:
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

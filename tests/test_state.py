import json
import math
import stat
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bench_switchback.state import (
    CLOCK_JUMP_SLACK_S,
    HOUR_S,
    MAX_ROTATIONS,
    MAX_SESSIONS,
    PHASES,
    TRANSITIONS,
    IllegalTransition,
    Rotation,
    Session,
    State,
    StateError,
    StateStore,
)


class TransitionTest(unittest.TestCase):
    def test_every_legal_transition_is_accepted(self):
        for source, targets in TRANSITIONS.items():
            for target in targets:
                with self.subTest(source=source, target=target):
                    state = State(phase=source).transition(target, 1.0)
                    self.assertEqual(state.phase, target)

    def test_unknown_target_rejected(self):
        with self.assertRaises(IllegalTransition):
            State().transition("teleporting", 1.0)

    def test_illegal_transitions_rejected(self):
        cases = [
            ("idle", "resuming"),
            ("idle", "idle"),
            ("parked", "resuming"),
            ("parked", "rotating"),
            ("failed", "idle"),
            ("failed", "resuming"),
            ("resuming", "rotating"),
            ("rotating", "resuming"),
        ]
        for source, target in cases:
            with self.subTest(source=source, target=target):
                with self.assertRaises(IllegalTransition):
                    State(phase=source).transition(target, 1.0)

    def test_parked_cannot_reach_idle_rotating_or_resuming(self):
        parked = State(phase="parked")
        for target in ("idle", "rotating", "resuming"):
            with self.subTest(target=target):
                self.assertNotIn(target, TRANSITIONS["parked"])
                with self.assertRaises(IllegalTransition):
                    parked.transition(target, 1.0)

    def test_parked_restarts_through_route_check_only(self):
        parked = State(phase="parked")
        self.assertEqual(parked.transition("checking_route", 1.0).phase, "checking_route")
        self.assertEqual(parked.transition("failed", 1.0).phase, "failed")

    def test_failed_parks(self):
        self.assertEqual(State(phase="failed").transition("parked", 1.0).phase, "parked")

    def test_invalid_source_phase_raises_illegal_transition_not_keyerror(self):
        state = State(phase="teleporting")
        try:
            state.transition("idle", 1.0)
        except IllegalTransition as exc:
            self.assertIn("unknown current phase", str(exc))
        else:
            self.fail("expected IllegalTransition")

    def test_transition_records_note(self):
        state = State().transition("checking_route", 5.0, note="limit hit")
        self.assertEqual(state.note, "limit hit")
        self.assertEqual(state.updated_at, 5.0)

    def test_every_phase_has_a_transition_row(self):
        self.assertEqual(set(TRANSITIONS), set(PHASES))


class RoundTripTest(unittest.TestCase):
    def test_missing_file_is_fresh_idle(self):
        with tempfile.TemporaryDirectory() as tmp:
            loaded = StateStore(Path(tmp) / "state.json").load()
            self.assertTrue(loaded.fresh)
            self.assertEqual(loaded.issues, ())
            self.assertEqual(loaded.state.phase, "idle")

    def test_commit_and_load_preserve_every_field(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "state.json")
            now = time.time()
            state = State(
                phase="parked",
                route="tor",
                exit_ip="185.220.101.4",
                verified_at=now,
                hour_started=now - 60,
                hour_sends=3,
                sessions={
                    "chat-a": Session(
                        sends=2, stalls=1, parked=True, parked_reason="permission wait", last_send=now
                    )
                },
                rotations=(
                    Rotation(at=now, route="tor", exit_ip="185.220.101.4", verified=True, walled=False),
                ),
                note="testing",
                updated_at=now,
            )
            store.commit(state)
            loaded = store.load()
            self.assertEqual(loaded.issues, ())
            self.assertFalse(loaded.fresh)
            self.assertEqual(loaded.state, state)

    def test_commit_leaves_no_temp_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "state.json")
            store.commit(State(updated_at=time.time()))
            self.assertEqual([path.name for path in Path(tmp).iterdir()], ["state.json"])

    def test_committed_file_is_private(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            StateStore(path).commit(State(updated_at=time.time()))
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)


class CommitOwnershipTest(unittest.TestCase):
    def test_no_public_save_bypass(self):
        self.assertFalse(hasattr(StateStore, "save"))

    def test_illegal_transition_cannot_be_persisted(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "state.json")
            stored = State(phase="parked", hour_sends=2, updated_at=1.0)
            store.commit(stored)
            with self.assertRaises(IllegalTransition):
                store.commit(State(phase="resuming", hour_sends=99, updated_at=2.0))
            self.assertEqual(store.load().state, stored)

    def test_first_write_must_be_idle_or_parked(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "state.json")
            with self.assertRaises(IllegalTransition):
                store.commit(State(phase="rotating", updated_at=1.0))
            self.assertFalse(store.path.exists())

    def test_commit_refuses_unknown_phase(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "state.json")
            with self.assertRaises(IllegalTransition):
                store.commit(State(phase="teleporting", updated_at=1.0))

    def test_commit_cannot_lower_hourly_counters(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "state.json")
            store.commit(State(phase="idle", hour_started=10.0, hour_sends=40, updated_at=1.0))
            with self.assertRaises(StateError):
                store.commit(State(phase="idle", hour_started=10.0, hour_sends=0, updated_at=2.0))
            self.assertEqual(store.load().state.hour_sends, 40)

    def test_commit_cannot_drop_a_session_budget_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "state.json")
            store.commit(State(phase="idle", sessions={"a": Session(sends=40)}, updated_at=1.0))
            with self.assertRaises(StateError):
                store.commit(State(phase="idle", sessions={}, updated_at=2.0))
            self.assertIn("a", store.load().state.sessions)

    def test_commit_cannot_unpark_a_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "state.json")
            parked = State(
                phase="parked",
                sessions={"a": Session(sends=40, parked=True, parked_reason="permission wait")},
                updated_at=1.0,
            )
            store.commit(parked)
            with self.assertRaises(StateError):
                store.commit(
                    State(
                        phase="parked",
                        sessions={"a": Session(sends=40, parked=False)},
                        updated_at=2.0,
                    )
                )
            self.assertTrue(store.load().state.sessions["a"].parked)

    def test_commit_keeps_a_parked_session_record_intact(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "state.json")
            parked = State(
                phase="parked",
                sessions={"a": Session(sends=4, parked=True, parked_reason="permission wait")},
                updated_at=1.0,
            )
            store.commit(parked)
            with self.assertRaises(StateError):
                store.commit(State(phase="parked", sessions={"a": Session(parked=True)}, updated_at=2.0))
            self.assertEqual(store.load().state.sessions["a"].sends, 4)

    def test_commit_refuses_a_hand_built_state_over_the_session_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "state.json")
            sessions = {f"chat-{index}": Session() for index in range(MAX_SESSIONS + 1)}
            with self.assertRaises(StateError):
                store.commit(State(phase="idle", sessions=sessions, updated_at=1.0))
            self.assertFalse(store.path.exists())

    def test_commit_accepts_a_state_at_the_session_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "state.json")
            sessions = {f"chat-{index}": Session() for index in range(MAX_SESSIONS)}
            store.commit(State(phase="idle", sessions=sessions, updated_at=1.0))
            self.assertEqual(len(store.load().state.sessions), MAX_SESSIONS)

    def test_commit_refuses_to_overwrite_a_corrupt_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text("{broken", encoding="utf-8")
            store = StateStore(path)
            with self.assertRaises(StateError):
                store.commit(State(phase="parked", updated_at=1.0))
            self.assertEqual(path.read_text(encoding="utf-8"), "{broken")


class CommitWindowTest(unittest.TestCase):
    """The rollover policy is enforced on the persisted write, not only in tick."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = StateStore(Path(self.tmp.name) / "state.json")

    def commit_window(self, started, sends, at):
        self.store.commit(
            State(phase="idle", hour_started=started, hour_sends=sends, updated_at=at)
        )

    def test_rollover_through_tick_then_commit_resets(self):
        self.commit_window(1000.0, 12, 1.0)
        ticked = self.store.load().state.tick(1000.0 + HOUR_S)
        self.store.commit(ticked)
        loaded = self.store.load().state
        self.assertEqual(loaded.hour_started, 1000.0 + HOUR_S)
        self.assertEqual(loaded.hour_sends, 0)

    def test_exactly_sixty_minutes_is_a_legal_rollover(self):
        self.commit_window(1000.0, 12, 1.0)
        self.commit_window(1000.0 + HOUR_S, 0, 2.0)
        loaded = self.store.load().state
        self.assertEqual(loaded.hour_started, 1000.0 + HOUR_S)
        self.assertEqual(loaded.hour_sends, 0)

    def test_sixty_five_minutes_is_a_legal_rollover(self):
        self.commit_window(1000.0, 12, 1.0)
        self.commit_window(1000.0 + HOUR_S + CLOCK_JUMP_SLACK_S, 0, 2.0)
        self.assertEqual(self.store.load().state.hour_sends, 0)

    def test_one_second_past_the_slack_keeps_the_spent_count(self):
        self.commit_window(1000.0, 12, 1.0)
        start = 1000.0 + HOUR_S + CLOCK_JUMP_SLACK_S + 1.0
        with self.assertRaises(StateError):
            self.commit_window(start, 0, 2.0)
        self.assertEqual(self.store.load().state.hour_sends, 12)
        self.commit_window(start, 12, 3.0)
        loaded = self.store.load().state
        self.assertEqual(loaded.hour_started, start)
        self.assertEqual(loaded.hour_sends, 12)

    def test_early_rollover_is_refused(self):
        self.commit_window(1000.0, 12, 1.0)
        with self.assertRaises(StateError):
            self.commit_window(1000.0 + HOUR_S - 1.0, 0, 2.0)
        self.assertEqual(self.store.load().state.hour_started, 1000.0)

    def test_forward_jump_keeps_the_spent_count(self):
        self.commit_window(1000.0, 12, 1.0)
        with self.assertRaises(StateError):
            self.commit_window(1000.0 + 5 * HOUR_S, 0, 2.0)
        self.assertEqual(self.store.load().state.hour_sends, 12)

    def test_backward_then_forward_jump_keeps_the_spent_count(self):
        self.commit_window(1000.0, 100, 1.0)
        back = self.store.load().state.tick(500.0)
        forward = back.tick(1000.0 + 5 * HOUR_S)
        with self.assertRaises(StateError):
            self.store.commit(
                State(phase="idle", hour_started=forward.hour_started, hour_sends=0, updated_at=2.0)
            )
        self.store.commit(forward)
        self.assertEqual(self.store.load().state.hour_sends, 100)

    def test_one_second_move_cannot_reset_the_hour(self):
        self.commit_window(1000.0, 100, 1.0)
        with self.assertRaises(StateError):
            self.commit_window(1001.0, 0, 2.0)
        loaded = self.store.load().state
        self.assertEqual(loaded.hour_started, 1000.0)
        self.assertEqual(loaded.hour_sends, 100)

    def test_backward_window_movement_is_refused(self):
        self.commit_window(1000.0, 100, 1.0)
        with self.assertRaises(StateError):
            self.commit_window(900.0, 0, 2.0)
        self.assertEqual(self.store.load().state.hour_started, 1000.0)

    def test_first_run_window_initializes_cleanly(self):
        self.commit_window(0.0, 0, 1.0)
        self.commit_window(1000.0, 0, 2.0)
        loaded = self.store.load().state
        self.assertEqual(loaded.hour_started, 1000.0)
        self.assertEqual(loaded.hour_sends, 0)

    def test_uninitialized_window_cannot_refund_recorded_sends(self):
        self.commit_window(0.0, 100, 1.0)
        with self.assertRaises(StateError):
            self.commit_window(1000.0, 0, 2.0)
        loaded = self.store.load().state
        self.assertEqual(loaded.hour_started, 0.0)
        self.assertEqual(loaded.hour_sends, 100)

    def test_starting_an_uninitialized_window_keeps_recorded_sends(self):
        self.commit_window(0.0, 100, 1.0)
        self.commit_window(1000.0, 100, 2.0)
        loaded = self.store.load().state
        self.assertEqual(loaded.hour_started, 1000.0)
        self.assertEqual(loaded.hour_sends, 100)

    def test_rollover_plus_a_send_in_the_new_window_is_accepted(self):
        self.commit_window(1000.0, 12, 1.0)
        self.commit_window(1000.0 + HOUR_S, 1, 2.0)
        self.assertEqual(self.store.load().state.hour_sends, 1)


class AtomicWriteTest(unittest.TestCase):
    def test_interrupted_write_leaves_previous_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "state.json")
            old = State(phase="idle", hour_sends=2, updated_at=1.0)
            store.commit(old)
            with mock.patch("bench_switchback.state.os.replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    store.commit(State(phase="parked", hour_sends=99, updated_at=2.0))
            loaded = store.load()
            self.assertEqual(loaded.state, old)
            self.assertEqual([path.name for path in Path(tmp).iterdir()], ["state.json"])

    def test_leftover_truncated_temp_file_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "state.json")
            real = State(phase="parked", hour_sends=2, updated_at=1.0)
            store.commit(real)
            (Path(tmp) / ".state-dead.tmp").write_text('{"version": 1, "phase": "rot', encoding="utf-8")
            loaded = store.load()
            self.assertEqual(loaded.state, real)
            self.assertEqual(loaded.issues, ())

    def test_directory_fsync_failure_raises_and_leaves_the_new_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "state.json")
            real_fsync = __import__("os").fsync

            def fail_for_directory(fd):
                if stat.S_ISDIR(__import__("os").fstat(fd).st_mode):
                    raise OSError("directory fsync failed")
                return real_fsync(fd)

            new = State(phase="idle", hour_sends=3, updated_at=2.0)
            with mock.patch("bench_switchback.state.os.fsync", side_effect=fail_for_directory):
                with self.assertRaises(OSError):
                    store.commit(new)
            # The rename already happened; durability is unknown, not rolled back.
            self.assertEqual(store.load().state, new)


class StartupTest(unittest.TestCase):
    def test_first_run_stays_idle(self):
        with tempfile.TemporaryDirectory() as tmp:
            loaded = StateStore(Path(tmp) / "state.json").startup()
            self.assertTrue(loaded.fresh)
            self.assertEqual(loaded.state.phase, "idle")

    def test_restart_lands_parked_with_exit_cleared(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text(
                json.dumps(
                    State(
                        phase="resuming",
                        route="warp-userspace",
                        exit_ip="2a09:bac5::1",
                        verified_at=10.0,
                        hour_sends=4,
                        updated_at=10.0,
                    ).to_dict()
                ),
                encoding="utf-8",
            )
            store = StateStore(path)
            loaded = store.startup()
            self.assertEqual(loaded.state.phase, "parked")
            self.assertIsNone(loaded.state.exit_ip)
            self.assertIsNone(loaded.state.verified_at)
            self.assertEqual(loaded.state.hour_sends, 4)
            self.assertEqual(store.load().state.phase, "parked")

    def test_already_parked_is_left_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "state.json")
            store.commit(State(phase="parked", note="operator park", updated_at=5.0))
            loaded = store.startup()
            self.assertEqual(loaded.state.phase, "parked")
            self.assertEqual(loaded.state.note, "operator park")


class CorruptStateTest(unittest.TestCase):
    def test_bad_json_parks_and_keeps_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text("{not json", encoding="utf-8")
            loaded = StateStore(path).load()
            self.assertEqual(loaded.state.phase, "parked")
            self.assertTrue(loaded.issues)
            self.assertTrue((Path(tmp) / "state.json.corrupt").exists())
            self.assertFalse(path.exists())

    def test_unknown_version_parks(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            payload = State(updated_at=1.0).to_dict()
            payload["version"] = 99
            path.write_text(json.dumps(payload), encoding="utf-8")
            loaded = StateStore(path).load()
            self.assertEqual(loaded.state.phase, "parked")
            self.assertTrue(any("unsupported" in issue for issue in loaded.issues))

    def test_bool_version_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            payload = State(updated_at=1.0).to_dict()
            payload["version"] = True
            path.write_text(json.dumps(payload), encoding="utf-8")
            loaded = StateStore(path).load()
            self.assertEqual(loaded.state.phase, "parked")
            self.assertTrue(any("unsupported" in issue for issue in loaded.issues))

    def test_missing_sessions_is_incomplete_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            payload = State(updated_at=1.0).to_dict()
            del payload["sessions"]
            path.write_text(json.dumps(payload), encoding="utf-8")
            loaded = StateStore(path).load()
            self.assertEqual(loaded.state.phase, "parked")
            self.assertTrue(any("incomplete ledger" in issue for issue in loaded.issues))
            self.assertTrue(any("sessions" in issue for issue in loaded.issues))

    def test_missing_rotations_is_incomplete_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            payload = State(updated_at=1.0).to_dict()
            del payload["rotations"]
            path.write_text(json.dumps(payload), encoding="utf-8")
            loaded = StateStore(path).load()
            self.assertEqual(loaded.state.phase, "parked")
            self.assertTrue(any("incomplete ledger" in issue for issue in loaded.issues))

    def test_bad_phase_parks(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            payload = State(updated_at=1.0).to_dict()
            payload["phase"] = "teleporting"
            path.write_text(json.dumps(payload), encoding="utf-8")
            loaded = StateStore(path).load()
            self.assertEqual(loaded.state.phase, "parked")
            self.assertTrue(any("phase" in issue for issue in loaded.issues))

    def test_missing_field_parks(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            payload = State(updated_at=1.0).to_dict()
            del payload["hour_sends"]
            path.write_text(json.dumps(payload), encoding="utf-8")
            loaded = StateStore(path).load()
            self.assertEqual(loaded.state.phase, "parked")
            self.assertTrue(any("hour_sends" in issue for issue in loaded.issues))

    def test_negative_counters_rejected(self):
        for field, mutate in (
            ("hour_sends", lambda payload: payload.__setitem__("hour_sends", -1)),
            (
                "session sends",
                lambda payload: payload.__setitem__(
                    "sessions", {"chat": {"sends": -1, "stalls": 0, "parked": False}}
                ),
            ),
        ):
            with self.subTest(field=field):
                payload = State(updated_at=1.0).to_dict()
                mutate(payload)
                with self.assertRaises(StateError):
                    State.from_dict(payload)

    def test_non_finite_timestamps_rejected(self):
        for field in ("updated_at", "hour_started"):
            for bad in (math.nan, math.inf, -math.inf):
                with self.subTest(field=field, value=bad):
                    payload = State(updated_at=1.0).to_dict()
                    payload[field] = bad
                    with self.assertRaises(StateError):
                        State.from_dict(payload)

    def test_corrupt_file_names_never_collide(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            first = Path(tmp) / "state.json.corrupt"
            second = Path(tmp) / "state.json.corrupt.1"
            path.write_text("{first", encoding="utf-8")
            StateStore(path).load()
            path.write_text("{second", encoding="utf-8")
            StateStore(path).load()
            self.assertEqual(first.read_text(encoding="utf-8"), "{first")
            self.assertEqual(second.read_text(encoding="utf-8"), "{second")

    def test_doctor_read_does_not_move_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text("{broken", encoding="utf-8")
            loaded = StateStore(path).load(preserve_corrupt=False)
            self.assertTrue(loaded.issues)
            self.assertTrue(path.exists())

    def test_recover_parks_and_clears_exit(self):
        state = State(phase="idle", route="warp-userspace", exit_ip="2a09:bac5::1", verified_at=5.0)
        recovered = state.recover(10.0)
        self.assertEqual(recovered.phase, "parked")
        self.assertIsNone(recovered.exit_ip)
        self.assertIsNone(recovered.verified_at)
        self.assertEqual(recovered.route, "warp-userspace")


class BudgetTest(unittest.TestCase):
    def test_spend_counts_session_and_hour(self):
        now = 1000.0
        state = State(hour_started=now).spend("chat", now)
        self.assertEqual(state.hour_sends, 1)
        self.assertEqual(state.sessions["chat"].sends, 1)
        self.assertEqual(state.sessions["chat"].last_send, now)

    def test_hour_window_rolls(self):
        now = 1000.0
        state = State(hour_started=now - HOUR_S, hour_sends=7)
        rolled = state.tick(now)
        self.assertEqual(rolled.hour_sends, 0)
        self.assertEqual(rolled.hour_started, now)

    def test_normal_rollover_with_small_slack_resets(self):
        now = 1000.0
        state = State(hour_started=now - HOUR_S - CLOCK_JUMP_SLACK_S, hour_sends=7)
        self.assertEqual(state.tick(now).hour_sends, 0)

    def test_clock_going_back_keeps_window(self):
        state = State(hour_started=1000.0, hour_sends=7)
        ticked = state.tick(500.0)
        self.assertEqual(ticked.hour_sends, 7)
        self.assertEqual(ticked.hour_started, 1000.0)

    def test_forward_clock_jump_does_not_refund_hourly_allowance(self):
        start = 1000.0
        state = State(hour_started=start, hour_sends=100)
        jumped = state.tick(start + 5 * HOUR_S)
        self.assertEqual(jumped.hour_sends, 100)
        self.assertEqual(jumped.hour_started, start + 5 * HOUR_S)
        self.assertIsNotNone(jumped.can_send("chat", 40, 100))

    def test_backward_then_forward_jump_does_not_refund(self):
        start = 1000.0
        state = State(hour_started=start, hour_sends=100)
        back = state.tick(start - 500)
        forward = back.tick(start + 2 * HOUR_S)
        self.assertEqual(forward.hour_sends, 100)
        self.assertIsNotNone(forward.can_send("chat", 40, 100))

    def test_jump_block_is_bounded_to_one_window(self):
        start = 1000.0
        jumped_at = start + 5 * HOUR_S
        state = State(hour_started=start, hour_sends=100).tick(jumped_at)
        later = state.tick(jumped_at + HOUR_S)
        self.assertEqual(later.hour_sends, 0)

    def test_first_spend_initializes_the_window(self):
        state = State().spend("chat", 1000.0)
        self.assertEqual(state.hour_started, 1000.0)
        self.assertEqual(state.hour_sends, 1)

    def test_tick_on_uninitialized_window_keeps_recorded_sends(self):
        ticked = State(hour_started=0.0, hour_sends=100).tick(1000.0)
        self.assertEqual(ticked.hour_started, 1000.0)
        self.assertEqual(ticked.hour_sends, 100)

    def test_hourly_budget_refuses(self):
        state = State(hour_started=1.0, hour_sends=100)
        self.assertIsNotNone(state.can_send("chat", 40, 100))

    def test_session_budget_refuses(self):
        state = State(hour_started=1.0, sessions={"chat": Session(sends=40)})
        self.assertIsNotNone(state.can_send("chat", 40, 100))

    def test_parked_session_refuses(self):
        state = State(sessions={"chat": Session(parked=True, parked_reason="permission wait")})
        reason = state.can_send("chat", 40, 100)
        self.assertIn("parked", reason)

    def test_stall_limit_parks(self):
        now = 10.0
        state = State()
        for _ in range(3):
            state = state.stall("chat", now, limit=3)
        self.assertTrue(state.sessions["chat"].parked)
        self.assertEqual(state.sessions["chat"].stalls, 3)

    def test_session_cap_refuses_new_tracking_without_eviction(self):
        start = State()
        with mock.patch("bench_switchback.state.MAX_SESSIONS", 2):
            state = start.spend("a", 1.0).spend("b", 2.0)
            with self.assertRaises(StateError):
                state.spend("c", 3.0)
        self.assertEqual(set(state.sessions), {"a", "b"})
        self.assertEqual(state.hour_sends, 2)

    def test_session_cap_does_not_refund_spent_budget(self):
        state = State(sessions={"a": Session(sends=40)})
        with mock.patch("bench_switchback.state.MAX_SESSIONS", 1):
            with self.assertRaises(StateError):
                state.spend("b", 1.0)
        self.assertIsNotNone(state.can_send("a", 40, 100))

    def test_ledger_over_session_cap_is_rejected_on_load(self):
        payload = State(updated_at=1.0).to_dict()
        payload["sessions"] = {
            name: {"sends": 1, "stalls": 0, "parked": False} for name in ("a", "b", "c")
        }
        with mock.patch("bench_switchback.state.MAX_SESSIONS", 2):
            with self.assertRaises(StateError):
                State.from_dict(payload)


class RotationTest(unittest.TestCase):
    def test_rotation_is_capped(self):
        now = 1.0
        state = State()
        for index in range(MAX_ROTATIONS + 5):
            state = state.with_rotation(
                Rotation(at=now + index, route="tor", exit_ip=f"10.0.0.{index}", verified=True, walled=False),
                now + index,
            )
        self.assertEqual(len(state.rotations), MAX_ROTATIONS)

    def test_unverified_rotation_does_not_set_exit(self):
        state = State().with_rotation(
            Rotation(at=1.0, route="pool", exit_ip="10.0.0.1", verified=False, walled=False), 1.0
        )
        self.assertIsNone(state.exit_ip)
        self.assertEqual(state.route, "pool")

    def test_verified_rotation_sets_exit(self):
        state = State().with_rotation(
            Rotation(at=1.0, route="tor", exit_ip="10.0.0.1", verified=True, walled=False), 1.0
        )
        self.assertEqual(state.exit_ip, "10.0.0.1")
        self.assertEqual(state.verified_at, 1.0)


class ValidationTest(unittest.TestCase):
    def test_session_parked_must_be_bool(self):
        payload = State(updated_at=1.0).to_dict()
        payload["sessions"]["chat"] = {
            "sends": 1,
            "stalls": 0,
            "parked": "yes",
            "parked_reason": None,
            "last_send": None,
        }
        with self.assertRaises(StateError):
            State.from_dict(payload)

    def test_rotation_verified_must_be_bool(self):
        payload = State(updated_at=1.0).to_dict()
        payload["rotations"] = [
            {"at": 1.0, "route": "tor", "exit_ip": None, "verified": 1, "walled": False}
        ]
        with self.assertRaises(StateError):
            State.from_dict(payload)


if __name__ == "__main__":
    unittest.main()

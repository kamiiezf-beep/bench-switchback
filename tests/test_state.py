import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bench_switchback.state import (
    HOUR_S,
    MAX_ROTATIONS,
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

    def test_transition_records_note(self):
        state = State().transition("checking_route", 5.0, note="limit hit")
        self.assertEqual(state.note, "limit hit")
        self.assertEqual(state.updated_at, 5.0)

    def test_every_phase_has_a_transition_row(self):
        self.assertEqual(set(TRANSITIONS), set(PHASES))

    def test_parked_restarts_through_route_check_only(self):
        state = State(phase="parked")
        self.assertTrue(state.transition("checking_route", 1.0))
        with self.assertRaises(IllegalTransition):
            state.transition("resuming", 1.0)


class RoundTripTest(unittest.TestCase):
    def test_missing_file_is_fresh_idle(self):
        with tempfile.TemporaryDirectory() as tmp:
            loaded = StateStore(Path(tmp) / "state.json").load()
            self.assertTrue(loaded.fresh)
            self.assertEqual(loaded.issues, ())
            self.assertEqual(loaded.state.phase, "idle")

    def test_save_and_load_preserve_every_field(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "state.json")
            now = time.time()
            state = State(
                phase="verifying_service",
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
            store.save(state)
            loaded = store.load()
            self.assertEqual(loaded.issues, ())
            self.assertFalse(loaded.fresh)
            self.assertEqual(loaded.state, state)

    def test_save_leaves_no_temp_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "state.json")
            store.save(State(updated_at=time.time()))
            self.assertEqual([path.name for path in Path(tmp).iterdir()], ["state.json"])

    def test_saved_file_is_private(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            StateStore(path).save(State(updated_at=time.time()))
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)


class AtomicWriteTest(unittest.TestCase):
    def test_interrupted_write_leaves_previous_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "state.json")
            old = State(phase="parked", hour_sends=2, updated_at=1.0)
            store.save(old)
            with mock.patch("bench_switchback.state.os.replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    store.save(State(phase="idle", hour_sends=99, updated_at=2.0))
            loaded = store.load()
            self.assertEqual(loaded.state, old)
            self.assertEqual([path.name for path in Path(tmp).iterdir()], ["state.json"])

    def test_leftover_temp_file_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "state.json")
            real = State(phase="parked", hour_sends=2, updated_at=1.0)
            store.save(real)
            stale = State(phase="idle", hour_sends=99, updated_at=2.0)
            (Path(tmp) / ".state-dead.tmp").write_text(
                json.dumps(stale.to_dict()), encoding="utf-8"
            )
            loaded = store.load()
            self.assertEqual(loaded.state, real)


class StartupTest(unittest.TestCase):
    def test_first_run_stays_idle(self):
        with tempfile.TemporaryDirectory() as tmp:
            loaded = StateStore(Path(tmp) / "state.json").startup()
            self.assertTrue(loaded.fresh)
            self.assertEqual(loaded.state.phase, "idle")

    def test_restart_lands_parked_with_exit_cleared(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "state.json")
            store.save(
                State(
                    phase="resuming",
                    route="warp-userspace",
                    exit_ip="2a09:bac5::1",
                    verified_at=10.0,
                    hour_sends=4,
                    updated_at=10.0,
                )
            )
            loaded = store.startup()
            self.assertEqual(loaded.state.phase, "parked")
            self.assertIsNone(loaded.state.exit_ip)
            self.assertIsNone(loaded.state.verified_at)
            self.assertEqual(loaded.state.hour_sends, 4)
            self.assertEqual(store.load().state.phase, "parked")

    def test_already_parked_is_left_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "state.json")
            store.save(State(phase="parked", note="operator park", updated_at=5.0))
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
            path.write_text(json.dumps({"version": 99}), encoding="utf-8")
            loaded = StateStore(path).load()
            self.assertEqual(loaded.state.phase, "parked")
            self.assertTrue(any("unsupported" in issue for issue in loaded.issues))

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

    def test_clock_going_back_keeps_window(self):
        state = State(hour_started=1000.0, hour_sends=7)
        ticked = state.tick(500.0)
        self.assertEqual(ticked.hour_sends, 7)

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

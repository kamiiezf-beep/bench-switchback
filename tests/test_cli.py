import contextlib
import io
import os
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bench_switchback import cli
from bench_switchback.config import default_config_path
from bench_switchback.doctor import (
    FAIL,
    PASS,
    UNKNOWN,
    Environment,
    format_check,
    run_checks,
)


def good_environment(**overrides) -> Environment:
    values = dict(
        macos_version="12.7.6",
        architecture="x86_64",
        python_version="3.12.7",
        config_issues=(),
        state_writable=True,
        state_issues=(),
        binaries={
            "wgcf": "/usr/local/bin/wgcf",
            "wireproxy": "/usr/local/bin/wireproxy",
            "tor": "/usr/local/bin/tor",
        },
        binaries_runnable={"wgcf": True, "wireproxy": True, "tor": True},
        proxy_port_free=True,
        tor_control_reachable=True,
        client_log=Path("/tmp/opencode.log"),
        client_log_exists=True,
        kill_switch=Path("/tmp/away.off"),
        kill_switch_engaged=False,
        lockout_enabled=False,
        guard_pattern_configured=True,
        route="warp-userspace",
    )
    values.update(overrides)
    return Environment(**values)


class DoctorChecksTest(unittest.TestCase):
    def test_no_failures_on_a_healthy_machine(self):
        results = run_checks(good_environment())
        self.assertNotIn(FAIL, [result.status for result in results])
        statuses = [result.status for result in results]
        self.assertEqual(statuses.count(UNKNOWN), 2)
        for result in results:
            self.assertRegex(format_check(result), r"^(PASS|FAIL|UNKNOWN) [^:]+: .+$")

    def test_unbuilt_parts_report_unknown_never_pass(self):
        results = run_checks(good_environment())
        by_name = {result.name: result for result in results}
        self.assertEqual(by_name["egress"].status, UNKNOWN)
        self.assertEqual(by_name["process memory"].status, UNKNOWN)
        self.assertIn("T03", by_name["egress"].detail)
        self.assertIn("T14", by_name["process memory"].detail)

    def test_missing_binary_fails_one_line_only(self):
        results = run_checks(good_environment(binaries={"wgcf": None, "wireproxy": "/x", "tor": "/y"}))
        failed = [result for result in results if result.status == FAIL]
        self.assertEqual([result.name for result in failed], ["wgcf"])
        self.assertEqual(failed[0].detail, "not found on PATH")

    def test_binary_found_but_not_executable_fails(self):
        results = run_checks(
            good_environment(binaries_runnable={"wgcf": False, "wireproxy": True, "tor": True})
        )
        by_name = {result.name: result for result in results}
        self.assertEqual(by_name["wgcf"].status, FAIL)
        self.assertIn("found but not executable", by_name["wgcf"].detail)

    def test_tor_check_claims_only_a_tcp_listener(self):
        results = run_checks(good_environment())
        by_name = {result.name: result for result in results}
        tor = by_name["tor control listener"]
        self.assertEqual(tor.status, PASS)
        self.assertIn("control protocol not verified", tor.detail)

    def test_proxy_port_check_names_the_bind_test(self):
        results = run_checks(good_environment(proxy_port_free=False))
        by_name = {result.name: result for result in results}
        self.assertIn("bind failed", by_name["proxy port"].detail)

    def test_kill_switch_engaged_fails(self):
        results = run_checks(good_environment(kill_switch_engaged=True))
        failed = [result for result in results if result.status == FAIL]
        self.assertEqual([result.name for result in failed], ["kill switch"])

    def test_old_python_fails(self):
        results = run_checks(good_environment(python_version="3.10.13"))
        self.assertIn("python", [result.name for result in results if result.status == FAIL])

    def test_config_issue_fails(self):
        results = run_checks(good_environment(config_issues=("proxy.port: bad",)))
        self.assertIn("config", [result.name for result in results if result.status == FAIL])

    def test_guard_pattern_unset_is_unknown(self):
        results = run_checks(good_environment(guard_pattern_configured=False))
        by_name = {result.name: result for result in results}
        self.assertEqual(by_name["guard pattern"].status, UNKNOWN)

    def test_ledger_issue_fails(self):
        results = run_checks(good_environment(state_issues=("state corrupt: bad",)))
        self.assertIn("state", [result.name for result in results if result.status == FAIL])

    def test_every_check_has_a_name_and_detail(self):
        for result in run_checks(good_environment()):
            self.assertTrue(result.name)
            self.assertTrue(result.detail)
            self.assertIn(result.status, (PASS, FAIL, UNKNOWN))

    def test_doctor_exit_zero_when_nothing_failed(self):
        with mock.patch("bench_switchback.cli.probe_environment", return_value=good_environment()):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = cli.doctor()
        self.assertEqual(code, 0)
        self.assertIn("16 checks: 14 passed, 0 failed, 2 unknown", output.getvalue())
        self.assertIn("exit 0 means no FAIL", output.getvalue())
        self.assertIn("not verification", output.getvalue())

    def test_doctor_exit_one_on_failure(self):
        env = good_environment(kill_switch_engaged=True)
        with mock.patch("bench_switchback.cli.probe_environment", return_value=env):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = cli.doctor()
        self.assertEqual(code, 1)
        self.assertIn("FAIL kill switch:", output.getvalue())
        self.assertIn("exit 1: one or more checks FAILED", output.getvalue())


class ProbeTest(unittest.TestCase):
    def test_ipv6_loopback_uses_an_inet6_socket(self):
        from bench_switchback import doctor

        fake = mock.Mock()
        with mock.patch("bench_switchback.doctor.socket.socket", return_value=fake) as ctor:
            self.assertTrue(doctor._port_free("::1", 41987))
        ctor.assert_called_once_with(socket.AF_INET6, socket.SOCK_STREAM)

    def test_probe_reports_failure_when_no_socket_can_be_made(self):
        from bench_switchback import doctor

        with mock.patch("bench_switchback.doctor.socket.socket", side_effect=OSError("no ipv6")):
            self.assertFalse(doctor._port_free("::1", 41987))


class StatusTest(unittest.TestCase):
    def test_status_reads_state_and_reports_phase(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
            os.environ, {"BENCH_SWITCHBACK_HOME": tmp}
        ):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = cli.status()
        self.assertEqual(code, 0)
        self.assertIn("phase: idle", output.getvalue())
        self.assertIn("route: warp-userspace", output.getvalue())
        self.assertIn("updated: never", output.getvalue())

    def test_status_reports_corrupt_state_and_leaves_it_in_place(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
            os.environ, {"BENCH_SWITCHBACK_HOME": tmp}
        ):
            ledger = Path(tmp) / "state.json"
            ledger.write_text("{broken", encoding="utf-8")
            output, errors = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
                code = cli.status()
            self.assertTrue(ledger.exists(), "status must not move a corrupt ledger")
            self.assertFalse((Path(tmp) / "state.json.corrupt").exists())
        self.assertEqual(code, 1)
        self.assertIn("phase: parked", output.getvalue())
        self.assertIn("state corrupt", errors.getvalue())

    def test_status_reports_config_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "bad.toml"
            config.write_text("[proxy]\nport = 70000\n", encoding="utf-8")
            output, errors = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
                code = cli.status(config)
        self.assertEqual(code, 1)
        self.assertIn("proxy.port", errors.getvalue())


class ArgumentTest(unittest.TestCase):
    def test_unknown_command(self):
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            self.assertEqual(cli.main(["nope"]), 2)
        self.assertIn("unknown command: nope", errors.getvalue())

    def test_help(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(cli.main(["--help"]), 0)
        self.assertIn("usage:", output.getvalue())

    def test_config_without_value(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["--config"]), 2)

    def test_extra_argument(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["status", "extra"]), 2)

    def test_default_command_is_status(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
            os.environ, {"BENCH_SWITCHBACK_HOME": tmp}
        ):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main([]), 0)


class PathTest(unittest.TestCase):
    def test_config_file_name_follows_work_order(self):
        self.assertEqual(default_config_path().name, "bench-switchback.toml")


if __name__ == "__main__":
    unittest.main()

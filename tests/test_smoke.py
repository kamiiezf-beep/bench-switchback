import contextlib
import io
import re
import unittest
from pathlib import Path
from unittest import mock

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bench_switchback import cli
from bench_switchback.egress import UNREACHABLE, EgressFailure


class SmokeTest(unittest.TestCase):
    def test_doctor_prints_only_status_lines(self):
        output = io.StringIO()
        # The egress check fetches the network for real; the smoke test stubs it.
        with mock.patch(
            "bench_switchback.doctor.verify_exit",
            return_value=EgressFailure(UNREACHABLE, "stubbed for the smoke test", (), 0.0),
        ):
            with contextlib.redirect_stdout(output):
                code = cli.doctor()
        lines = output.getvalue().strip().splitlines()
        self.assertIn(code, (0, 1))
        summary = [line for line in lines if re.match(r"^\d+ checks: ", line)]
        self.assertEqual(len(summary), 1)
        self.assertRegex(summary[0], r"^\d+ checks: \d+ passed, \d+ failed, \d+ unknown$")
        check_lines = lines[: lines.index(summary[0])]
        self.assertTrue(check_lines)
        for line in check_lines:
            self.assertRegex(line, r"^(PASS|FAIL|UNKNOWN) [^:]+: .+$")
        self.assertRegex(lines[-1], r"^exit (0|1): ")

    def test_unknown_command_fails(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["nope"]), 2)


if __name__ == "__main__":
    unittest.main()

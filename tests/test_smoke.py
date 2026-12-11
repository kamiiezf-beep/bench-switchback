import contextlib
import io
import unittest
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bench_switchback import cli


class SmokeTest(unittest.TestCase):
    def test_doctor_prints_only_status_lines(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = cli.doctor()
        lines = output.getvalue().strip().splitlines()
        self.assertIn(code, (0, 1))
        check_lines = lines[:-1]
        self.assertTrue(check_lines)
        for line in check_lines:
            self.assertRegex(line, r"^(PASS|FAIL|UNKNOWN) [^:]+: .+$")
        self.assertRegex(lines[-1], r"^\d+ checks: \d+ passed, \d+ failed, \d+ unknown$")

    def test_unknown_command_fails(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["nope"]), 2)


if __name__ == "__main__":
    unittest.main()

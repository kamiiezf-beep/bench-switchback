import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from bench_switchback import cli


class SmokeTest(unittest.TestCase):
    def test_doctor_runs(self):
        self.assertEqual(cli.doctor(), 0)

    def test_status_runs(self):
        self.assertEqual(cli.status(), 0)

    def test_unknown_command_fails(self):
        self.assertEqual(cli.main(["nope"]), 2)


if __name__ == "__main__":
    unittest.main()

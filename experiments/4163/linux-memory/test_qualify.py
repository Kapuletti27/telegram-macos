import unittest

from qualify import BUDGET, PAYLOAD, verify


class QualificationTests(unittest.TestCase):
    def setUp(self):
        self.report = dict(valid=True, status=7, scope="/system.slice/trial.service",
                           affinity=[0, 1], kernel="test", scope_peak_bytes=PAYLOAD,
                           limits={"memory.max": str(BUDGET), "memory.high": "max",
                                   "memory.swap.max": "0"},
                           delta={"events": {"oom": 0, "oom_kill": 0}})

    def test_failure_status_and_controls(self):
        controls = verify(self.report, 7, "trial.service")
        self.assertEqual(controls[1], [0, 1])
        with self.assertRaisesRegex(ValueError, "status"):
            verify(self.report, 0, "trial.service")

    def test_invalid_scope_or_peak_rejected(self):
        for diff in ({"scope": "/other"}, {"valid": False}, {"scope_peak_bytes": None},
                     {"scope_peak_bytes": PAYLOAD - 1}):
            with self.subTest(diff=diff), self.assertRaises(ValueError):
                verify(self.report | diff, 7, "trial.service")

    def test_swap_or_oom_rejected(self):
        self.report["limits"]["memory.swap.max"] = "max"
        with self.assertRaisesRegex(ValueError, "limits"):
            verify(self.report, 7, "trial.service")
        self.report["limits"]["memory.swap.max"] = "0"
        self.report["delta"]["events"]["oom_kill"] = 1
        with self.assertRaisesRegex(ValueError, "OOM"):
            verify(self.report, 7, "trial.service")

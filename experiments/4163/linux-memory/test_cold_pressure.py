import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import cold_pressure as c


def raw(status=0, oom=False, high=5, full=1_000_000):
    return dict(valid=True, command=["build"], scope="/system.slice/unit.service",
                limits={"memory.max": str(c.MAX), "memory.high": str(c.HIGH),
                        "memory.swap.max": "0", "cpu.max": "max 100000"},
                affinity=[0, 1, 2, 3], kernel="test", status=status, wall_seconds=42,
                delta={"events": {"high": high, "max": 0, "oom": int(oom),
                                  "oom_kill": int(oom)},
                       "pressure_us": {"some": full, "full": full}},
                after={"swap_current": 0, "swap_peak": 0}, scope_peak_bytes=c.HIGH)


class PressureEvidenceTests(unittest.TestCase):
    def summarize(self, record, status=0):
        return c.result_summary(record, status, "unit.service", ["build"])

    def test_limit_without_pressure_is_not_pressure(self):
        self.assertFalse(self.summarize(raw(high=0))["pressure_reached"])
        self.assertFalse(self.summarize(raw(full=10))["pressure_reached"])
        self.assertTrue(self.summarize(raw())["pressure_reached"])

    def test_oom_is_failure(self):
        self.assertTrue(self.summarize(raw(status=-9, oom=True), 1)["oom"])
        with self.assertRaisesRegex(ValueError, "successful command"):
            self.summarize(raw(oom=True))

    def test_mismatched_policy_scope_status_or_missing_psi(self):
        for key, value in (("scope", "/other.service"), ("command", ["else"]),
                           ("valid", False), ("status", 1)):
            record = raw()
            record[key] = value
            with self.assertRaises(ValueError):
                self.summarize(record)
        for key, value in (("memory.high", "max"), ("memory.swap.max", "1"),
                           ("cpu.max", "10000 100000")):
            record = raw()
            record["limits"][key] = value
            with self.assertRaises(ValueError):
                self.summarize(record)
        record = raw()
        record["delta"]["pressure_us"] = None
        with self.assertRaisesRegex(ValueError, "PSI"):
            self.summarize(record)


class ColdTrials(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.helpers = self.root / "baseline/helpers"
        self.helpers.mkdir(parents=True)
        (self.helpers / "helper").write_bytes(b"native helper ready")
        self.scratch = self.root / "scratch"
        self.events = []
        muted = patch.object(c, "emit")
        muted.start()
        self.addCleanup(muted.stop)

    def fake(self, root, folder, label, cmd, env):
        count, phase = label.split("-")
        self.events.append(label)
        self.assertEqual(cmd[-2:], ["--jobs", count])
        self.assertEqual(c.helpers_digest(self.helpers),
                         c.helpers_digest(self.scratch / "helpers"))
        if phase == "cold":
            self.assertEqual([p.name for p in self.scratch.iterdir()], ["helpers"])
            program = self.scratch / "debug/Telegram"
            program.parent.mkdir()
            program.write_bytes(b"\x7fELF" + count.encode())
            program.chmod(0o755)
            (self.scratch / "last-build.json").write_text(json.dumps(
                dict(program=str(program), folders=["debug"], inputs="same",
                     outputs="proof-" + count)))
        return c.result_summary(raw(), 0, "unit.service", ["build"]), (
            "Linking Telegram" if phase == "cold" else c.HIT)

    def run_pair(self, runner=None):
        return c.compare(self.root, self.root, self.scratch, self.helpers, ["build"], {},
                         4, runner or self.fake)

    def test_fresh_same_path_and_controls(self):
        rows = self.run_pair()
        self.assertEqual(self.events, ["4-cold", "4-control", "2-cold", "2-control"])
        self.assertEqual([r["jobs"] for r in rows], [4, 2])
        self.assertTrue(all(r["pressure_reached"] for r in rows))
        self.assertEqual((self.helpers / "helper").read_bytes(), b"native helper ready")
        self.assertEqual((self.scratch / "debug/Telegram").read_bytes(), b"\x7fELF2")

    def test_first_oom_is_not_timing_success(self):
        def oom(*args):
            if args[2] == "4-cold":
                return c.result_summary(raw(-9, oom=True), 1, "unit.service", ["build"]), "killed"
            return self.fake(*args)
        rows = self.run_pair(oom)
        self.assertEqual([r["outcome"] for r in rows], ["oom", "built"])
        self.assertNotIn("control_seconds", rows[0])
        self.assertEqual(self.events, ["2-cold", "2-control"])

    def test_other_error_aborts_and_leaves_scratch(self):
        def broken(*args):
            return c.result_summary(raw(2), 1, "unit.service", ["build"]), "compile error"
        with self.assertRaisesRegex(ValueError, "non-OOM"):
            self.run_pair(broken)
        self.assertTrue(self.scratch.is_dir())

    def test_drift_is_rejected(self):
        def drift(*args):
            summary, log = self.fake(*args)
            if args[2] == "2-cold":
                summary["controls"] = ({}, [0, 1, 2, 3], "different")
            return summary, log
        with self.assertRaisesRegex(ValueError, "worker changed"):
            self.run_pair(drift)

    def test_input_change_is_rejected(self):
        def changed(*args):
            summary, log = self.fake(*args)
            if args[2] == "2-cold":
                path = self.scratch / "last-build.json"
                stamp = json.loads(path.read_text())
                stamp["inputs"] = "different"
                path.write_text(json.dumps(stamp))
            return summary, log
        with self.assertRaisesRegex(ValueError, "input fingerprints"):
            self.run_pair(changed)

    def test_control_must_be_cache_hit(self):
        def changed(*args):
            summary, log = self.fake(*args)
            if args[2].endswith("-control"):
                (self.scratch / "last-build.json").write_text("{}")
                return summary, "Linking Telegram"
            return summary, log
        with self.assertRaisesRegex(ValueError, "invalid no-change control"):
            self.run_pair(changed)

    def test_existing_scratch_is_never_removed(self):
        self.scratch.mkdir()
        important = self.scratch / "already-here"
        important.write_text("keep")
        with self.assertRaisesRegex(ValueError, "scratch already exists"):
            self.run_pair()
        self.assertEqual(important.read_text(), "keep")

    def test_helper_drift_is_rejected(self):
        def changed(*args):
            summary, log = self.fake(*args)
            (self.scratch / "helpers/helper").write_bytes(b"changed")
            return summary, log
        with self.assertRaisesRegex(ValueError, "helper bytes changed"):
            self.run_pair(changed)

    def test_timed_out_first_trial_still_runs_second_and_control(self):
        def expires(*args):
            if args[2] == "4-cold":
                r = raw(-9)
                r.update(timeout_seconds=c.COLD_SECONDS, timed_out=True,
                         wall_seconds=c.COLD_SECONDS + 1)
                return c.result_summary(r, 1, "unit.service", ["build"], c.COLD_SECONDS), ""
            return self.fake(*args)
        first, second = self.run_pair(expires)
        self.assertEqual(first["outcome"], "timeout")
        self.assertFalse(first["oom"])
        self.assertNotIn("control_seconds", first)
        self.assertEqual(second["outcome"], "built")
        self.assertEqual(self.events, ["2-cold", "2-control"])

    def test_timeout_with_stamp_aborts_before_scratch_reuse(self):
        def late(*args):
            r, log = self.fake(*args)
            r.update(status=-9, timed_out=True)
            return r, log
        with self.assertRaisesRegex(ValueError, "success stamp"):
            self.run_pair(late)
        self.assertEqual(self.events, ["4-cold"])

    def test_control_timeout_cannot_pass(self):
        def late(*args):
            r, log = self.fake(*args)
            if args[2].endswith("-control"):
                r.update(status=-9, timed_out=True)
            return r, log
        with self.assertRaisesRegex(ValueError, "invalid no-change control"):
            self.run_pair(late)

    def test_missing_wrong_or_inconsistent_deadline_fails(self):
        for fields in ({}, dict(timeout_seconds=40, timed_out=True),
                       dict(timeout_seconds=42, timed_out="yes"),
                       dict(timeout_seconds=42, timed_out=True, status=0),
                       dict(timeout_seconds=42, timed_out=True, status=1),
                       dict(timeout_seconds=42, timed_out=True, wall_seconds=41)):
            r = raw(-9)
            r.update(fields)
            with self.assertRaisesRegex(ValueError, "deadline"):
                c.result_summary(r, 1, "unit.service", ["build"], 42)

    def test_pair_fits_workflow_budget(self):
        self.assertLessEqual(2 * (c.COLD_SECONDS + c.CONTROL_SECONDS), 200 * 60)


class CleanupQualificationTests(unittest.TestCase):
    def test_qualification_requires_both_workers_and_empty_leaf(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for count, remaining, valid in ((2, 0, True), (1, 0, False), (2, 1, False)):
                with self.subTest(count=count, remaining=remaining):
                    (folder / "cleanup-check.json").write_text(json.dumps(
                        dict(reaped_descendants=count, remaining_members=remaining)))
                    with patch.object(c, "measure", return_value=(
                            dict(timed_out=True, oom=False), "ready\n")) as run, patch.object(c, "emit"):
                        if valid:
                            c.qualify_cleanup(folder, folder)
                        else:
                            with self.assertRaisesRegex(ValueError, "did not drain"):
                                c.qualify_cleanup(folder, folder)
                        self.assertEqual(run.call_args.args[2], "cleanup-check")
                        compile(run.call_args.args[3][-1], "<driver>", "exec")

    def test_qualification_requires_worker_readiness_and_expiry_without_oom(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "cleanup-check.json").write_text(json.dumps(
                dict(reaped_descendants=2, remaining_members=0)))
            for expired, oom, log in ((False, False, "ready"), (True, True, "ready"), (True, False, "")):
                with patch.object(c, "measure", return_value=(dict(timed_out=expired, oom=oom), log)):
                    with self.assertRaisesRegex(ValueError, "not exercised"):
                        c.qualify_cleanup(folder, folder)

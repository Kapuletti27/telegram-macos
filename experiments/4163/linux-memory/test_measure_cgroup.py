import ctypes
import io
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace
import tempfile
import sys
import unittest
from unittest.mock import patch

from measure_cgroup import (adopt_trial_children, bounded_run, cgroup_path, check_outputs,
                            counter_delta, reap_detached, record)


class MeasureCgroupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.scope = Path(self.tmp.name) / "cg"
        self.scope.mkdir()
        self.files = {
            "cgroup.controllers": "cpu memory",
            "cgroup.procs": "42\n", "memory.max": "8589934592",
            "memory.swap.max": "0", "cpu.max": "max 100000",
            "memory.high": "max", "memory.oom.group": "0",
            "memory.current": "100", "memory.peak": "200",
            "memory.swap.current": "0", "memory.events": "oom 0\noom_kill 0\n",
            "memory.swap.events": "fail 0\n",
            "memory.pressure": "some avg10=0.00 avg60=0.00 avg300=0.00 total=20\nfull avg10=0.00 avg60=0.00 avg300=0.00 total=5",
            "memory.stat": "pgmajfault 2\npgscan 4\npgsteal 3",
        }
        self.write(self.files)

    def write(self, values):
        for name, value in values.items():
            (self.scope / name).write_text(value)

    def measure(self, changes=None, status=0, evidence=None):
        def runner(command, **opts):
            self.assertEqual(command, ["build", "--jobs", "2"])
            self.assertFalse(opts["check"])
            self.write(changes or {})
            return SimpleNamespace(returncode=status)
        clock = iter([1.0, 4.5])
        return record(self.scope, 8589934592, ["build", "--jobs", "2"],
                      io.StringIO(), pid=42, runner=runner, clock=lambda: next(clock),
                      evidence=evidence)

    def test_logs_outside_checkout(self):
        outside = self.scope.parent / "results"
        check_outputs([outside], self.scope)
        link = self.scope.parent / "alias"
        link.symlink_to(self.scope)
        with self.assertRaisesRegex(ValueError, "outside"):
            check_outputs([outside, link / "build.log"], self.scope)

    def test_oom_counters_required_before_launch(self):
        self.write({"memory.events": "oom 0"})
        evidence = {}
        with self.assertRaisesRegex(ValueError, "missing OOM"):
            self.measure(evidence=evidence)
        self.assertNotIn("status", evidence)

    def test_lost_oom_counter_keeps_failed_trial(self):
        evidence = {}
        with self.assertRaisesRegex(ValueError, "missing OOM"):
            self.measure({"memory.events": "oom_kill 1"}, -9, evidence)
        self.assertEqual(evidence["status"], -9)
        self.assertEqual(evidence["wall_seconds"], 3.5)
        self.assertEqual(evidence["after"]["events"]["oom_kill"], 1)

    def test_throttle_or_group_kill_policy_changed(self):
        for key, value in [("memory.high", "2048"), ("memory.oom.group", "1")]:
            with self.subTest(key=key):
                self.write(self.files)
                with self.assertRaisesRegex(ValueError, "limits changed"):
                    self.measure({key: value})

    def test_cgroup_path_namespace_root(self):
        member = Path(self.tmp.name) / "membership"
        member.write_text("0::/\n")
        self.assertEqual(cgroup_path(member, self.scope), self.scope)

    def test_cgroup_path_escape_rejected(self):
        member = Path(self.tmp.name) / "membership"
        member.write_text("0::/..\n")
        with self.assertRaisesRegex(ValueError, "not visible"):
            cgroup_path(member, self.scope)

    def test_unified_membership_required(self):
        member = Path(self.tmp.name) / "membership"
        member.write_text("2:memory:/\n")
        with self.assertRaisesRegex(ValueError, "unified"):
            cgroup_path(member, self.scope)

    def test_peak_absolute_not_difference(self):
        r = self.measure({"memory.peak": "900", "memory.current": "180",
                          "memory.stat": "pgmajfault 5\npgscan 7\npgsteal 3"})
        self.assertEqual(r["scope_peak_bytes"], 900)
        self.assertEqual(r["wall_seconds"], 3.5)
        self.assertEqual(r["delta"]["stat"]["pgmajfault"], 3)
        self.assertIsNone(r["delta"]["stat"]["pswpin"])
        self.assertIsNone(r["after"]["swap_peak"])

    def test_real_child_output_and_exit_status_with_fixture(self):
        with tempfile.TemporaryFile(mode='w+') as log:
            r = record(self.scope, 8589934592,
                       [sys.executable, '-c', 'print(42); raise SystemExit(7)'],
                       log, pid=42)
            log.seek(0)
            self.assertEqual(log.read().strip(), '42')
        self.assertEqual(r['status'], 7)
        self.assertIsNone(r['scope_peak_bytes'])

    def test_old_peak_not_attributed(self):
        self.assertIsNone(self.measure()["scope_peak_bytes"])

    def test_memory_limit_mismatch_rejected(self):
        self.write({"memory.max": "max"})
        with self.assertRaisesRegex(ValueError, "different"):
            self.measure()

    def test_other_process_rejected(self):
        self.write({"cgroup.procs": "42\n43\n"})
        with self.assertRaisesRegex(ValueError, "only the measurement"):
            self.measure()

    def test_child_scope_rejected(self):
        (self.scope / "child").mkdir()
        with self.assertRaisesRegex(ValueError, "leaf"):
            self.measure()

    def test_limit_changed_rejected(self):
        with self.assertRaisesRegex(ValueError, "scope limits changed"):
            self.measure({"cpu.max": "200000 100000"})

    def test_memory_event_missing_rejected(self):
        (self.scope / "memory.events").unlink()
        with self.assertRaisesRegex(ValueError, "events unavailable"):
            self.measure()

    def test_failure_keeps_status_and_oom(self):
        r = self.measure({"memory.events": "oom 1\noom_kill 1\n"}, status=-9)
        self.assertEqual(r["status"], -9)
        self.assertEqual(r["delta"]["events"]["oom_kill"], 1)

    def test_pressure_total_delta(self):
        r = self.measure({"memory.pressure": "some avg10=0.1 total=50\nfull avg10=0.1 total=9"})
        self.assertEqual(r["delta"]["pressure_us"], {"some": 30, "full": 4})

    def test_reset_counter_rejected(self):
        with self.assertRaisesRegex(ValueError, "non-monotonic"):
            counter_delta({"oom": 2}, {"oom": 1})

    def test_changed_affinity_rejected(self):
        with patch("measure_cgroup.os.sched_getaffinity", side_effect=[{0, 1}, {0}]):
            with self.assertRaisesRegex(ValueError, "affinity changed"):
                self.measure()

    def test_peak_reset_rejected(self):
        with self.assertRaisesRegex(ValueError, "peak decreased"):
            self.measure({"memory.peak": "199"})

    def test_swap_peak_available(self):
        self.write({"memory.swap.peak": "10"})
        r = self.measure({"memory.swap.peak": "11", "memory.swap.current": "3"})
        self.assertEqual(r["after"]["swap_peak"], 11)
        self.assertEqual(r["after"]["swap_current"], 3)

    def test_deadline_preserves_counters_and_reaps_child(self):
        with tempfile.TemporaryFile(mode="w+") as log:
            cmd = [sys.executable, "-c", "import time; print(42, flush=True); time.sleep(60)"]
            r = record(self.scope, 8589934592, cmd, log, pid=42, timeout_seconds=1)
            log.seek(0)
            self.assertEqual(log.read().strip(), "42")
        self.assertTrue(r["timed_out"])
        self.assertEqual(r["status"], -9)
        self.assertEqual(r["timeout_seconds"], 1)
        self.assertGreaterEqual(r["wall_seconds"], 1)
        self.assertEqual(r["delta"]["events"]["oom_kill"], 0)

    def test_exit_124_is_not_deadline_evidence(self):
        with tempfile.TemporaryFile() as log:
            cmd = [sys.executable, "-c", "raise SystemExit(124)"]
            r = record(self.scope, 8589934592, cmd, log, pid=42, timeout_seconds=5)
        self.assertFalse(r["timed_out"])
        self.assertEqual(r["status"], 124)

    def test_leftover_process_rejected_after_deadline(self):
        def leftover(command, log, seconds, evidence, scope):
            evidence["timed_out"] = True
            self.write({"cgroup.procs": "42 99"})
            return -9
        with patch("measure_cgroup.bounded_run", leftover):
            with self.assertRaisesRegex(ValueError, "only the measurement wrapper"):
                record(self.scope, 8589934592, ["build"], io.StringIO(),
                       pid=42, timeout_seconds=1)

    def test_detached_grandchild_reaped_after_expiry(self):
        # Real new sessions and pidfds, fixture cgroup membership.
        cmd = [sys.executable, "-c", """
import subprocess, sys, time
p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)"],
                     start_new_session=True)
with open(sys.argv[1], "w") as f:
    print(p.pid, file=f)
time.sleep(10)
""", str(self.scope / "cgroup.procs")]
        evidence = {}
        with tempfile.TemporaryFile() as log:
            status = bounded_run(cmd, log, 1, evidence, self.scope)
        self.assertEqual(status, -9)
        self.assertTrue(evidence["timed_out"])
        self.assertEqual(evidence["reaped_descendants"], 1)
        with self.assertRaises(ChildProcessError):
            os.waitpid(int((self.scope / "cgroup.procs").read_text()), os.WNOHANG)

    def test_nested_sessions_and_restore_subreaper(self):
        def current_flag():
            flag = ctypes.c_int()
            self.assertEqual(ctypes.CDLL(None).prctl(37, ctypes.byref(flag), 0, 0, 0), 0)
            return flag.value

        previous = current_flag()
        leaf = "import time; time.sleep(10)"
        middle = f"""
import subprocess, sys, time, os
p = subprocess.Popen([sys.executable, "-c", {leaf!r}], start_new_session=True)
with open(sys.argv[1], "w") as f:
    print(p.pid, os.getpid(), file=f)
time.sleep(10)
"""
        top = f"""
import subprocess, sys, time
subprocess.Popen([sys.executable, "-c", {middle!r}, sys.argv[1]], start_new_session=True)
time.sleep(10)
"""
        cmd = [sys.executable, "-c", top, str(self.scope / "cgroup.procs")]
        evidence = {}
        with tempfile.TemporaryFile() as log:
            self.assertEqual(bounded_run(cmd, log, 1, evidence, self.scope), -9)
        self.assertEqual(evidence["reaped_descendants"], 2)
        self.assertEqual(current_flag(), previous)

    def test_exited_adoptee_missing_from_live_membership(self):
        # Linux cgroup.procs omits zombies. A detached child can already
        # have exited when its parent is reaped.
        cmd = [sys.executable, "-c", """
import os, subprocess, sys, time
p = subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True)
os.waitid(os.P_PID, p.pid, os.WEXITED | os.WNOWAIT)
print(p.pid, flush=True)
time.sleep(10)
"""]
        self.write({"cgroup.procs": str(os.getpid())})
        evidence = {}
        with tempfile.TemporaryFile(mode="w+") as log:
            status = bounded_run(cmd, log, 1, evidence, self.scope)
            log.seek(0)
            pid = int(log.read())
        self.assertEqual(status, -9)
        with self.assertRaises(ChildProcessError):
            os.waitpid(pid, os.WNOHANG)
        self.assertEqual(evidence["reaped_descendants"], 1)

    def test_same_group_parent_with_detached_compiler(self):
        leaf = "import time; time.sleep(10)"
        middle = f"""
import os, subprocess, sys, time
p = subprocess.Popen([sys.executable, "-c", {leaf!r}], start_new_session=True)
with open(sys.argv[1], "w") as f:
    print(os.getpid(), p.pid, file=f)
time.sleep(10)
"""
        top = f"""
import subprocess, sys, time
subprocess.Popen([sys.executable, "-c", {middle!r}, sys.argv[1]])
time.sleep(10)
"""
        cmd = [sys.executable, "-c", top, str(self.scope / "cgroup.procs")]
        evidence = {}
        with tempfile.TemporaryFile() as log:
            self.assertEqual(bounded_run(cmd, log, 1, evidence, self.scope), -9)
        self.assertEqual(evidence["reaped_descendants"], 2)
        with self.assertRaises(ChildProcessError):
            os.waitid(os.P_ALL, 0, os.WEXITED | os.WNOHANG | os.WNOWAIT)

    def test_unrelated_member_not_signalled(self):
        self.write({"cgroup.procs": f"{os.getpid()} {os.getppid()}"})
        with patch("measure_cgroup.signal.pidfd_send_signal") as send:
            self.assertEqual(reap_detached(self.scope), 0)
            send.assert_not_called()

    def test_preexisting_child_prevents_adoption(self):
        with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"]) as p:
            try:
                with self.assertRaisesRegex(ValueError, "already has children"):
                    with adopt_trial_children():
                        self.fail("unexpected adoption")
                self.assertIsNone(p.poll())
            finally:
                p.terminate()


if __name__ == "__main__":
    unittest.main()

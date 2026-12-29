import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import warm_builds as w


class WarmTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.row = self.root / w.ROW
        self.row.parent.mkdir(parents=True)
        self.row.write_bytes(w.OLD)
        self.stamp = self.root / w.STAMP
        self.stamp.parent.mkdir(parents=True)
        self.program = self.stamp.parent / "debug/Telegram"
        self.program.parent.mkdir()
        self.n = 0
        self.build(False)
        self.start = w.snapshot(self.root)
        muted = patch.object(w, "emit")
        self.output = muted.start()
        self.addCleanup(muted.stop)

    def build(self, changed):
        self.n += 1
        self.program.write_bytes(b"\x7fELF" + (w.MARK if changed else b"original"))
        self.program.chmod(0o755)
        self.stamp.write_text(json.dumps(dict(program=str(self.program), folders=["debug"],
                                              inputs=str(self.n), outputs=str(self.n))))

    def fake(self, root, folder, label, cmd, env):
        pair, count, phase = label.split("-")
        self.assertEqual(cmd[-2:], ["--jobs", count])
        self.assertEqual(self.row.read_bytes(), w.NEW if phase == "edit" else w.OLD)
        if phase != "control":
            self.build(phase == "edit")
        return dict(limits={}, affinity=list(range(4)), kernel="test",
                    wall_seconds=float(pair) + 1, scope_peak_bytes=50), (
                        w.HIT if phase == "control" else "Linking Telegram")

    def run_series(self, runner):
        return w.series(self.root, self.root.parent, ["build"], {}, 4, self.start, runner)

    def test_three_balanced_pairs(self):
        data = self.run_series(self.fake)
        self.assertEqual(len(data), 18)
        self.assertEqual([r["jobs"] for r in data if r["phase"] == "edit"], [2, 4, 4, 2, 2, 4])
        self.assertEqual(self.row.read_bytes(), w.OLD)
        self.output.reset_mock()
        w.summarize(data)
        self.assertEqual(self.output.call_count, 6)
        for call in self.output.call_args_list:
            self.assertEqual(call.kwargs["median"], 2)

    def test_lost_pair(self):
        with self.assertRaisesRegex(ValueError, "unpaired"):
            w.summarize(self.run_series(self.fake)[1:])

    def test_crash_restores_source(self):
        def fail(*args):
            self.assertEqual(self.row.read_bytes(), w.NEW)
            raise RuntimeError("trial interrupted")
        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            self.run_series(fail)
        self.assertEqual(self.row.read_bytes(), w.OLD)

    def test_different_affinity(self):
        def drift(*args):
            record, log = self.fake(*args)
            if args[2].endswith("-undo"):
                record["affinity"] = [2, 3, 4, 5]
            return record, log
        with self.assertRaisesRegex(ValueError, "configuration"):
            self.run_series(drift)

    def test_no_overwrite_on_external_edit(self):
        def interrupt(*args):
            self.row.write_text("outside edit")
            raise RuntimeError("failure")
        with self.assertRaisesRegex(ValueError, "restore"):
            self.run_series(interrupt)
        self.assertEqual(self.row.read_text(), "outside edit")

    def test_no_change_requires_identical_stamp(self):
        after = dict(self.start, stamp_mtime=42)
        with self.assertRaisesRegex(ValueError, "cache miss"):
            w.verify_phase("control", self.start, after, w.HIT)

    def test_stale_link_detected(self):
        with self.assertRaisesRegex(ValueError, "marker"):
            w.verify_phase("edit", self.start, self.start, "Linking Telegram")

    def test_invalid_or_duplicate_edit_point(self):
        for src in (b"", w.NEW, w.OLD * 2):
            with self.assertRaises(ValueError):
                w.variant(src)

    def test_environment_drops_per_trial_values(self):
        with patch.dict(os.environ, {"INVOCATION_ID": "different", "GITHUB_RUN_ID": "2"}):
            self.assertNotIn("INVOCATION_ID", w.environment())
            self.assertNotIn("GITHUB_RUN_ID", w.environment())
            self.assertIn("PATH", w.environment())

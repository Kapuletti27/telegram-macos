import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import measure as m


RAW = m.MIX + b"\n        CGPoint(x: p.x, y: q.y)\n    }\n"
EMPTY = {"compile": 0, "emit": 0}


class BuildTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        trace = patch.object(m, "TRACE", self.root / "trace.json")
        trace.start()
        self.addCleanup(trace.stop)
        self.source = self.root / "voice.swift"
        self.source.write_bytes(RAW)
        self.app = self.root / "Telegram.exe"
        self.app.write_bytes(b"MZno marker")

    def test_private_and_public_have_different_scopes_and_restore_line_endings(self):
        body = RAW.replace(b"\n", b"\r\n")
        private, first = m.edit(body, "private", 1)
        public, second = m.edit(body, "public", 1)
        self.assertTrue(private.startswith(m.MIX + b"\r\n"))
        self.assertIn(b"return CGPoint", private)
        self.assertTrue(public.startswith(b"    public static func"))
        self.assertTrue(public.endswith(body))
        self.assertNotEqual(first, second)
        self.assertNotEqual(first, m.edit(body, "private", 2)[1])
        for data in (private, public):
            self.assertNotIn(b"\n", data.replace(b"\r\n", b""))
        with self.assertRaises(ValueError):
            m.edit(body * 2, "private", 2)

    def test_log_separates_products_and_deduplicates_module_file_pairs(self):
        stats = m.parse("""Building for debugging...
[1/1] Compiling plugin LoomPlans
[2/3] Compiling LoomCore VoiceBlob.swift
[3/3] Compiling LoomCore VoiceBlob.swift
[4/5] Compiling Screen VoiceBlob.swift
[5/6] Emitting module for LoomCore
[6/7] Linking Telegram.exe
Build of product 'Telegram' complete! (6.53s)
Building for production...
[1/2] Compiling LoomCore VoiceBlob.swift
[2/2] Emitting module LoomCore
[3/3] Linking LoomCompileService.exe
Build of product 'LoomCompileService' complete! (62.11s)
""".splitlines())
        self.assertEqual(stats["app"]["by_target"], {"LoomCore": 1, "Screen": 1})
        self.assertEqual(stats["app"]["compile"], 3)
        self.assertEqual(stats["app"]["seconds"], [6.53])
        self.assertEqual(stats["app"]["modules"], 1)
        self.assertEqual(stats["helpers"]["reported_files"], 1)
        self.assertEqual(stats["helpers"]["links"], ["LoomCompileService.exe"])
        self.assertEqual(stats["helper_products"], ["LoomCompileService"])
        self.assertEqual(stats["helpers"]["seconds"], [62.11])

    def test_thin_spaces_optional_module_and_combined_target(self):
        app = m.parse(["[2 / 3] Compiling Main.swift (in target 'App' from project 'T')",
                       "[3 / 3] Compiling X.swift", "Build complete! (1.5 secs)"])["app"]
        self.assertEqual(app["by_target"], {"App": 1, "unknown": 1})
        self.assertEqual(app["seconds"], [1.5])

    def test_batch_reports_multiple_files_under_one_target(self):
        name = "Compiling A.swift, B.swift"
        app = m.parse(["[3/4] " + name, "[4/4] Compiling Foo X.swift, Y.swift"])["app"]
        self.assertEqual(app["by_target"], {"unknown": 2, "Foo": 2})
        trace = [{"ph": "X", "name": name, "args": {"commandLine": "swift -module-name Foo"}}]
        self.assertEqual(m.trace_stats(trace)["by_target"], {"Foo": 2})

    def test_swift_build_trace_uses_driver_backtrace_not_nested_frontend(self):
        trace = [
            {"ph": "X", "name": "Compile VoiceBlob.swift"},
            {"ph": "X", "name": "Compiling VoiceBlob.swift", "args": {
                "result": "success", "backtrace": "#1: task was scheduled by the Swift driver\n"
                "#2: 'Compile LoomCore (x86_64)' had never run\n"}},
            {"ph": "X", "name": "Emitting module for LoomCore"},
            {"ph": "X", "name": "Link Telegram.exe (x86_64)"},
            {"ph": "M", "name": "Compiling Other.swift"},
        ]
        stats = m.trace_stats(trace)
        self.assertEqual(stats["by_target"], {"LoomCore": 1})
        self.assertEqual(stats["emitted"], ["LoomCore"])
        self.assertEqual(stats["link"], 1)
        self.assertEqual(stats["compile"], 1)
        trace[1]["args"]["result"] = "failed"
        with self.assertRaises(RuntimeError):
            m.trace_stats(trace)

    @patch("measure.report")
    def test_stale_trace_must_not_satisfy_a_control(self, _):
        m.TRACE.write_text("[]")
        def fake(argv, **kwargs):
            kwargs["stdout"].write(f"{self.app}\n".encode())
            return subprocess.CompletedProcess(argv, 0)
        with patch("measure.subprocess.run", side_effect=fake):
            with self.assertRaisesRegex(RuntimeError, "fresh trace"):
                m.sample(self.root, self.root, self.root, "control", 2)
        self.assertTrue((self.root / "2-control-previous.trace.json").exists())
        self.assertFalse((self.root / "results.jsonl").exists())

    def test_reject_stale_marker_or_missing_program(self):
        _, marker = m.edit(RAW, "private", 1)
        with self.assertRaises(RuntimeError):
            m.verify(self.app, self.root, marker, None)
        self.app.write_bytes(b"MZ" + marker + b"\0")
        self.assertEqual(m.verify(self.app, self.root, marker, None), self.app)
        for wanted in (None, m.PREFIX + b"public_1"):
            with self.assertRaises(RuntimeError):
                m.verify(self.app, self.root, wanted, self.app)
        with self.assertRaises(RuntimeError):
            m.verify(self.root / "missing", self.root, None, None)

    def test_object_fallback_checked_on_undo(self):
        _, marker = m.edit(RAW, "public", 2)
        obj = self.root / "LoomCore.build" / "VoiceBlob.swift.obj"
        obj.parent.mkdir()
        obj.write_bytes(b"COFF" + marker + b"\0")
        self.assertEqual(m.verify(self.app, self.root, marker, None), obj)
        with self.assertRaises(RuntimeError):
            m.verify(self.app, self.root, None, obj)
        obj.write_bytes(b"COFF")
        self.assertIsNone(m.verify(self.app, self.root, None, obj))

    def test_interruption_restores_source_and_control_does_not_write(self):
        initial = self.source.stat().st_mtime_ns
        def interrupted(case, *_):
            if case == "private":
                self.assertNotEqual(self.source.read_bytes(), RAW)
                raise KeyboardInterrupt
            self.assertEqual(self.source.stat().st_mtime_ns, initial)
            return dict(app=EMPTY, helpers=EMPTY, seconds=1.0), None
        with self.assertRaises(KeyboardInterrupt):
            m.series(self.source, RAW, interrupted)
        self.assertEqual(self.source.read_bytes(), RAW)

    def test_warm_is_unmeasured_and_each_case_runs_three_times(self):
        calls = []
        def run(case, cycle, marker=None, previous=None):
            calls.append(case)
            data = self.source.read_bytes()
            if marker:
                self.assertIn(marker, data)
            else:
                self.assertEqual(data, RAW)
            if case.startswith("undo"):
                self.assertEqual(previous, self.app)
            work = {"compile": 1} if len(calls) == 1 else EMPTY
            return dict(app=work, helpers=EMPTY, seconds=(4, 3, 9)[cycle-1]), self.app
        summary = m.series(self.source, RAW, run)
        self.assertEqual(calls.count("warm"), 2)
        self.assertEqual(set(summary), {"control", "private", "public", "undo-private", "undo-public"})
        for result in summary.values():
            self.assertEqual(result, dict(n=3, median=4, low=3, high=9))
        self.assertEqual(self.source.read_bytes(), RAW)

    def test_never_quiet(self):
        with self.assertRaises(RuntimeError):
            m.series(self.source, RAW, lambda *_: (dict(app={"compile": 1}), None))

    def test_detect_concurrent_edits(self):
        def mutate(case, *_):
            if case == "private":
                self.source.write_bytes(b"unrelated")
            return dict(app=EMPTY, helpers=EMPTY, seconds=1), None
        with self.assertRaises(RuntimeError):
            m.series(self.source, RAW, mutate)
        self.assertEqual(self.source.read_bytes(), b"unrelated")

    @patch("measure.report")
    @patch("measure.subprocess.run")
    def test_failed_build_not_recorded(self, execute, _):
        execute.return_value = subprocess.CompletedProcess([], 9)
        with self.assertRaises(RuntimeError):
            m.sample(self.root, self.root, self.root, "control", 2)
        self.assertFalse((self.root / "results.jsonl").exists())

    @patch("measure.report")
    def test_complete_command_and_actual_stamp_changes(self, _):
        stamp = self.root / "packages/TelegramHost/.build/helpers/LoomCompileService/stamp"
        stamp.parent.mkdir(parents=True)
        stamp.write_bytes(b"old")
        def fake(argv, cwd, stdout, stderr):
            self.assertEqual(argv[1:], ["-B", "packages/TelegramHost/build.py", "--engine",
                                        self.root.as_posix(), "--jobs", "4"])
            self.assertEqual(cwd, self.root)
            self.assertEqual(stderr, subprocess.STDOUT)
            stdout.write(f"Building for debugging...\nBuild complete! (0.9s)\n{self.app}\n".encode())
            m.TRACE.write_text('[{"ph":"X","name":"Compute target dependency graph"}]')
            stamp.write_bytes(b"new")
            return subprocess.CompletedProcess(argv, 0)
        with patch("measure.subprocess.run", side_effect=fake):
            m.sample(self.root, self.root, self.root, "control", 2)
        result = json.loads((self.root / "results.jsonl").read_text())
        self.assertEqual(result["changed_stamps"], ["LoomCompileService"])
        self.assertEqual(result["stamp_count"], 1)


if __name__ == "__main__":
    unittest.main()

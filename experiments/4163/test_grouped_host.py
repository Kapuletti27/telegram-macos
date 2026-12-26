import contextlib
import io
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import check_host_log as check
import grouped_host as host

CLIENT = "cdf1db37a7a71ffe1e3dcf1669b95ee2c5298e4c"


class GroupedTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root / "VoiceBlob.swift"
        self.raw = host.measure.MIX + b"\n        CGPoint(x:0, y:0)\n    }\n"
        self.source.write_bytes(self.raw)
        self.output = self.root / "packages/TelegramHost/.build"
        self.exe = self.output / "out/debug/Telegram.exe"
        self.tool = self.output / "helpers-build/LoomCompileService.exe"
        self.stamp = self.output / "helpers/LoomCompileService/stamp"
        for file in (self.exe, self.tool, self.stamp):
            file.parent.mkdir(parents=True)
            file.write_bytes(b"clean")
        self.logs = self.root / "logs"

    def simulate(self, argv, cwd, stdout, stderr):
        self.assertEqual(cwd, self.root)
        self.assertEqual(argv[2:], ["packages/TelegramHost/build.py", "--engine",
                                    self.root.as_posix(), "--jobs", "4"])
        match = re.search(rb"WINDOWS_LOOM_REBUILD_4163_\w+", self.source.read_bytes())
        data = match[0] if match else b"clean"
        for file in (self.exe, self.tool, self.stamp):
            if file.read_bytes() != data:
                file.write_bytes(data)
                # Avoid coarse filesystem timestamps in the fixture.
                when = 1700000000 + (data[-1] if match else 100)
                os.utime(file, (when, when))
        stdout.write((str(self.exe) + "\n").encode())
        return subprocess.CompletedProcess(argv, 0)

    def capture(self, kind):
        def inputs(root):
            host.measure.report(client=CLIENT, loom=check.PINS[CLIENT], trace=False,
                                commands_counted=False, observations="output paths with changed mtime_ns or size")
            return self.source, self.raw

        log = io.StringIO()
        with patch.object(host.files, "inputs", inputs), patch("subprocess.run", side_effect=self.simulate), \
                patch.object(host.files.time, "perf_counter", side_effect=range(100)), \
                contextlib.redirect_stdout(log):
            host.main(self.root, self.root, self.logs, 4, kind)
        self.assertEqual(self.source.read_bytes(), self.raw)
        raw = log.getvalue() + (self.logs / "results.jsonl").read_text()
        return list(check.records(raw.replace("\\\\", "/").replace(self.root.as_posix(), "D:/t").splitlines()))

    def test_public(self):
        rows = self.capture("public")
        result = check.check(rows)["results"]
        self.assertEqual({k: v["n"] for k, v in result.items()},
                         {"control": 3, "public": 3, "undo-public": 1})
        self.assertEqual(result["public"]["changed_stamps"], [["LoomCompileService"]] * 3)
        for n in range(len(rows)):
            with self.assertRaises(ValueError):
                check.check(rows[:n])

    def test_private(self):
        rows = self.capture("private")
        self.assertEqual(check.check(rows)["results"]["private"]["n"], 3)
        for row in rows:
            if row.get("case") == "private":
                row["changed_stamps"] = []
        with self.assertRaisesRegex(ValueError, "invalidation"):
            check.check(rows)

    def test_public_declaration_changes_every_time(self):
        for n in (1, 2, 3):
            src, marker = host.probe(self.raw, "public", n)
            self.assertIn(f"func loomBuildProbe4163_{n}()".encode(), src)
            self.assertEqual(src.count(marker), 1)

    def test_failed_edit_restores_original(self):
        for stop in (1, 2, 3):
            def run(case, cycle, marker=None, previous=None):
                if case == "public" and cycle == stop:
                    raise InterruptedError()
                quiet = dict(compile=False, emit=False)
                return dict(seconds=2, app=quiet, helpers=quiet), self.exe
            with self.assertRaises(InterruptedError):
                host.series(self.source, self.raw, "public", run)
            self.assertEqual(self.source.read_bytes(), self.raw)

    def test_no_stale_or_missing_executable(self):
        with patch.object(self, "simulate", side_effect=self.no_change), self.assertRaises(RuntimeError):
            self.capture("private")
        self.assertEqual(self.source.read_bytes(), self.raw)
        self.assertFalse((self.logs / "summary.json").exists())

    def no_change(self, argv, cwd, stdout, stderr):
        stdout.write((str(self.exe) + "\n").encode())
        return subprocess.CompletedProcess(argv, 0)

    def test_stale_marker_after_expected(self):
        original = self.simulate

        def stale(*args, **kwargs):
            result = original(*args, **kwargs)
            if self.exe.read_bytes().endswith(b"private_2"):
                with self.exe.open("ab") as f:
                    f.write(b"\0" + host.measure.PREFIX + b"private_1")
            return result

        self.simulate = stale
        with self.assertRaisesRegex(RuntimeError, "markers"):
            self.capture("private")
        self.assertEqual(self.source.read_bytes(), self.raw)

    def alternate(self, path, pattern):
        original = self.simulate

        def switch(*args, **kwargs):
            if pattern in self.source.read_bytes():
                self.exe = self.output / path
                self.exe.parent.mkdir(exist_ok=True, parents=True)
                self.exe.write_bytes(b"clean")
            return original(*args, **kwargs)

        self.simulate = switch
        with self.assertRaisesRegex(RuntimeError, "executable path"):
            self.capture("public")
        self.assertEqual(self.source.read_bytes(), self.raw)

    def test_different_binary(self):
        self.alternate("out/release/Telegram.exe", b"4163_public_2")

    def test_unobserved_binary(self):
        self.alternate("other/Telegram.exe", b"")

    def test_both_copies_corrupt(self):
        import copy
        data = self.capture("public")
        for case, changes in [
            ("control", dict(changed_stamps=["LoomCompileService"])),
            ("public", dict(evidence="D:/t/packages/TelegramHost/.build/out/other/Telegram.exe")),
            ("public", dict(stamp_count=0)),
            ("undo-public", dict(verified_exe="D:/t/packages/TelegramHost/.build/out/x/Telegram.exe")),
            ("public", dict(helpers=dict(observed=1, changed=0, removed=0, objects=0,
                                        modules=0, executables=0, libraries=0, by_target={}, products=[]))),
        ]:
            rows = copy.deepcopy(data)
            for r in rows:
                if r.get("case") == case:
                    r.update(changes)
            with self.subTest(case=case, changes=changes), self.assertRaises(ValueError):
                check.check(rows)
        for row in data:
            if row.get("case") == "control":
                row["app"]["removed"] = 100
        with self.assertRaisesRegex(ValueError, "inventory"):
            check.check(data)

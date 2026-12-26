import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import measure_files as f


class FilesTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.logs = self.root / "logs"
        self.logs.mkdir()
        self.scratch = self.root / f.HOST / ".build"
        self.out = self.scratch / "out"
        self.out.mkdir(parents=True)
        self.exe = self.out / "Telegram.exe"
        self.exe.write_bytes(b"MZ")
        self.helpers = self.scratch / "helpers-build"
        self.helpers.mkdir()
        self.groups = f.roots(self.root)

    def test_metadata_counts_app_and_helpers_once(self):
        paths = [self.out / "LoomCore-t.build/VoiceBlob.o", self.out / "Module.swiftmodule",
                 self.out / "Other.OBJ", self.out / "gpui.dll", self.helpers / "out/VoiceBlob.obj",
                 self.helpers / "out/Tool.exe", self.scratch / "helpers/Tool/Tool.exe",
                 self.out / "Tool.exe", self.out / "Other.dia"]
        for path in paths:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"old")
        # Overlapping roots cannot count an output a second time.
        self.groups["app"].append(self.out / "LoomCore-t.build")
        app = f.snapshot(self.root, self.groups["app"])
        helpers = f.snapshot(self.root, self.groups["helpers"])
        self.assertEqual(len(app), 5)
        self.assertEqual(len(helpers), 2)
        self.assertFalse(app.keys() & helpers.keys())
        self.assertEqual(f.changes(app, app)[0]["changed"], 0)
        t = paths[0].stat().st_mtime_ns
        os.utime(paths[0], ns=(t, t + 2_000_000_000))
        paths[1].write_bytes(b"new size")
        paths[3].unlink()
        stats, detail = f.changes(app, f.snapshot(self.root, self.groups["app"]))
        self.assertEqual((stats["objects"], stats["modules"], stats["removed"]), (1, 1, 1))
        self.assertEqual(stats["by_target"], {"LoomCore": 1})
        self.assertEqual(len(detail["changed"]), 2)

    def test_innermost_target_in_nested_swift_build_outputs(self):
        folder = "packages/TelegramHost/.build/out/Intermediates.noindex/Loom.build/Debug-windows-x86_64/"
        after = {folder + name: (1, 42) for name in (
            "LoomCore-t.build/Objects-normal/x86_64/VoiceBlob.obj",
            "LoomCore-t.build/Objects-normal/x86_64/VoiceBlob.swiftmodule",
            "LoomAssetWire-t.build/Objects-normal/x86_64/Envelope.o",
            "Bundle-p.build/Bundle.exe",
        )}
        stats, detail = f.changes({}, after)
        self.assertEqual(stats["by_target"], {"LoomCore": 2, "LoomAssetWire": 1, "Bundle": 1})
        self.assertEqual(len(detail["changed"]), 4)

    def test_per_package_layout(self):
        self.helpers.rmdir()
        (self.root / f.HOST / "build.py").write_text('HELPERS = {"LoomCompilerXPC": ["Tool"]}')
        self.assertEqual(f.roots(self.root)["helpers"], [self.root / "packages/LoomCompilerXPC/.build"])

    def test_reject_job_count_before_work(self):
        with self.assertRaises(ValueError):
            f.main(self.root, self.root, self.logs, 8)

    @patch("measure.report")
    def test_full_command_and_stamps_without_trace(self, report):
        stamp = self.scratch / "helpers/Tool/stamp"
        stamp.parent.mkdir(parents=True)
        stamp.write_bytes(b"old")
        marker = f.m.PREFIX + b"private_1"
        obj = self.out / "LoomCore-t.build/VoiceBlob.o"
        obj.parent.mkdir()
        def run(argv, cwd, stdout, stderr):
            self.assertEqual(argv[1:], ["-B", "packages/TelegramHost/build.py", "--engine",
                                         self.root.as_posix(), "--jobs", "2"])
            self.assertEqual(cwd, self.root)
            self.assertEqual(stderr, subprocess.STDOUT)
            stdout.write(f"Build complete! (4.2 secs)\n{self.exe}\n".encode())
            obj.write_bytes(b"COFF" + marker + b"\0")
            (self.helpers / "helper.exe").write_bytes(b"MZ")
            stamp.write_bytes(b"new")
            return subprocess.CompletedProcess(argv, 0)
        with patch("subprocess.run", side_effect=run):
            state, found = f.sample(self.root, self.root, self.logs, self.groups, "private", 1, marker, jobs=2)
        self.assertEqual(found, obj)
        self.assertTrue(state["app"]["compile"])
        record = json.loads((self.logs / "results.jsonl").read_text())
        self.assertEqual(record["jobs"], 2)
        self.assertEqual(record["app"]["objects"], 1)
        self.assertEqual(record["helpers"]["executables"], 1)
        self.assertNotIn("compile", record["app"])
        self.assertEqual(record["changed_stamps"], ["Tool"])

    @patch("measure.report")
    def test_helper_marker_cannot_validate_app(self, report):
        marker = f.m.PREFIX + b"public_1"
        obj = self.helpers / "LoomCore.build/VoiceBlob.o"
        obj.parent.mkdir()
        obj.write_bytes(b"COFF" + marker + b"\0")
        def run(argv, **kwargs):
            kwargs["stdout"].write(f"{self.exe}\n".encode())
            return subprocess.CompletedProcess(argv, 0)
        with patch("subprocess.run", side_effect=run), self.assertRaises(RuntimeError):
            f.sample(self.root, self.root, self.logs, self.groups, "public", 1, marker)
        self.assertFalse((self.logs / "results.jsonl").exists())

    @patch("measure.report")
    def test_failed_build_is_not_a_result(self, report):
        with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 1)), self.assertRaises(RuntimeError):
            f.sample(self.root, self.root, self.logs, self.groups, "control", 1)
        self.assertFalse((self.logs / "results.jsonl").exists())


if __name__ == "__main__":
    unittest.main()

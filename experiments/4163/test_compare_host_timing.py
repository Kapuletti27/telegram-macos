from pathlib import Path
import json
import subprocess
from unittest.mock import patch
import tempfile
import unittest

import compare_host_timing as c


class CompareTests(unittest.TestCase):
    def timing(self):
        return {"status": "returned", "driver_sha256": "digest",
                "expected_normalized_sha256": c.timing.DRIVER_SHA256,
                "jobs": 4, "load_ns": 2,
                "phases": {"main": {"calls": 1, "failed": 0, "wall_ns": 20, "self_ns": 5},
                           "main/build_app": {"calls": 1, "failed": 0, "wall_ns": 15, "self_ns": 15}}}

    def test_nested_accounting_and_actual_build_phase(self):
        data = self.timing()
        c.validate_timeline(data, "digest", 4, 0.001, True)
        data["phases"]["main"]["self_ns"] = 4
        with self.assertRaisesRegex(RuntimeError, "nested times"):
            c.validate_timeline(data, "digest", 4, 0.001, True)

    def test_failure_stale_digest_and_skipped_build(self):
        for mutation in ("failed", "digest", "skipped", "elapsed"):
            data = self.timing()
            seconds = 0.001
            if mutation == "failed":
                data["phases"]["main/build_app"]["failed"] = 1
            elif mutation == "digest":
                data["driver_sha256"] = "stale"
            elif mutation == "skipped":
                data["phases"].pop("main/build_app")
                data["phases"]["main"]["self_ns"] = 20
            else:
                seconds = 1e-9
            with self.subTest(mutation=mutation), self.assertRaises(RuntimeError):
                c.validate_timeline(data, "digest", 4, seconds, True)

    def fixture(self):
        return c.measure.MIX + b"\n        CGPoint(x: 1, y: 2)\n    }\n"

    def test_order_and_restoration(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "VoiceBlob.swift"
            raw = self.fixture()
            source.write_bytes(raw)
            rows = []
            def sample(mode, case, cycle, marker):
                rows.append((mode, case, cycle))
                if marker:
                    self.assertIn(marker, source.read_bytes())
                else:
                    self.assertEqual(source.read_bytes(), raw)
            c.order(source, raw, sample)
            self.assertEqual(rows, [
                ("direct", "warm", 0), ("direct", "control", 1),
                ("timed", "control", 2), ("timed", "control", 3), ("direct", "control", 4),
                ("direct", "private", 1), ("direct", "undo", 1),
                ("timed", "private", 2), ("timed", "undo", 2)])
            self.assertEqual(source.read_bytes(), raw)

    def test_failed_edit_restores_source_and_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "VoiceBlob.swift"
            raw = self.fixture()
            source.write_bytes(raw)
            calls = []
            def sample(mode, case, cycle, marker):
                calls.append(case)
                if case == "private":
                    raise ValueError("failed")
            with self.assertRaisesRegex(ValueError, "failed"):
                c.order(source, raw, sample)
            self.assertEqual(source.read_bytes(), raw)
            self.assertEqual(calls[-1], "private")
            self.assertNotIn("undo", calls)

    def test_full_simulated_series_validates_binary_and_stamp(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            alias = base / "alias"
            alias.mkdir()
            # Exercise different lexical paths to the same checkout: Windows
            # may also spell a temporary directory with an 8.3 alias.
            root, engine, logs = (alias / ".." / name for name in ("client", "engine", "logs"))
            engine.mkdir()
            source = root / "packages/Loom/Sources/LoomCore/VoiceBlob.swift"
            source.parent.mkdir(parents=True)
            original = self.fixture()
            source.write_bytes(original)
            scratch = root / c.files.HOST / ".build"
            exe = scratch / "out/Telegram.exe"
            helper = scratch / "helpers-build/LoomCompileService.exe"
            stamp = scratch / "helpers/LoomCompileService/stamp"
            for path, data in ((exe, b"MZ"), (helper, b"old"), (stamp, b"old")):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            observed, working_dirs = [], []
            def simulate(argv, cwd, stdout, stderr):
                self.assertEqual(cwd.resolve(), root.resolve())
                working_dirs.append(cwd)
                current = c.re.search(c.PREFIX + rb"[A-Za-z0-9_]*", source.read_bytes())
                marker = current[0] if current else b""
                changed = exe.read_bytes() != b"MZ" + marker
                if changed:
                    exe.write_bytes(b"MZ" + marker)
                    helper.write_bytes(b"helper" + marker)
                    stamp.write_bytes(marker or b"old")
                if "--output" in argv:
                    data = self.timing()
                    if not changed:
                        data["phases"].pop("main/build_app")
                        data["phases"]["main"]["self_ns"] = 20
                    Path(argv[argv.index("--output")+1]).write_text(json.dumps(data))
                observed.append(changed)
                stdout.write((("Built app" if changed else "Nothing changed since the last build") +
                              "\n" + str(exe) + "\n").encode())
                return subprocess.CompletedProcess(argv, 0)
            with patch.object(c, "checked_source", return_value=(source, original, "digest")), \
                 patch.object(c.subprocess, "run", side_effect=simulate), patch.object(c.measure, "report"):
                c.run(root, engine, logs, 4)
            self.assertEqual(observed, [False] * 5 + [True] * 4)
            self.assertEqual(working_dirs, [root.resolve()] * 9)
            rows = [json.loads(line) for line in (logs / "results.jsonl").read_text().splitlines()]
            self.assertEqual(len(rows), 9)
            self.assertEqual(len([row for row in rows if "timeline" in row]), 4)
            self.assertEqual(source.read_bytes(), original)
            self.assertEqual(stamp.read_bytes(), b"old")

    def test_canonical_log_path_keeps_containment_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            root = base / "client"
            root.mkdir()
            engine = base / "engine"
            engine.mkdir()
            outside = base / "outside"
            outside.mkdir()
            logs = outside / ".." / "client" / "logs"
            with patch.object(c, "checked_source", return_value=(None, b"", "digest")):
                with self.assertRaisesRegex(RuntimeError, "Logs must be outside inputs"):
                    c.run(root, engine, logs, 4)
            self.assertFalse((root / "logs").exists())

    def test_current_pinned_source(self):
        path = Path(__file__).with_name("VoiceBlob.pinned.swift")
        if not path.exists():
            self.skipTest("supply exact pinned VoiceBlob.swift for source audit")
        import hashlib
        raw = path.read_bytes()
        normalized = raw.replace(b"\r\n", b"\n")
        self.assertEqual(hashlib.sha1(b"blob %d\0" % len(normalized) + normalized).hexdigest(), c.VOICE)
        a, marker = c.measure.edit(raw, "private", 1)
        self.assertIn(marker, a)
        self.assertNotIn(marker, raw)


if __name__ == "__main__":
    unittest.main()

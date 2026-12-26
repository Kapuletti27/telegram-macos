import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pair_bench as p


VOICE = p.measure.MIX + b"\n        CGPoint(x: p.x, y: q.y)\n    }\n"
ANSWER = b"        LoomAssetProcessor.answer(request.payload).map(Result.success)\n"


class PairTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.sources = {}
        for v in p.REVS:
            folder = self.folder / v
            folder.mkdir()
            self.sources[v] = {"voice": (folder / "VoiceBlob.swift", VOICE),
                               "answer": (folder / "Answer.swift", ANSWER)}
            for path, raw in self.sources[v].values():
                path.write_bytes(raw)

    def restored(self):
        for files in self.sources.values():
            for path, raw in files.values():
                self.assertEqual(path.read_bytes(), raw)

    def test_grouped_edits_change_public_interface_and_restore_sources(self):
        cases = []
        control = {v: self.sources[v]["voice"][0].stat().st_mtime_ns for v in p.REVS}

        def run(v, case, cycle, marker):
            cases.append((v, case, cycle))
            voice, answer = [self.sources[v][k][0].read_bytes() for k in ("voice", "answer")]
            if case in ("private", "public"):
                self.assertIn(marker, voice)
                if case == "public":
                    self.assertIn(f"func loomBuildProbe4163_{cycle}()".encode(), voice)
                    self.assertEqual(voice.count(b"func loomBuildProbe"), 1)
                else:
                    self.assertNotIn(b"public", voice)
            else:
                self.assertEqual(voice, VOICE)
            if case == "server":
                self.assertIn(marker, answer)
            else:
                self.assertEqual(answer, ANSWER)
            if case == "control":
                self.assertEqual(self.sources[v]["voice"][0].stat().st_mtime_ns, control[v])
            return dict(variant=v, case=case, cycle=cycle, services={name: {} for name in p.PRODUCTS})

        p.series(self.sources, run)
        self.restored()
        for v in p.REVS:
            self.assertEqual([case for name, case, _ in cases if name == v],
                             ["cold", "warm"] + ["control"] * 3 + ["private"] * 3 + ["undo-private"]
                             + ["public"] * 3 + ["undo-public", "server", "undo-server"])
        self.assertEqual([v for v, _, _ in cases[:8]], ["base", "head", "head", "base"] * 2)

    def test_failed_third_edit_restores_both_checkouts(self):
        def interrupt(v, case, cycle, marker):
            if case == "public" and cycle == 3:
                raise KeyboardInterrupt()
            return {"services": {name: {} for name in p.PRODUCTS}}
        with self.assertRaises(KeyboardInterrupt):
            p.series(self.sources, interrupt)
        self.restored()

    def test_no_warm_pair_aborts(self):
        with self.assertRaisesRegex(RuntimeError, "warm state"):
            p.series(self.sources, lambda *_: {"services": {p.COMPILER: {"links": 1}}})
        self.restored()

    def host(self, hit=()):
        host = SimpleNamespace(HELPERS={p.PACKAGE: p.PRODUCTS.copy()}, HELPER_FLAGS=p.FLAGS.copy(),
                               LinkedSources=object, run=Mock(return_value="Swift test"),
                               stamp=SimpleNamespace(finish=Mock()))
        host.fingerprint = Mock(side_effect=lambda src, ver, pkg, name: name + "-key")
        host.is_ready = Mock(side_effect=lambda directory, name, stamp: name in hit)
        return host

    def test_real_order_stamps_one_scratch_and_no_stale_trace(self):
        host = self.host()
        calls = []

        def build(pkg, name, ready, jobs):
            self.assertEqual((pkg, jobs), (p.PACKAGE, 4))
            self.assertEqual(ready.parent.with_name("helpers-build"), self.folder / "helpers-build")
            self.assertEqual(host.fingerprint.call_count, 2)
            self.assertEqual(host.HELPER_FLAGS[:len(p.FLAGS)], p.FLAGS)
            trace = Path(host.HELPER_FLAGS[-1])
            self.assertFalse(trace.exists())
            trace.write_text(name)
            calls.append(name)

        host.build_helper = build
        p.invoke(host, self.folder, "0-cold")
        self.assertEqual(calls, p.PRODUCTS)
        self.assertEqual(host.stamp.finish.call_count, 2)
        for name in p.PRODUCTS:
            self.assertEqual((self.folder / f"0-cold-{name}.trace.json").read_text(), name)
        (self.folder / "trace.json").write_text("old")
        with self.assertRaises(FileExistsError):
            p.invoke(self.host(), self.folder, "1-warm")

    def test_only_the_compiler_is_built_on_asset_stamp_hit(self):
        host = self.host([p.asset.SERVICE])
        host.build_helper = Mock(side_effect=lambda *_: (self.folder / "trace.json").write_text("[]"))
        row = p.invoke(host, self.folder, "1-private")
        host.build_helper.assert_called_once_with(p.PACKAGE, p.COMPILER, self.folder / "helpers" / p.COMPILER, 4)
        self.assertTrue(row["services"][p.asset.SERVICE]["hit"])
        self.assertFalse(row["services"][p.COMPILER]["hit"])
        host = self.host()
        host.HELPERS[p.PACKAGE].reverse()
        with self.assertRaisesRegex(RuntimeError, "order"):
            p.invoke(host, self.folder, "bad")

    def test_failure_never_finishes_a_stamp(self):
        host = self.host()
        host.build_helper = Mock(side_effect=RuntimeError("Swift failed"))
        with self.assertRaisesRegex(RuntimeError, "Swift failed"):
            p.invoke(host, self.folder, "0-cold")
        host.stamp.finish.assert_not_called()

    def artifacts(self, name, tag, marker=b"", trace=()):
        ready = self.folder / "helpers" / name
        ready.mkdir(parents=True, exist_ok=True)
        (ready / (name + ".exe")).write_bytes(b"MZ" + marker + b"\0")
        (self.folder / f"{tag}-{name}.trace.json").write_text(json.dumps(trace))

    def test_core_compilation_can_move_to_the_second_product(self):
        self.artifacts(p.asset.SERVICE, "x")
        self.artifacts(p.COMPILER, "x", trace=[
            {"ph": "X", "name": "Compile VoiceBlob.swift"},
            {"ph": "X", "name": "Compiling VoiceBlob.swift", "args": {"backtrace": "'Compile LoomCore (x86_64)'"}},
            {"ph": "X", "name": "Link LoomCompileService.exe (x86_64)"}])
        row = {"services": {p.asset.SERVICE: dict(hit=True, seconds=0), p.COMPILER: dict(hit=False, seconds=7)}}
        p.evidence(self.folder, "x", row, "public", b"optional")
        self.assertEqual((row["core_compiles"], row["links"], row["helper_seconds"]), (1, 1, 7))
        self.assertEqual(row["services"][p.COMPILER]["core_files"], 1)
        row["services"][p.COMPILER] = dict(hit=True, seconds=0)
        with self.assertRaisesRegex(RuntimeError, "no observed"):
            p.evidence(self.folder, "x", row, "public", b"optional")

    def test_whole_module_jobs_are_not_plans_or_other_modules(self):
        path = self.folder / "trace.json"
        tasks = [{"ph": "X", "name": "Planning Swift module LoomCore (x86_64)"},
                 {"ph": "X", "name": "Compiling LoomCoreAnimation"},
                 {"ph": "X", "name": "Emitting module for LoomCore"}]
        path.write_text(json.dumps(tasks))
        self.assertFalse(p.core_seen(p.events(path)))
        for job in [{"name": "Compiling LoomCore (x86_64)"},
                    {"name": "Compile", "args": {"commandLine": "swift -module-name LoomCore -c"}},
                    {"name": "SwiftCompile normal x86_64", "args": {"commandLine": "swift -module-name LoomCore -c"}}]:
            path.write_text(json.dumps({"traceEvents": [*tasks, {"ph": "X", **job}]}))
            self.assertTrue(p.core_seen(p.events(path)))

    def test_server_probe_must_link_and_disappear(self):
        marker = p.measure.PREFIX + b"asset_server"
        row = {"services": {p.asset.SERVICE: dict(hit=False, seconds=2), p.COMPILER: dict(hit=True, seconds=0)}}
        self.artifacts(p.COMPILER, "x")
        self.artifacts(p.asset.SERVICE, "x", marker)
        with self.assertRaisesRegex(RuntimeError, "relink"):
            p.evidence(self.folder, "x", row, "server", marker)
        self.artifacts(p.asset.SERVICE, "x", marker, [{"ph": "X", "name": "Link LoomAssetService.exe"}])
        p.evidence(self.folder, "x", row, "server", marker)
        with self.assertRaisesRegex(RuntimeError, "marker"):
            p.evidence(self.folder, "x", row, "undo-server", None)

    def test_pair_totals_and_paired_deltas_are_not_sums_of_medians(self):
        rows = []
        for case in p.TIMED:
            for v in p.REVS:
                for i, (a, b) in enumerate([(1, 8), (4, 1), (6, 6)], 1):
                    if v == "head":
                        a, b = 0, 7
                    rows.append(dict(case=case, variant=v, cycle=i, seconds=a+b+1, helper_seconds=a+b,
                                     fingerprint_seconds=1, links=1, core_compiles=1, services={
                                         p.asset.SERVICE: dict(hit=not a, seconds=a),
                                         p.COMPILER: dict(hit=False, seconds=b, links=1)}))
        report = p.summary(rows)["private"]
        self.assertEqual(report["base"]["pair"]["median"], 10)
        self.assertEqual(report["base_minus_head_seconds"]["pairs"], [2, -2, 5])
        self.assertEqual(report["head"][p.asset.SERVICE]["hits"], 3)
        with self.assertRaises(ValueError):
            p.summary(rows[:-1])

    @patch("pair_bench.subprocess.run")
    @patch("pair_bench.subprocess.check_output", return_value="wrong")
    def test_pin_check_precedes_all_edits(self, _, run):
        with self.assertRaises(RuntimeError):
            p.inputs(self.folder, "head")
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import asset_bench as a


FILES = {
    a.MANIFEST: b'''        .target(
            name: "LoomAssetHelper",
            dependencies: [
                .product(name: "LoomAssetClient", package: "Loom"),
            ]),
        .target(
            name: "LoomAssetHelperServer",
            dependencies: [
                "LoomAssetHelper",
            ]),
        .target(name: "LoomCMSHelperServer", dependencies: ["LoomAssetHelper"]),
''',
    a.CLIENT: b'''import LoomAssetClient
import LoomAssetWire
import PlatformServices
public extension IsolatedHelper { static let loomAssets = 0 }
extension LoomAssetServiceInterface.Operation { var isolatedID: Int { 1 } }
public enum IsolatedLoomAssets {}
public extension LoomAssetClient {}
''',
    a.ANSWER: b"import LoomAssetHelper\n        LoomAssetProcessor.answer(request.payload)\n",
}
RAW = a.measure.MIX + b"\n        CGPoint(x: p.x, y: q.y)\n    }\n"
BASE = {a.SERVICE, a.SERVER, "LoomAssetWire", "LoomAssetCore"}
COMPLETE = b"Build of product 'LoomAssetService' complete! (1.5s)\n"


class AssetBenchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.app = self.root / "t"
        self.package = self.app / "packages/LoomCompilerXPC"
        self.voice = self.app / "packages/Loom/Sources/LoomCore/VoiceBlob.swift"
        self.voice.parent.mkdir(parents=True)
        self.voice.write_bytes(RAW)
        self.server = self.package / a.ANSWER
        self.contract = self.package / "Sources/LoomAssetContract"
        self.logs = self.root / "a"
        for name, data in FILES.items():
            path = self.package / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

    def restored(self):
        self.assertEqual(self.voice.read_bytes(), RAW)
        for name, data in FILES.items():
            self.assertEqual((self.package / name).read_bytes(), data)
        self.assertFalse(self.contract.exists())

    def test_release_uses_native_compiler_events(self):
        stats = a.parse(["[1/5] Compiling LoomCoreAnimation Anim.swift",
                         "[2 / 5] Compiling LoomCore Input.swift",
                         "[3/5] Compiling LoomCore Output.swift",
                         "[4/5] Linking LoomCompileService.exe",
                         "[5/5] Linking LoomAssetService.exe", COMPLETE.decode()])
        self.assertEqual(stats["core_compiles"], 2)
        self.assertEqual(stats["links"], 1)
        self.assertEqual(stats["swift_seconds"], 1.5)
        with self.assertRaises(RuntimeError):
            a.parse(["Build of product 'Other' complete! (1.5s)"])

    def test_only_the_asset_server_loses_the_client_edge(self):
        with a.experiment(self.package, FILES) as answer:
            self.assertIn(b"import LoomAssetContract", answer)
            self.assertNotIn(b"import LoomAssetHelper", answer)
            source = (self.contract / "LoomAssetContract.swift").read_bytes()
            self.assertNotIn(b"LoomAssetClient", source)
            self.assertIn(b"public extension LoomAssetServiceInterface.Operation", source)
            client = (self.package / a.CLIENT).read_bytes()
            self.assertIn(b"@_exported import LoomAssetContract", client)
            self.assertIn(b"public enum IsolatedLoomAssets", client)
            self.assertNotIn(b"extension IsolatedHelper", client)
            manifest = (self.package / a.MANIFEST).read_bytes()
            self.assertEqual(manifest.count(b'"LoomAssetContract"'), 3)
            self.assertIn(b'LoomCMSHelperServer", dependencies: ["LoomAssetHelper"]', manifest)
        self.restored()

    def test_interrupted_measurement_restores_all_sources(self):
        def build(case, *_):
            if case == "private":
                self.assertIn(a.measure.PREFIX, self.voice.read_bytes())
                raise KeyboardInterrupt
            return {"compiles": {}, "links": 0}

        with self.assertRaises(KeyboardInterrupt), a.experiment(self.package, FILES) as answer:
            a.series(self.voice, RAW, self.server, answer, build)
        self.restored()

    def test_refuse_unknown_sources_and_existing_directory(self):
        with self.assertRaises(RuntimeError):
            a.checked_files(self.package)
        self.contract.mkdir()
        with self.assertRaises(FileExistsError), a.experiment(self.package, FILES):
            self.fail()
        self.assertTrue(self.contract.exists())

    def test_concurrent_edit_is_not_overwritten(self):
        with self.assertRaises(RuntimeError), a.replace(self.voice, RAW, b"probe"):
            self.voice.write_bytes(b"other")
        self.assertEqual(self.voice.read_bytes(), b"other")

    def test_link_inputs_check_exact_names(self):
        folder = self.root / "LoomAssetService.product"
        folder.mkdir()
        link = folder / "Objects.LinkFileList"
        for modules, variant in [(BASE | a.EDGE, "baseline"), (BASE | {a.CONTRACT}, "contract")]:
            link.write_text("\n".join(f'"D:\\release\\{name}.build\\File.swift.o"'
                                      for name in modules | {"LoomCoreAnimation"}))
            self.assertIn(a.SERVER, a.link_inputs(self.root, variant))
        with link.open("a") as stream:
            stream.write("\nD:/release/LoomCore.build/VoiceBlob.swift.o\n")
        with self.assertRaises(RuntimeError):
            a.link_inputs(self.root, "contract")

    @patch("measure.report")
    def test_build_error_does_not_create_a_result(self, _):
        with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 1)):
            with self.assertRaises(subprocess.CalledProcessError):
                a.sample(self.package, self.root, "contract", "cold", 0)
        self.assertFalse((self.root / "results.jsonl").exists())

    @patch("measure.report")
    def test_positive_control_needs_both_link_and_marker(self, _):
        folder = self.root / "b/x86_64-unknown-windows-msvc/release"
        folder.mkdir(parents=True)
        probe = a.measure.PREFIX + b"asset_server"
        exe = folder / "LoomAssetService.exe"
        product = folder / "LoomAssetService.product"
        product.mkdir()
        (product / "Objects.LinkFileList").write_text(
            "\n".join(f"D:/rel/{name}.build/Test.o" for name in BASE | {a.CONTRACT}))
        for i, (marker, link) in enumerate([(probe, False), (b"", True)]):
            def fake(argv, stdout, **kwargs):
                stdout.write(b"[1/2] Compiling LoomAssetHelperServer Server.swift\n")
                if link:
                    stdout.write(b"[2/2] Linking LoomAssetService.exe\n")
                stdout.write(COMPLETE)
                exe.write_bytes(b"MZ" + marker)
                return subprocess.CompletedProcess(argv, 0)
            with patch("subprocess.run", side_effect=fake), self.assertRaises(RuntimeError):
                a.sample(self.package, self.root, "contract", "server", i, probe)
        self.assertFalse((self.root / "results.jsonl").exists())

    @patch("measure.report")
    def test_core_can_build_for_a_tool_but_must_not_link_into_the_contract_service(self, _):
        release = self.root / "b/x86_64-unknown-windows-msvc/release"
        product = release / "LoomAssetService.product"
        product.mkdir(parents=True)
        (release / "LoomAssetService.exe").write_bytes(b"MZ")
        response = product / "Objects.LinkFileList"
        response.write_text("\n".join(f"D:/rel/{name}.build/Test.o" for name in BASE | {a.CONTRACT}))

        def fake(argv, stdout, **kwargs):
            stdout.write(b"[1/4] Compiling LoomCore AccessibilityAction.swift\n"
                         b"[2/4] Compiling loom_plans main.swift\n"
                         b"[3/4] Compiling LoomAssetHelperServer LoomAssetHelperService.swift\n"
                         b"[4/4] Linking LoomAssetService.exe\n" + COMPLETE)
            return subprocess.CompletedProcess(argv, 0)

        with patch("subprocess.run", side_effect=fake):
            row = a.sample(self.package, self.root, "contract", "cold", 0)
            self.assertEqual(row["core_compiles"], 1)
            self.assertFalse(row["core_linked"])
            with response.open("a") as file:
                file.write("\nD:/rel/LoomCore.build/AccessibilityAction.o\n")
            with self.assertRaisesRegex(RuntimeError, "Unexpected contract link inputs"):
                a.sample(self.package, self.root, "contract", "private", 1)
            self.assertEqual(len((self.root / "results.jsonl").read_text().splitlines()), 1)

    @patch("measure.report")
    def test_complete_matrix_uses_separate_caches_and_detects_server_edit(self, _):
        previous = {}

        def fake(argv, cwd, stdout, stderr):
            self.assertEqual(cwd, self.package)
            self.assertEqual(argv[:-1], [*a.FLAGS, "--scratch-path"])
            self.assertEqual(stderr, subprocess.STDOUT)
            scratch = Path(argv[-1])
            contract = self.contract.exists()
            self.assertEqual(scratch.parent.name, "contract" if contract else "baseline")
            release = scratch / "x86_64-unknown-windows-msvc/release"
            server = self.server.read_bytes()
            voice = self.voice.read_bytes()
            modules = set()
            if scratch not in previous:
                modules = BASE | ({a.CONTRACT} if contract else a.EDGE)
                folder = release / "LoomAssetService.product"
                folder.mkdir(parents=True)
                (folder / "Objects.LinkFileList").write_text(
                    "\n".join(f"D:/rel/{name}.build/Test.o" for name in modules))
            else:
                old_voice, old_server = previous[scratch]
                if voice != old_voice and not contract:
                    modules.add("LoomCore")
                if old_server != server:
                    modules.add(a.SERVER)
            previous[scratch] = voice, server
            if modules:
                for name in modules:
                    stdout.write(f"[1/2] Compiling {name} Source.swift\n".encode())
                stdout.write(b"[2/2] Linking LoomAssetService.exe\n")
                probe = a.measure.PREFIX + b"asset_server"
                marker = probe if probe in server else b""
                if not contract and a.measure.PREFIX + b"public_" in voice:
                    marker = voice.split(b'"')[1]
                (release / "LoomAssetService.exe").write_bytes(b"MZ" + marker)
            stdout.write(COMPLETE)
            return subprocess.CompletedProcess(argv, 0)

        with patch("measure.checked_source", return_value=(self.voice, RAW)), \
                patch("asset_bench.checked_files", return_value=FILES), \
                patch("subprocess.run", side_effect=fake):
            a.main(self.app, self.logs)
        self.restored()
        self.assertEqual(len(previous), 2)
        summary = json.loads((self.logs / "summary.json").read_text())
        for variant in ("baseline", "contract"):
            cases = summary[variant]["cases"]
            self.assertEqual(len(cases), 5)
            for case, stats in cases.items():
                self.assertEqual(stats["n"], 3)
                self.assertEqual(stats["core_compiles"], 3 if variant == "baseline" and case != "control" else 0)
                self.assertLessEqual(stats["low"], stats["median"])
                self.assertLessEqual(stats["median"], stats["high"])
            rows = (self.logs / variant / "results.jsonl").read_text().splitlines()
            self.assertEqual(len(rows), 19)
            self.assertTrue(json.loads(rows[-2])["server_marker"])
            self.assertFalse(json.loads(rows[-1])["server_marker"])


if __name__ == "__main__":
    unittest.main()

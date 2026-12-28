import ast
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from host_timing import Timeline, instrument, run_driver, driver_bytes, PHASES

FIXTURE = """import sys
def run(*args):
    print("original output", *args)
def inputs():
    run("swift", "--version")
def build_app():
    run("swift", "build")
def main():
    assert sys.argv[1:] == ["--engine", "sample", "--jobs", "4"]
    inputs()
    build_app()
    print("program.exe")
if __name__ == "__main__":
    main()
"""


class TimingTests(unittest.TestCase):
    def test_exact_accounting(self):
        t = Timeline(clock=iter([0, 2, 5, 7, 11, 14]).__next__)
        with t.span("main"):
            with t.span("one"):
                pass
            with t.span("two"):
                pass
        self.assertEqual(t.rows["main"], dict(calls=1, failed=0, wall_ns=14, self_ns=7))
        self.assertEqual(sum(row["self_ns"] for row in t.rows.values()), 14)

    def test_nested_failure_propagates_and_restores(self):
        scope = {}
        exec("def run(): raise RuntimeError('stop')\ndef main(): run()", scope)
        original = scope["run"]
        t = Timeline()
        with self.assertRaisesRegex(RuntimeError, "stop"):
            instrument(scope["main"], ["run"], t)
        self.assertIs(scope["run"], original)
        self.assertEqual(t.rows["main/run.other"]["failed"], 1)
        self.assertEqual(t.rows["main"]["failed"], 1)

    def test_worker_calls_are_not_double_counted(self):
        t = Timeline()
        f = t.wrap("work", lambda value: value + 1)
        with t.span("main"):
            with ThreadPoolExecutor(1) as pool:
                self.assertEqual(pool.submit(f, 4).result(), 5)
        self.assertEqual(list(t.rows), ["main"])

    def test_repeated_calls_aggregate(self):
        t = Timeline()
        f = t.wrap("run", lambda *args: 7)
        with t.span("main"):
            self.assertEqual(f("swift", "build"), 7)
            self.assertEqual(f("swift", "build"), 7)
        self.assertEqual(t.rows["main/run.swift_build"]["calls"], 2)
        self.assertEqual(sum(row["self_ns"] for row in t.rows.values()), t.rows["main"]["wall_ns"])

    def test_preserve_cli_output_and_argv(self):
        from contextlib import redirect_stdout
        from io import StringIO
        with tempfile.TemporaryDirectory() as folder:
            driver = Path(folder) / "build.py"
            driver.write_text(FIXTURE)
            args = ["--engine", "sample", "--jobs", "4"]
            baseline = subprocess.check_output([sys.executable, "-B", str(driver), *args], text=True)
            t, out = Timeline(), StringIO()
            argv, path = sys.argv[:], sys.path[:]
            with redirect_stdout(out):
                run_driver(driver, args, t, ["run", "inputs", "build_app"])
            self.assertEqual(out.getvalue(), baseline)
            self.assertEqual(sys.argv, argv)
            self.assertEqual(sys.path, path)
            self.assertEqual(set(t.rows), {"main", "main/inputs", "main/inputs/run.swift_version",
                                          "main/build_app", "main/build_app/run.swift_build"})
            self.assertEqual(sum(row["self_ns"] for row in t.rows.values()), t.rows["main"]["wall_ns"])

    def test_cli_exit_status_restored(self):
        fixture = "import sys\ndef main(): sys.exit(7)\n"
        with tempfile.TemporaryDirectory() as folder:
            driver = Path(folder) / "build.py"
            driver.write_text(fixture)
            t = Timeline()
            argv, path = sys.argv[:], sys.path[:]
            with self.assertRaises(SystemExit) as error:
                run_driver(driver, [], t, [])
            self.assertEqual(error.exception.code, 7)
            self.assertEqual(sys.argv, argv)
            self.assertEqual(sys.path, path)
            self.assertEqual(t.rows["main"]["failed"], 1)

    def test_unknown_driver_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "build.py"
            file.write_text(FIXTURE)
            with self.assertRaisesRegex(ValueError, "Unrecognized"):
                driver_bytes(file)

    def test_pinned_source_names_and_guard(self):
        path = Path(__file__).with_name("build.pinned.py")
        if not path.exists():
            self.skipTest("supply pinned build.py as build.pinned.py for source audit")
        driver_bytes(path)
        module = ast.parse(path.read_text())
        names = {node.name for node in module.body if isinstance(node, ast.FunctionDef)}
        imported = {alias.asname or alias.name for node in module.body if isinstance(node, ast.ImportFrom)
                    for alias in node.names}
        self.assertTrue(set(PHASES) <= names | imported)
        self.assertFalse(any(isinstance(node, ast.Name) and node.id == "__name__"
                             for stmt in module.body[:-1] for node in ast.walk(stmt)))
        self.assertEqual(ast.unparse(module.body[-1]), "if __name__ == '__main__':\n    main()")


if __name__ == "__main__":
    unittest.main()

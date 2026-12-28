"""Opt-in full TelegramHost timing for #4163; not the production driver."""
import argparse
from contextlib import contextmanager
from functools import wraps
import hashlib
import json
import os
from pathlib import Path
import runpy
import sys
import threading
import time

# Pinned client 5dd6cfac04f84e73e50e4a6a3547b0b598a7a09b, build.py only.
DRIVER_SHA256 = "e70ab376339dd8ad95a23a45fb0dfb3f160aacecb72cc688e00b981eff72b225"
PHASES = (
    "inputs", "engine_library", "window_library", "call_engine",
    "speech_library", "rust_library", "build_app", "products",
    "build_helpers", "fingerprints", "build_ffmpeg", "build_helper",
    "place_helpers", "copy_swift_runtime", "place_resources",
    "copy_plane", "app_information", "windows_resource", "copy_data", "run",
)


class Timeline:
    def __init__(self, clock=time.perf_counter_ns):
        self.clock = clock
        self.owner = threading.get_ident()
        self.stack = []
        self.rows = {}

    @contextmanager
    def span(self, name):
        start = self.clock()
        self.stack.append([name, 0])
        key = "/".join(frame[0] for frame in self.stack)
        failed = True
        try:
            yield
            failed = False
        finally:
            elapsed = self.clock() - start
            _, children = self.stack.pop()
            if self.stack:
                self.stack[-1][1] += elapsed
            row = self.rows.setdefault(key, dict(calls=0, failed=0, wall_ns=0, self_ns=0))
            row["calls"] += 1
            row["failed"] += failed
            row["wall_ns"] += elapsed
            row["self_ns"] += elapsed - children

    def wrap(self, name, function):
        @wraps(function)
        def measured(*args, **kwargs):
            # Worker waits are already included in the corresponding main-thread
            # parent. No thread time is added to the wall total.
            if threading.get_ident() != self.owner:
                return function(*args, **kwargs)
            label = name
            if name == "run":
                if args[:2] == ("swift", "build"):
                    label = "run.swift_build"
                elif args[:2] == ("swift", "--version"):
                    label = "run.swift_version"
                else:
                    label = "run.other"
            with self.span(label):
                return function(*args, **kwargs)
        return measured


def instrument(main, names, timeline):
    namespace = main.__globals__
    originals = {name: namespace[name] for name in names}
    if not all(callable(value) for value in originals.values()):
        raise TypeError("A pinned driver phase is not callable")
    try:
        namespace.update({name: timeline.wrap(name, f) for name, f in originals.items()})
        with timeline.span("main"):
            return main()
    finally:
        namespace.update(originals)


def driver_bytes(path):
    raw = path.read_bytes()
    normalized = raw.replace(b"\r\n", b"\n")
    if hashlib.sha256(normalized).hexdigest() != DRIVER_SHA256:
        raise ValueError("Unrecognized build.py: review phase names and pin before measuring")
    return hashlib.sha256(raw).hexdigest()


def run_driver(driver, build_args, timeline, names=PHASES):
    # Match a direct script invocation's argv, working directory (set by the
    # caller) and module search path. Only the final __main__ guard is deferred.
    argv, path = sys.argv, sys.path[:]
    sys.argv = [str(driver), *build_args]
    sys.path[0] = str(driver.parent)
    try:
        start = time.perf_counter_ns()
        namespace = runpy.run_path(str(driver), run_name="_host_timing")
        load_ns = time.perf_counter_ns() - start
        instrument(namespace["main"], names, timeline)
        return load_ns
    finally:
        sys.argv = argv
        sys.path[:] = path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--engine", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()
    root, engine, output = (path.resolve() for path in (args.checkout, args.engine, args.output))
    if args.jobs < 1 or not engine.is_dir() or not output.parent.is_dir():
        parser.error("positive jobs, staged engine and existing output directory required")
    if output.exists() or output.is_relative_to(root) or output.is_relative_to(engine):
        parser.error("new output file must be outside both source trees")
    driver = root / "packages/TelegramHost/build.py"
    digest = driver_bytes(driver)
    timeline = Timeline()
    os.chdir(root)
    status = "failed"
    load_ns = None
    try:
        load_ns = run_driver(driver, ["--engine", str(engine), "--jobs", str(args.jobs)], timeline)
        status = "returned"
    finally:
        # No arguments, absolute paths, environment, or raw child output are
        # persisted. Let the original exception/exit status propagate.
        result = dict(driver_sha256=digest, expected_normalized_sha256=DRIVER_SHA256,
                      jobs=args.jobs, status=status, load_ns=load_ns, phases=timeline.rows)
        try:
            with output.open("x", encoding="utf-8") as file:
                json.dump(result, file, indent=2, sort_keys=True)
                file.write("\n")
        except OSError as error:
            if status == "returned":
                raise
            print("Timing output could not be written:", type(error).__name__, file=sys.stderr)


if __name__ == "__main__":
    main()

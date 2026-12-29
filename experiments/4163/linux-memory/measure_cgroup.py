#!/usr/bin/env python3
"""Measure one command in its existing, dedicated Linux cgroup v2.

Does not create/configure cgroups, change jobs, edit source, or start a build
unless an explicit command is supplied. A fresh scope per trial is required.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import subprocess
import time


def cgroup_path(proc=Path("/proc/self/cgroup"), mount=Path("/sys/fs/cgroup")):
    paths = [line[3:] for line in proc.read_text().splitlines()
             if line.startswith("0::")]
    if len(paths) != 1 or not paths[0].startswith("/"):
        raise ValueError("unified cgroup v2 membership required")
    root = mount.resolve()
    scope = (root / paths[0].lstrip("/")).resolve()
    if not scope.is_relative_to(root) or not scope.is_dir():
        raise ValueError("cgroup membership not visible from mount")
    if not (scope / "cgroup.controllers").is_file():
        raise ValueError("cgroup v2 controllers unavailable")
    return scope


def read_number(path):
    return int(path.read_text().strip())


def optional_number(path):
    return read_number(path) if path.exists() else None


def key_values(path):
    if not path.exists():
        return None
    return {key: int(value) for key, value in
            (line.split() for line in path.read_text().splitlines())}


def pressure(path):
    if not path.exists():
        return None
    return {parts[0]: int(next(x[6:] for x in parts[1:] if x.startswith("total=")))
            for parts in (line.split() for line in path.read_text().splitlines())}


def limits(scope):
    return {name: (scope / name).read_text().strip()
            for name in ("memory.max", "memory.swap.max", "cpu.max")}


def require_dedicated(scope, pid, expected):
    if limits(scope)["memory.max"] != str(expected):
        raise ValueError("scope has different memory.max than the trial expects")
    # An exclusive leaf prevents attribution to a shell, service, or other job.
    if set((scope / "cgroup.procs").read_text().split()) != {str(pid)}:
        raise ValueError("scope needs only the measurement wrapper before launching")
    if any(p.is_dir() for p in scope.iterdir()):
        raise ValueError("scope must be a leaf cgroup before launching")


def snapshot(scope):
    stat = key_values(scope / "memory.stat")
    if stat is None:
        raise ValueError("memory.stat unavailable")
    return {
        "current": read_number(scope / "memory.current"),
        "peak": read_number(scope / "memory.peak"),
        "swap_current": read_number(scope / "memory.swap.current"),
        "swap_peak": optional_number(scope / "memory.swap.peak"),
        "events": key_values(scope / "memory.events"),
        "swap_events": key_values(scope / "memory.swap.events"),
        "pressure_us": pressure(scope / "memory.pressure"),
        "stat": {key: stat.get(key) for key in
                 ("pgmajfault", "pgscan", "pgsteal", "pswpin", "pswpout",
                  "zswpin", "zswpout")},
    }


def counter_delta(before, after):
    if before is None or after is None:
        return None
    result = {}
    for key in before.keys() | after.keys():
        a, b = before.get(key), after.get(key)
        if a is None or b is None:
            result[key] = None
        elif b < a:
            raise ValueError(f"non-monotonic counter: {key}")
        else:
            result[key] = b - a
    return result


def record(scope, expected, command, log, pid=None, runner=subprocess.run,
           clock=time.monotonic):
    pid = os.getpid() if pid is None else pid
    require_dedicated(scope, pid, expected)
    limit_before = limits(scope)
    affinity = sorted(os.sched_getaffinity(0))
    before = snapshot(scope)
    if before["events"] is None:
        raise ValueError("memory.events unavailable")
    start = clock()
    status = runner(command, stdout=log, stderr=subprocess.STDOUT, check=False).returncode
    elapsed = clock() - start
    after = snapshot(scope)
    if after["events"] is None:
        raise ValueError("memory.events unavailable after measurement")
    require_dedicated(scope, pid, expected)
    if limit_before != limits(scope):
        raise ValueError("scope limits changed during measurement")
    if affinity != sorted(os.sched_getaffinity(0)):
        raise ValueError("wrapper CPU affinity changed during measurement")
    # Peak values are absolute scope lifetime high-water marks. No subtraction.
    peak_observed = after["peak"] > before["peak"]
    if after["peak"] < before["peak"]:
        raise ValueError("memory.peak decreased during trial")
    if before["swap_peak"] is not None and after["swap_peak"] is not None:
        if after["swap_peak"] < before["swap_peak"]:
            raise ValueError("memory.swap.peak decreased during trial")
    delta = {key: counter_delta(before[key], after[key]) for key in
             ("events", "swap_events", "pressure_us", "stat")}
    return {
        "schema": 1, "command": command, "limits": limit_before,
        "affinity": affinity, "kernel": platform.release(),
        "wall_seconds": elapsed, "status": status,
        "before": before, "after": after, "delta": delta,
        "new_memory_peak_observed": peak_observed,
        "scope_peak_bytes": after["peak"] if peak_observed else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--memory-max-bytes", type=int, required=True)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--result", type=Path, required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if args.memory_max_bytes <= 0 or not command:
        parser.error("positive memory limit and explicit command required")
    if platform.system() != "Linux":
        parser.error("Linux only")
    with args.result.open("x") as result, args.log.open("x") as log:
        try:
            data = record(cgroup_path(), args.memory_max_bytes, command, log)
        except (OSError, ValueError) as exc:
            # Fail closed, don't let a malformed scope produce a valid result.
            json.dump({"schema": 1, "valid": False, "error": str(exc)}, result)
            result.write("\n")
            return 2
        json.dump({"valid": True, **data}, result, indent=2)
        result.write("\n")
    return 0 if data["status"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

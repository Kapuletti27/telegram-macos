#!/usr/bin/env python3
"""Measure one command in its existing, dedicated Linux cgroup v2.

Does not create/configure cgroups, change jobs, edit source, or start a build
unless an explicit command is supplied. A fresh scope per trial is required.
"""
import argparse
from contextlib import contextmanager
import ctypes
import json
import os
from pathlib import Path
import platform
import select
import signal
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
            for name in ("memory.max", "memory.swap.max", "cpu.max",
                         "memory.high", "memory.oom.group")}


def check_events(sample):
    events = sample["events"]
    if not events or not {"oom", "oom_kill"} <= events.keys():
        raise ValueError("memory.events unavailable or missing OOM counters")


def check_outputs(paths, checkout):
    # TelegramHost's unchanged.py fingerprints even untracked files.
    if any(path.resolve().is_relative_to(checkout.resolve()) for path in paths):
        raise ValueError("store logs and results outside the source checkout")


def require_dedicated(scope, pid, expected):
    if limits(scope)["memory.max"] != str(expected):
        raise ValueError("scope has different memory.max than the trial expects")
    # An exclusive leaf prevents attribution to a shell, service, or other job.
    if set((scope / "cgroup.procs").read_text().split()) != {str(pid)}:
        raise ValueError("scope needs only the measurement wrapper at the trial boundary")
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


@contextmanager
def adopt_trial_children():
    """This single-threaded measurement process must start without children."""
    try:
        os.waitid(os.P_ALL, 0, os.WEXITED | os.WNOHANG | os.WNOWAIT)
    except ChildProcessError:
        pass
    else:
        raise ValueError("measurement wrapper already has children")
    prctl = ctypes.CDLL(None, use_errno=True).prctl
    # Linux PR_GET_CHILD_SUBREAPER and PR_SET_CHILD_SUBREAPER.
    previous = ctypes.c_int()
    if prctl(37, ctypes.byref(previous), 0, 0, 0) or prctl(36, 1, 0, 0, 0):
        raise OSError(ctypes.get_errno(), "cannot adopt trial descendants")
    try:
        yield
    finally:
        if prctl(36, previous.value, 0, 0, 0):
            raise OSError(ctypes.get_errno(), "cannot restore subreaper flag")


def reap_detached(scope):
    """Reap only adopted children in the trial leaf, including new sessions."""
    total = 0
    end = time.monotonic() + 15
    # Reaping one generation can transfer its children to the wrapper.
    # Read membership again only after reaping a generation. The
    # independent final leaf check is mandatory.
    for _ in range(32):
        start = total
        members = set(map(int, (scope / "cgroup.procs").read_text().split()))
        for pid in members - {os.getpid()}:
            try:
                fd = os.pidfd_open(pid)
            except ProcessLookupError:
                continue
            try:
                # waitid rejects nonchildren. The descriptor pins the same
                # task for the ownership check, signal and final wait.
                try:
                    exited = os.waitid(os.P_PIDFD, fd, os.WEXITED | os.WNOHANG | os.WNOWAIT)
                except ChildProcessError:
                    continue
                if exited is None:
                    try:
                        signal.pidfd_send_signal(fd, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    if not select.select([fd], [], [], max(0, end - time.monotonic()))[0]:
                        raise ValueError("trial descendant did not exit")
                os.waitid(os.P_PIDFD, fd, os.WEXITED)
                total += 1
            finally:
                os.close(fd)
        # cgroup.procs omits exited children. Drain their wait records,
        # including any intermediate parent whose exit moved a worker here.
        while True:
            try:
                done = os.waitid(os.P_ALL, 0, os.WEXITED | os.WNOHANG)
            except ChildProcessError:
                return total
            if done is None:
                break
            total += 1
        if total == start:
            raise ValueError("live child not accounted for in the trial leaf")
    raise ValueError("trial descendant depth exceeded")


def bounded_run(command, log, seconds, evidence, scope):
    """Keep the measuring parent alive to read final counters on expiry."""
    if seconds <= 0:
        raise ValueError("positive deadline required")
    evidence.update(timeout_seconds=seconds, timed_out=False)
    with adopt_trial_children(), subprocess.Popen(
            command, stdout=log, stderr=subprocess.STDOUT, start_new_session=True) as child:
        try:
            return child.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            # Stop the driver alone. Killing its whole group concurrently
            # can leave an intermediate parent exiting while its detached
            # children still belong to it. Wait for adoption at each level.
            evidence["timed_out"] = True
            child.kill()
            status = child.wait()
            evidence["reaped_descendants"] = reap_detached(scope)
            return status


def record(scope, expected, command, log, pid=None, runner=subprocess.run,
           clock=time.monotonic, evidence=None, timeout_seconds=None):
    evidence = {} if evidence is None else evidence
    pid = os.getpid() if pid is None else pid
    require_dedicated(scope, pid, expected)
    limit_before = limits(scope)
    affinity = sorted(os.sched_getaffinity(0))
    before = snapshot(scope)
    evidence.update(scope=str(scope), limits=limit_before, affinity=affinity, before=before)
    check_events(before)
    start = clock()
    if timeout_seconds is None:
        status = runner(command, stdout=log, stderr=subprocess.STDOUT, check=False).returncode
    else:
        status = bounded_run(command, log, timeout_seconds, evidence, scope)
    elapsed = clock() - start
    evidence.update(status=status, wall_seconds=elapsed)
    after = snapshot(scope)
    evidence.update(after=after)
    check_events(after)
    if evidence.get("timed_out"):
        evidence["remaining_members"] = len(
            set((scope / "cgroup.procs").read_text().split()) - {str(pid)})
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
        "schema": 1, "command": command, "kernel": platform.release(),
        **evidence, "delta": delta,
        "new_memory_peak_observed": peak_observed,
        "scope_peak_bytes": after["peak"] if peak_observed else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--memory-max-bytes", type=int, required=True)
    parser.add_argument("--timeout-seconds", type=int)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--result", type=Path, required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if args.memory_max_bytes <= 0 or not command:
        parser.error("positive memory limit and explicit command required")
    if platform.system() != "Linux":
        parser.error("Linux only")
    try:
        for parent in Path(__file__).resolve().parents:
            if (parent / ".git").exists():
                check_outputs([args.log, args.result], parent)
                break
    except ValueError as exc:
        parser.error(str(exc))
    evidence = {}
    with args.result.open("x") as result, args.log.open("x") as log:
        try:
            data = record(cgroup_path(), args.memory_max_bytes, command, log,
                          evidence=evidence, timeout_seconds=args.timeout_seconds)
        except (OSError, ValueError) as exc:
            json.dump({"schema": 1, "valid": False, "command": command,
                       "error": str(exc), **evidence}, result)
            result.write("\n")
            return 2
        json.dump({"valid": True, **data}, result, indent=2)
        result.write("\n")
    return 0 if data["status"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

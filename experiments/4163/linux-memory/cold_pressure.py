"""Exploratory clean SwiftPM app build under memory pressure (#4163).

Requires a completed, unchanged full Debug TelegramHost baseline and staged
engine. Uses the stock --only-app driver, with ready helpers and native
libraries shared from that baseline, but no SwiftPM app objects or stamp.
No production code or default is changed.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import sys

from measure_cgroup import check_outputs
from warm_builds import HERE, HOST, HIT, MARK, checked, emit, environment, tail

GIB = 1024 ** 3
MAX = 8 * GIB
HIGH = 3 * GIB
# One 210-minute step: 2 x (95 min compile + 3 min control), 14 min margin.
COLD_SECONDS = 95 * 60
CONTROL_SECONDS = 3 * 60
# Report pressure rather than treating a configured cap as pressure.
MIN_FULL_US = 1_000_000
PYTHON = "/usr/bin/python3"


def jobs_order(jobs):
    checked(jobs >= 4, "need four or more available CPUs")
    return (jobs, jobs // 2)


def helpers_digest(folder):
    """Content and modes, not traversal order or the copy's inode/ctime."""
    checked(folder.is_dir() and not folder.is_symlink(), "missing ready helpers")
    digest = hashlib.sha256()
    for p in sorted(folder.rglob("*")):
        checked(not p.is_symlink(), "unexpected symlink in ready helpers")
        info = p.stat()
        digest.update(os.fsencode(str(p.relative_to(folder))) + b"\0")
        digest.update(str(stat.S_IMODE(info.st_mode)).encode() + b"\0")
        if p.is_file():
            with p.open("rb") as f:
                digest.update(hashlib.file_digest(f, "sha256").digest())
        else:
            checked(p.is_dir(), "unexpected helper file type")
    return digest.hexdigest()


def prepare(scratch, helpers, fingerprint):
    checked(not scratch.exists() and not scratch.is_symlink(), "scratch already exists")
    scratch.mkdir()
    shutil.copytree(helpers, scratch / "helpers")
    checked(set(p.name for p in scratch.iterdir()) == {"helpers"}, "scratch is not clean")
    checked(helpers_digest(scratch / "helpers") == fingerprint, "helper copy mismatch")


def app_snapshot(scratch):
    record_path = scratch / "last-build.json"
    record = json.loads(record_path.read_bytes())
    program = Path(record["program"]).resolve()
    checked(program.is_relative_to(scratch.resolve()) and program.name == "Telegram"
            and program.is_file() and os.access(program, os.X_OK), "wrong app output")
    checked(record["inputs"] and record["outputs"] and record["folders"], "incomplete stamp")
    with program.open("rb") as f:
        checked(f.read(4) == b"\x7fELF", "not a Linux executable")
    return dict(program=str(program), size=program.stat().st_size, mtime=program.stat().st_mtime_ns,
                stamp=hashlib.sha256(record_path.read_bytes()).hexdigest(),
                stamp_mtime=record_path.stat().st_mtime_ns, inputs=record["inputs"],
                outputs=record["outputs"])


def result_summary(report, status, unit, command, deadline=None):
    checked(report.get("valid") is True, "invalid measurement")
    if deadline is not None:
        checked(report.get("timeout_seconds") == deadline and
                type(report.get("timed_out")) is bool, "missing or wrong deadline")
    timed_out = report.get("timed_out", False)
    if timed_out:
        checked(deadline is not None and report["wall_seconds"] >= deadline and
                report["status"] == -signal.SIGKILL, "inconsistent deadline evidence")
    checked(Path(report["scope"]).name == unit and report["command"] == command, "wrong trial")
    limits = report["limits"]
    checked((limits["memory.max"], limits["memory.high"], limits["memory.swap.max"]) ==
            (str(MAX), str(HIGH), "0"), "incorrect memory policy")
    checked(limits["cpu.max"].split()[0] == "max", "unexpected CPU quota")
    delta = report["delta"]
    events, pressure = delta["events"], delta["pressure_us"]
    checked(events is not None and {"high", "max", "oom", "oom_kill"} <= events.keys(),
            "missing memory event counters")
    checked(pressure is not None and {"some", "full"} <= pressure.keys(),
            "missing PSI data")
    checked(report["after"]["swap_current"] == 0 and report["after"]["swap_peak"] in (0, None),
            "swap observed")
    checked(status == int(report["status"] != 0), "supervisor/child status mismatch")
    oom = bool(events["oom"] or events["oom_kill"] or events.get("oom_group_kill", 0))
    checked(not (report["status"] == 0 and oom), "successful command had OOM events")
    checked(report["scope_peak_bytes"] is not None and report["wall_seconds"] > 0,
            "missing peak or elapsed time")
    return dict(seconds=report["wall_seconds"], peak_bytes=report["scope_peak_bytes"],
                timed_out=timed_out, status=report["status"], high=events["high"], max=events["max"],
                oom=oom, some_us=pressure["some"], full_us=pressure["full"],
                pressure_reached=bool((events["high"] or events["max"]) and
                                      pressure["full"] >= MIN_FULL_US),
                controls=(limits, report["affinity"], report["kernel"]))


def measure(root, folder, label, cmd, env):
    unit = f"tg4163-cold-{os.getpid()}-{label}.service"
    log, result = folder / (label + ".log"), folder / (label + ".json")
    deadline = COLD_SECONDS if label.endswith("-cold") else CONTROL_SECONDS
    if label == "cleanup-check":
        deadline = 5
    service = ["sudo", "-n", "systemd-run", "--wait", "--pipe", "--collect", "--quiet",
               "--service-type=exec", "--unit", unit, "--working-directory", str(root),
               "--uid", str(os.getuid()), "--gid", str(os.getgid()), "-p", "CPUWeight=100",
               "-p", f"MemoryMax={MAX}", "-p", f"MemoryHigh={HIGH}", "-p", "MemorySwapMax=0",
               "/usr/bin/env", "-i", *(f"{k}={v}" for k, v in env.items()),
               PYTHON, "-B", str(HERE / "measure_cgroup.py"),
               "--timeout-seconds", str(deadline),
               "--memory-max-bytes", str(MAX), "--log", str(log), "--result", str(result),
               "--", *cmd]
    emit("cold_start", label=label, deadline=deadline, free_bytes=shutil.disk_usage(folder).free)
    status = subprocess.run(service, check=False).returncode
    try:
        raw = result.read_text() if result.is_file() else ""
        emit("cold_response", label=label, supervisor=status, raw=raw)
        summary = result_summary(json.loads(raw), status, unit, cmd, deadline)
        if status:
            tail(log)
        return summary, log.read_text(errors="replace")
    except Exception:
        tail(log)
        raise


def qualify_cleanup(root, folder):
    """Exercise expiry and mixed sessions before spending time on Swift."""
    worker = "import time; data = bytearray(16 * 1024**2); print('ready', flush=True); time.sleep(60)"
    parent = f"""
import subprocess, sys, time
subprocess.Popen([sys.executable, "-B", "-c", {worker!r}], start_new_session=True)
time.sleep(60)
"""
    driver = f"""
import subprocess, sys, time
subprocess.Popen([sys.executable, "-B", "-c", {parent!r}])
time.sleep(60)
"""
    report, log = measure(root, folder, "cleanup-check", [PYTHON, "-B", "-c", driver],
                          environment())
    raw = json.loads((folder / "cleanup-check.json").read_text())
    checked(report["timed_out"] and not report["oom"] and log.strip() == "ready",
            "mixed-session deadline not exercised")
    checked(raw["reaped_descendants"] == 2 and raw["remaining_members"] == 0,
            "mixed-session trial did not drain")
    emit("cold_cleanup_qualified", reaped=raw["reaped_descendants"], **report)


def compare(root, folder, scratch, helpers, cmd, env, jobs, run=measure):
    fingerprint = helpers_digest(helpers)
    samples, inputs, controls = [], None, None
    for count in jobs_order(jobs):
        prepare(scratch, helpers, fingerprint)
        argv = [*cmd, "--jobs", str(count)]
        report, log = run(root, folder, f"{count}-cold", argv, env)
        actual = report["controls"]
        if controls is None:
            controls = actual
        checked(actual == controls and len(actual[1]) == jobs, "worker changed")
        checked(helpers_digest(scratch / "helpers") == fingerprint and
                helpers_digest(helpers) == fingerprint, "helper bytes changed")
        if report["status"] != 0:
            checked(report["oom"] or report["timed_out"], "non-OOM build failure; stop comparison")
            checked(not (scratch / "last-build.json").exists(), "failed build left success stamp")
            outcome = "timeout" if report["timed_out"] else "oom"
            samples.append(dict(jobs=count, outcome=outcome, **report))
        else:
            checked(HIT not in log.splitlines() and "Linking Telegram" in log,
                    "cold trial did not link Telegram")
            before = app_snapshot(scratch)
            if inputs is None:
                inputs = before["inputs"]
            checked(before["inputs"] == inputs, "cold input fingerprints differ")
            control, control_log = run(root, folder, f"{count}-control", argv, env)
            checked(control["controls"] == controls and control["status"] == 0 and
                    not control["oom"] and HIT in control_log.splitlines() and
                    app_snapshot(scratch) == before and
                    helpers_digest(scratch / "helpers") == fingerprint, "invalid no-change control")
            samples.append(dict(jobs=count, outcome="built", control_seconds=control["seconds"],
                                output=before, **report))
        emit("cold_verified", **samples[-1])
        # Only the fresh trial directory created by prepare is removed; the
        # original full baseline, helper cache, logs and results are preserved.
        # Keep the last successful output available for an offline sample.
        if count != jobs_order(jobs)[-1]:
            shutil.rmtree(scratch)
    checked(helpers_digest(helpers) == fingerprint, "baseline helpers changed")
    emit("cold_exploratory", samples=samples, conclusion="single pair; no speed-up claim")
    return samples


def main(root, engine, folder):
    checked(os.getuid() > 0 and os.getenv("GITHUB_ACTIONS") == "true", "hosted runner only")
    checked(root.is_dir() and engine.is_dir(), "missing pinned source or stage")
    for tree in (root, engine, HERE.parents[2]):
        check_outputs([folder], tree)
    # Keep the existing baseline; require room for at least its allocated
    # size plus 2 GiB margin. This is a conservative disk preflight, not a
    # guarantee that all compilers will fit.
    baseline_bytes = int(subprocess.check_output(["du", "-s", "-B1",
        str(root / HOST / ".build")], text=True).split()[0])
    checked(shutil.disk_usage(folder.parent).free >= baseline_bytes + 2 * GIB,
            "insufficient disk space beside prepared baseline")
    folder.mkdir()
    scratch = folder / "scratch"
    helpers = root / HOST / ".build/helpers"
    env = environment()
    jobs = int(subprocess.check_output([PYTHON, "-B", "-c",
        "import build; print(build.default_jobs())"], cwd=root / HOST, env=env))
    checked(jobs == len(os.sched_getaffinity(0)), "driver/affinity mismatch")
    baseline = app_snapshot(root / HOST / ".build")
    checked(MARK not in (root / "packages/ChatListUI/Sources/ChatListUI/ChatListRow.swift").read_bytes(),
            "unexpected warm-edit marker in source")
    subprocess.run(["git", "diff", "--exit-code", "--ignore-submodules=all"], cwd=root, check=True)
    # Establish the same input environment and prove the prepared baseline
    # is a no-change hit before creating a clean scratch directory.
    cmd = [PYTHON, "-B", str(HOST / "build.py"), "--engine", str(engine)]
    control = subprocess.run(cmd, cwd=root, env=env, capture_output=True, text=True, check=True)
    checked(HIT in control.stdout.splitlines() and app_snapshot(root / HOST / ".build") == baseline,
            "baseline not stable")
    emit("cold_baseline", app=baseline, jobs=jobs, high=HIGH, max=MAX)
    compare(root, folder, scratch, helpers,
            [*cmd, "--only-app", "--scratch", str(scratch)], env, jobs)
    subprocess.run(["git", "diff", "--exit-code", "--ignore-submodules=all"], cwd=root, check=True)


if __name__ == "__main__":
    main(*(Path(v).resolve() for v in sys.argv[1:]))

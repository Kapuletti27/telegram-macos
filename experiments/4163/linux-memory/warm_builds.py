"""Compare only parallelism on the real Linux TelegramHost build driver (#4163)."""
import hashlib
import json
import mmap
import os
from pathlib import Path
import statistics
import subprocess
import sys
import time

from measure_cgroup import check_outputs
from qualify import BUDGET, HERE

ROW = Path("packages/ChatListUI/Sources/ChatListUI/ChatListRow.swift")
HOST = Path("packages/TelegramHost")
STAMP = HOST / ".build/last-build.json"
OLD = b"        self.rowHeight = height\n"
MARK = b"TG4163_PRIVATE_SCREEN_PROBE_97C1"
NEW = b'        self.rowHeight = Swift.withExtendedLifetime("' + MARK + b'") { height }\n'
HIT = "Nothing changed since the last build"


def emit(event, **details):
    print("TG4163", json.dumps(dict(event=event, **details), sort_keys=True), flush=True)


def checked(ok, reason):
    if not ok:
        raise ValueError(reason)


def environment():
    # Exclude Actions variables and changing systemd invocation identifiers.
    keep = ("HOME", "PATH", "USER", "LOGNAME", "CARGO_HOME", "RUSTUP_HOME",
            "LD_LIBRARY_PATH", "SWIFTLY_HOME_DIR", "SWIFTLY_BIN_DIR")
    return {k: os.environ[k] for k in keep if k in os.environ} | {
        "LANG": "C.UTF-8", "CARGO_INCREMENTAL": "0", "CARGO_NET_RETRY": "4",
        "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "url.https://github.com/.insteadOf",
        "GIT_CONFIG_VALUE_0": "git@github.com:"}


def variant(original):
    checked(original.count(OLD) == 1 and MARK not in original, "unexpected row implementation")
    return original.replace(OLD, NEW)


def plan(jobs):
    checked(jobs > 1, "need at least two available CPUs")
    small = jobs // 2
    for pair in range(3):
        for count in ((small, jobs) if pair % 2 == 0 else (jobs, small)):
            for phase in ("edit", "undo", "control"):
                yield pair, count, phase


def snapshot(root):
    stamp = root / STAMP
    record = json.loads(stamp.read_bytes())
    program = Path(record["program"]).resolve()
    checked(program.name == "Telegram" and os.access(program, os.X_OK)
            and program.is_relative_to((root / HOST / ".build").resolve()),
            "missing Telegram executable or unexpected path")
    checked(record["inputs"] and record["outputs"] and record["folders"], "incomplete stamp")
    with program.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as binary:
        checked(binary[:4] == b"\x7fELF", "not a Linux executable")
        marker = binary.find(MARK) >= 0
    return dict(program=str(program), marker=marker, size=program.stat().st_size,
                mtime=program.stat().st_mtime_ns, stamp_mtime=stamp.stat().st_mtime_ns,
                stamp=hashlib.sha256(stamp.read_bytes()).hexdigest(),
                inputs=record["inputs"], outputs=record["outputs"])


def verify_phase(phase, before, after, log):
    checked(after["program"] == before["program"], "executable path changed")
    checked(after["marker"] == (phase == "edit"), "stale or missing screen marker")
    if phase == "control":
        checked(HIT in log.splitlines() and before == after, "no-change cache miss")
    else:
        checked(HIT not in log.splitlines(), "stale cache hit on a source edit")
        checked(before["marker"] != after["marker"] and before["inputs"] != after["inputs"]
                and before["outputs"] != after["outputs"], "edit did not rebuild the program")


def tail(log):
    if log.exists():
        lines = log.read_text(errors="replace").splitlines()
        errors = [line for line in lines if "error:" in line.lower()][:20]
        for line in errors + lines[-24:]:
            print("build |", line[:640], flush=True)


def warm(root, folder, cmd, env):
    # Both variants use one working tree. Let the build driver populate its stamps.
    for index in range(4):
        log = folder / f"warm-{index}.log"
        start = time.monotonic()
        with log.open("xb") as output:
            status = subprocess.run(cmd, cwd=root, env=env, stdout=output,
                                    stderr=subprocess.STDOUT).returncode
        emit("warm", index=index, status=status, seconds=time.monotonic() - start)
        if status:
            tail(log)
            raise ValueError("baseline failed")
        if HIT in log.read_text(errors="replace").splitlines():
            before = snapshot(root)
            checked(not before["marker"], "dirty baseline")
            return before
        tail(log)
    raise ValueError("no stable unchanged build after warm-up")


def measure(root, folder, label, cmd, env):
    unit = f"tg4163-{os.getpid()}-{label}.service"
    log, result = folder / (label + ".log"), folder / (label + ".json")
    service = ["sudo", "-n", "systemd-run", "--wait", "--pipe", "--collect", "--quiet",
               "--service-type=exec", "--unit", unit, "--working-directory", str(root),
               "--uid", str(os.getuid()), "--gid", str(os.getgid()),
               "-p", "CPUWeight=100", "-p", f"MemoryMax={BUDGET}", "-p", "MemorySwapMax=0",
               "/usr/bin/env", "-i", *(f"{k}={v}" for k, v in env.items()),
               "/usr/bin/python3", "-B", str(HERE / "measure_cgroup.py"),
               "--memory-max-bytes", str(BUDGET), "--log", str(log),
               "--result", str(result), "--", *cmd]
    emit("start", label=label, available=Path("/proc/meminfo").read_text().splitlines()[:4])
    status = subprocess.run(service).returncode
    try:
        raw = result.read_text() if result.is_file() else ""
        emit("response", label=label, supervisor=status, raw=raw)
        report = json.loads(raw)
        checked(status == 0 and report["valid"] and report["status"] == 0, "trial failed")
        checked(report["command"] == cmd and Path(report["scope"]).name == unit, "wrong trial")
        lim = report["limits"]
        checked(lim["memory.max"] == str(BUDGET) and lim["memory.swap.max"] == "0"
                and lim["memory.high"] == "max", "unexpected memory policy")
        checked(not any(report["delta"]["events"][k] for k in ("oom", "oom_kill")),
                "OOM detected")
        return report, log.read_text(errors="replace")
    except Exception:
        tail(log)
        raise


def series(root, folder, cmd, env, jobs, before, run=measure):
    row = root / ROW
    plain = row.read_bytes()
    edited = variant(plain)
    controls, samples = None, []
    try:
        for pair, count, phase in plan(jobs):
            desired = edited if phase == "edit" else plain
            checked(row.read_bytes() == (edited if phase == "undo" else plain),
                    "unexpected source before trial")
            if phase != "control":
                row.write_bytes(desired)
            label = f"{pair}-{count}-{phase}"
            report, log = run(root, folder, label, [*cmd, "--jobs", str(count)], env)
            actual = report["limits"], report["affinity"], report["kernel"]
            if controls is None:
                controls = actual
            checked(actual == controls and len(actual[1]) == jobs, "worker configuration changed")
            checked(row.read_bytes() == desired, "source changed during build")
            after = snapshot(root)
            verify_phase(phase, before, after, log)
            sample = dict(pair=pair, jobs=count, phase=phase, seconds=report["wall_seconds"],
                          peak_bytes=report["scope_peak_bytes"])
            emit("verified", **sample, output=after)
            samples.append(sample)
            before = after
    finally:
        if row.read_bytes() == edited:
            row.write_bytes(plain)
        checked(row.read_bytes() == plain, "failed to restore row")
    return samples


def summarize(samples):
    for key in sorted({(r["jobs"], r["phase"]) for r in samples}):
        rows = [r for r in samples if (r["jobs"], r["phase"]) == key]
        checked(sorted(r["pair"] for r in rows) == [0, 1, 2], "unpaired measurements")
        values = [r["seconds"] for r in rows]
        emit("summary", jobs=key[0], phase=key[1], median=statistics.median(values),
             minimum=min(values), maximum=max(values), peaks=[r["peak_bytes"] for r in rows])


def main(root, engine, folder):
    checked(os.getuid() > 0 and os.getenv("GITHUB_ACTIONS") == "true", "hosted runner only")
    for tree in (root, engine, HERE.parents[2]):
        check_outputs([folder], tree)
    folder.mkdir()
    env = environment()
    python = "/usr/bin/python3"
    jobs = int(subprocess.check_output([python, "-B", "-c",
        "import build; print(build.default_jobs())"], cwd=root / HOST, env=env))
    checked(jobs == len(os.sched_getaffinity(0)) and jobs >= 2, "unexpected driver default")
    variant((root / ROW).read_bytes())
    cmd = [python, "-B", str(HOST / "build.py"), "--engine", str(engine)]
    emit("baseline", command=cmd, default_jobs=jobs, budget=BUDGET)
    before = warm(root, folder, cmd, env)
    emit("ready", snapshot=before)
    samples = series(root, folder, cmd, env, jobs, before)
    subprocess.run(["git", "diff", "--exit-code", "--", str(ROW)], cwd=root, check=True)
    summarize(samples)


if __name__ == "__main__":
    main(*(Path(v).resolve() for v in sys.argv[1:]))

"""One Windows x64 worker: unwrapped and instrumented full-driver comparison."""
import argparse
import hashlib
import json
import mmap
from pathlib import Path
import re
import subprocess
import sys
import time

import host_timing as timing
import measure
import measure_files as files

CLIENT = "6884dfa840d54df5a4e3afb10adeebb278990d31"
LOOM = "0632493b11fe8f18b3ade96536981f67b4f494f7"
IOS = "ab2c2ee06f717e6dbec69c5429e68085cc60f389"
VOICE = "be75e7608c1e60bf9c3fc6170c252519df711944"
PREFIX = measure.PREFIX


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def head(where):
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=where, text=True).strip()


def checked_source(root):
    loom = root / "packages/Loom"
    for path, expected in ((root, CLIENT), (loom, LOOM), (root / "submodules/telegram-ios", IOS)):
        require(head(path) == expected, f"Unexpected revision at {path.name}")
    driver = root / files.HOST / "build.py"
    digest = timing.driver_bytes(driver)
    source = loom / "Sources/LoomCore/VoiceBlob.swift"
    raw = source.read_bytes()
    data = raw.replace(b"\r\n", b"\n")
    require(hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() == VOICE, "Unexpected probe source")
    return source, raw, digest


def validate_timeline(data, digest, jobs, seconds, rebuilt):
    require(data["status"] == "returned" and data["driver_sha256"] == digest
            and data["expected_normalized_sha256"] == timing.DRIVER_SHA256 and data["jobs"] == jobs,
            "Unexpected timing identity")
    phases = data["phases"]
    load = data["load_ns"]
    require(type(load) is int and load >= 0, "Missing load time")
    require("main" in phases and phases["main"]["calls"] == 1, "Missing main phase")
    for name, row in phases.items():
        require(name == "main" or name.rsplit("/", 1)[0] in phases, "Orphan phase")
        require(all(type(row[key]) is int and row[key] >= 0
                    for key in ("wall_ns", "self_ns", "calls", "failed"))
                and row["calls"] > 0 and not row["failed"] and row["self_ns"] <= row["wall_ns"],
                "Invalid phase")
        children = sum(v["wall_ns"] for k, v in phases.items() if "/" in k and k.rsplit("/", 1)[0] == name)
        require(row["wall_ns"] == row["self_ns"] + children, "Inconsistent nested times")
    require(load + phases["main"]["wall_ns"] <= seconds * 1e9, "Internal time exceeds process time")
    if rebuilt:
        require("main/build_app" in phases, "Instrumented build skipped app phase")


def order(source, original, sample):
    # ABBA unchanged controls balance ordering. A single matched edit/undo per
    # mode is a smoke test, not a statistically reliable overhead estimate.
    def check(expected):
        require(source.read_bytes() == expected, "Concurrent probe edit")

    check(original)
    sample("direct", "warm", 0, None)
    for n, mode in enumerate(("direct", "timed", "timed", "direct"), 1):
        check(original)
        sample(mode, "control", n, None)
    for n, mode in enumerate(("direct", "timed"), 1):
        check(original)
        changed, marker = measure.edit(original, "private", n)
        source.write_bytes(changed)
        try:
            sample(mode, "private", n, marker)
        finally:
            check(changed)
            source.write_bytes(original)
        sample(mode, "undo", n, None)
    check(original)


def run(root, engine, logs, jobs):
    require(jobs in (2, 4), "Use fixed jobs 2 or 4")
    root, engine, logs = (path.resolve() for path in (root, engine, logs))
    source, original, digest = checked_source(root)
    require(not logs.is_relative_to(root) and not logs.is_relative_to(engine), "Logs must be outside inputs")
    logs.mkdir(parents=True, exist_ok=False)
    groups = files.roots(root)
    scratch = root / files.HOST / ".build"
    base_stamps = measure.stamps(root)
    require("LoomCompileService" in base_stamps, "Full baseline not built")
    exe_path, records = None, []
    measure.report(client=CLIENT, loom=LOOM, public_ios=IOS, jobs=jobs, driver_sha256=digest,
                   observations="same-runner wall time, output metadata, helper stamps and executable markers")

    def sample(mode, case, cycle, marker):
        nonlocal exe_path
        tag = f"{mode}-{case}-{cycle}"
        log = logs / (tag + ".log")
        timeline = logs / (tag + ".json")
        measure.report(start=tag)
        before = {key: files.snapshot(root, dirs) for key, dirs in groups.items()}
        stamps_before = measure.stamps(root)
        argv = [sys.executable, "-B"]
        if mode == "direct":
            argv += ["packages/TelegramHost/build.py", "--engine", str(engine), "--jobs", str(jobs)]
        else:
            argv += [str(Path(timing.__file__).resolve()), "--checkout", str(root), "--engine",
                     str(engine), "--output", str(timeline), "--jobs", str(jobs)]
        with log.open("xb") as out:
            start = time.perf_counter()
            result = subprocess.run(argv, cwd=root, stdout=out, stderr=subprocess.STDOUT)
            seconds = time.perf_counter() - start
        require(result.returncode == 0, f"Build failed: {tag}, exit {result.returncode}")
        lines = log.read_text(encoding="utf-8", errors="replace").strip().splitlines()
        require(bool(lines), "No build output")
        exe = Path(lines[-1].strip()).resolve()
        require(exe.is_file() and exe.stat().st_size and exe.name.casefold() == "telegram.exe"
                and exe.is_relative_to(scratch / "out") and (exe_path is None or exe_path == exe),
                "Unexpected application executable")
        exe_path = exe
        with exe.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
            found = set(re.findall(PREFIX + rb"[A-Za-z0-9_]*", data))
        require(found == ({marker} if marker else set()), "Wrong executable probe marker")
        stats, changes = {}, {}
        for key, dirs in groups.items():
            stats[key], changes[key] = files.changes(before[key], files.snapshot(root, dirs))
            require(stats[key]["observed"] > 0, f"No observed {key} outputs")
        after = measure.stamps(root)
        require(after.keys() == base_stamps.keys(), "Helper set changed")
        rebuilt = case in ("private", "undo")
        noop = any("Nothing changed since the last build" in line for line in lines)
        if rebuilt:
            require(not noop and exe.relative_to(root).as_posix() in changes["app"]["changed"],
                    "No observed application rebuild")
            require(stamps_before != after and stamps_before["LoomCompileService"] != after["LoomCompileService"]
                    and any(Path(p).name.casefold() == "loomcompileservice.exe"
                            for p in changes["helpers"]["changed"]), "No observed compiler-helper invalidation")
            require((after != base_stamps) if marker else (after == base_stamps), "Helper stamps did not track edit/undo")
        elif case == "control":
            require(after == stamps_before == base_stamps, "Control changed stamps")
            require(all(not group["changed"] and not group["removed"] for group in stats.values()),
                    "Control changed observed outputs")
        elif after != base_stamps:
            raise RuntimeError("Warm build changed baseline helper stamps")
        row = dict(mode=mode, case=case, cycle=cycle, seconds=seconds, early_return=noop,
                   executable=exe.relative_to(root).as_posix(), probe=marker.decode() if marker else None,
                   changed_stamps=sorted(k for k in after if after[k] != stamps_before[k]), outputs=stats)
        if mode == "timed":
            data = json.loads(timeline.read_bytes())
            validate_timeline(data, digest, jobs, seconds, rebuilt)
            row["timeline"] = data
        records.append(row)
        with (logs / "results.jsonl").open("a", encoding="utf-8") as stream:
            print(json.dumps(row, allow_nan=False), file=stream)
        measure.report(**row)

    order(source, original, sample)
    require(measure.stamps(root) == base_stamps, "Final stamp mismatch")
    require(checked_source(root)[1] == original, "Final source mismatch")
    controls = {mode: [x for x in records if x["case"] == "control" and x["mode"] == mode]
                for mode in ("direct", "timed")}
    require(len({x["early_return"] for rows in controls.values() for x in rows}) == 1,
            "Control paths were not comparable")
    measure.report(complete=True, restored=True, stamps_restored=True, observations=len(records),
                   control_path="early-return" if controls["direct"][0]["early_return"] else "normal",
                   note="One private edit per mode; no speedup or stable rebuild-overhead estimate")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("engine", type=Path)
    parser.add_argument("logs", type=Path)
    parser.add_argument("jobs", type=int, choices=(2, 4))
    args = parser.parse_args()
    run(args.root, args.engine, args.logs, args.jobs)

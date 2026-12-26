"""One full-product edit family per Windows worker. Never pool workers."""
import json
import mmap
import re
import statistics
import sys
from pathlib import Path

import measure_files as files
import measure


def probe(original, kind, cycle):
    data, marker = measure.edit(original, kind, cycle)
    if kind == "public":
        # A new function name is essential. Changing only the body on the
        # second and third run wouldn't change the public interface.
        token = b"loomBuildProbe4163()"
        if data.count(token) != 1:
            raise ValueError("Unexpected public probe")
        data = data.replace(token, f"loomBuildProbe4163_{cycle}()".encode())
    return data, marker


def series(source, original, kind, build):
    if kind not in ("private", "public"):
        raise ValueError("Choose private or public")

    def check(expected):
        if source.read_bytes() != expected:
            raise RuntimeError("Unexpected concurrent edit")

    def quiet(row):
        return not any(row[g][k] for g in ("app", "helpers") for k in ("compile", "emit"))

    def timed(case, cycle, marker=None, previous=None):
        row, evidence = build(case, cycle, marker, previous)
        if case == "control" and not quiet(row):
            raise RuntimeError("Control recompiled")
        if marker and (not evidence or evidence.name.lower() != "telegram.exe"):
            raise RuntimeError("No marker in the application executable")
        times.setdefault(case, []).append(row["seconds"])
        return evidence

    check(original)
    for n in (1, 2, 3):
        if quiet(build("warm", n)[0]):
            break
    else:
        raise RuntimeError("No quiet warm build")
    times = {}
    for n in (1, 2, 3):
        check(original)
        timed("control", n)

    # Three successive edits and one verified reversion. Source bytes are
    # restored on exceptions and the summary is emitted only after undo.
    current = original
    try:
        for n in (1, 2, 3):
            check(current)
            next_bytes, marker = probe(original, kind, n)
            source.write_bytes(next_bytes)
            current = next_bytes
            evidence = timed(kind, n, marker)
    finally:
        check(current)
        source.write_bytes(original)
    timed("undo-" + kind, 0, previous=evidence)
    check(original)
    return {k: dict(n=len(v), median=statistics.median(v), low=min(v), high=max(v))
            for k, v in times.items()}


def main(root, engine, logs, jobs, kind):
    source, raw = files.inputs(root)
    groups = files.roots(root)
    logs.mkdir(parents=True, exist_ok=False)
    measure.report(grouped=kind)
    output, stamps = None, None

    def validate(exe, marker, stats, detail):
        nonlocal output, stamps
        if not exe.is_relative_to(root / files.HOST / ".build/out") or (output and output != exe):
            raise RuntimeError("Unexpected executable path")
        output = exe
        with exe.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
            found = set(re.findall(measure.PREFIX + rb"[A-Za-z0-9_]*", data))
        if found != ({marker} if marker else set()):
            raise RuntimeError("Unexpected executable markers")
        now = measure.stamps(root)
        case = stats["case"]
        if case == "warm":
            if "LoomCompileService" not in now:
                raise RuntimeError("Missing helper stamp")
            stamps = now
        if now.keys() != stamps.keys():
            raise RuntimeError("Helper stamp set changed")
        if case == "control":
            if stats["changed_stamps"] or now != stamps:
                raise RuntimeError("Unstable control")
        elif case != "warm":
            if exe.relative_to(root).as_posix() not in detail["app"]["changed"]:
                raise RuntimeError("Untracked product")
            if ("LoomCompileService" not in stats["changed_stamps"] or
                    not any(Path(p).name.casefold() == "loomcompileservice.exe"
                            for p in detail["helpers"]["changed"])):
                raise RuntimeError("Missing helper invalidation")
        stats["verified_exe"] = str(exe)

    result = series(source, raw, kind, lambda *args: files.sample(
        root, engine, logs, groups, *args, jobs=jobs, validate=validate))
    if measure.stamps(root) != stamps:
        raise RuntimeError("Helper fingerprints did not return to the starting state")
    (logs / "summary.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    measure.report(summary=result, restored=True, stamps_restored=True)


if __name__ == "__main__":
    main(*(Path(arg).resolve() for arg in sys.argv[1:4]), int(sys.argv[4]), sys.argv[5])

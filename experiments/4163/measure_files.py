"""Windows #4163 fallback after a successful, uninstrumented full build.

python -B measure_files.py D:/t D:/e D:/logs [2|4]
The counters describe observed output files, not build commands.
"""
import ast
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
if not (HERE / "measure.py").is_file():
    sys.path.insert(0, str(HERE.parents[1] / "experiments/host-x64"))
import measure as m

HOST = Path("packages/TelegramHost")
SUFFIXES = {".o": "objects", ".obj": "objects", ".swiftmodule": "modules",
            ".exe": "executables", ".dll": "libraries"}
PINS = {m.CLIENT: m.LOOM,
        "cdf1db37a7a71ffe1e3dcf1669b95ee2c5298e4c": "57fc184eccf4eab2705d6e1e40b7f1ccbf1c0167",
        "814f749428b206e370756f23bbe8df62986d4e2d": "57fc184eccf4eab2705d6e1e40b7f1ccbf1c0167",
        "bb70614e4df1ba80a7cb2ff070b1dba0fe0d4f54": "57fc184eccf4eab2705d6e1e40b7f1ccbf1c0167"}


def inputs(root):
    loom = root / "packages/Loom"
    client, engine = [subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=d, text=True).strip()
                      for d in (root, loom)]
    if PINS.get(client) != engine:
        raise RuntimeError(f"Unexpected revisions: {client} / {engine}")
    subprocess.run(["git", "diff", "--quiet", "HEAD", "--", "packages/TelegramHost/build.py"],
                   cwd=root, check=True)
    source = loom / "Sources/LoomCore/VoiceBlob.swift"
    raw = source.read_bytes()
    data = raw.replace(b"\r\n", b"\n")
    if hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() != m.VOICE:
        raise RuntimeError("Unexpected VoiceBlob.swift")
    m.report(client=client, loom=engine, observations="output paths with changed mtime_ns or size",
             trace=False, commands_counted=False)
    return source, raw


def roots(root):
    scratch = root / HOST / ".build"
    shared = scratch / "helpers-build"
    if shared.is_dir():
        helpers = [shared]
    else:
        # Older TelegramHost built the Release products inside each package.
        tree = ast.parse((root / HOST / "build.py").read_text(encoding="utf-8"))
        groups = next(node.value for node in tree.body if isinstance(node, ast.Assign)
                      and any(getattr(t, "id", None) == "HELPERS" for t in node.targets))
        helpers = [root / "packages" / k.value / ".build" for k in groups.keys]
    return {"app": [scratch / "out" if (scratch / "out").is_dir() else scratch], "helpers": helpers}


def linked(path):
    return bool(getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or path.is_symlink())


def snapshot(root, folders):
    paths = {}
    seen = set()
    scratch = root / HOST / ".build"
    staged = {p.name.casefold() for p in (scratch / "helpers").glob("*/*.exe")}
    for folder in folders:
        if not folder.is_dir():
            continue
        app = folder in (scratch, scratch / "out")
        for base, dirs, files in os.walk(folder, onerror=raise_walk_error):
            parent = Path(base)
            dirs[:] = sorted(d for d in dirs if d not in {"helpers", "helpers-build", "checkouts",
                                                           "repositories", "artifacts", ".git"}
                             and not linked(parent / d))
            for name in sorted(files):
                if not name.lower().endswith(tuple(SUFFIXES)) or (app and name.casefold() in staged):
                    continue
                path = parent / name
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    continue
                rel = path.relative_to(root).as_posix()
                key = (info.st_dev, info.st_ino) if info.st_ino else os.path.normcase(rel)
                if key not in seen:
                    paths[rel] = (info.st_mtime_ns, info.st_size)
                    seen.add(key)
    return paths


def raise_walk_error(error):
    raise error


def changes(before, after):
    changed = sorted(k for k in after if before.get(k) != after[k])
    removed = sorted(before.keys() - after.keys())
    counts = Counter(SUFFIXES[Path(k).suffix.lower()] for k in changed)
    targets = Counter()
    for key in changed:
        # Swift Build nests <target>-t.build inside <package>.build.
        matches = re.findall(r"(?:^|/)([^/]+?)(?:-t|-p)?\.build(?=/)", key)
        if matches:
            targets[matches[-1]] += 1
    return (dict(observed=len(after), changed=len(changed), removed=len(removed),
                 **{k: counts[k] for k in sorted(set(SUFFIXES.values()))},
                 by_target=dict(targets.most_common(24)),
                 products=[Path(k).name for k in changed if k.lower().endswith((".exe", ".dll"))][:24]),
            dict(changed={k: [before.get(k), after[k]] for k in changed}, removed=removed))


def sample(root, engine, logs, groups, case, cycle, marker=None, previous=None, *, jobs=4, validate=None):
    if jobs not in (2, 4):
        raise ValueError("Choose 2 or 4 jobs")
    tag = f"{cycle}-{case}"
    m.report(start=tag)
    log = logs / f"{tag}.log"
    before = {p: snapshot(root, dirs) for p, dirs in groups.items()}
    stamps = m.stamps(root)
    with log.open("xb") as out:
        start = time.perf_counter()
        result = subprocess.run([sys.executable, "-B", "packages/TelegramHost/build.py", "--engine",
                                 engine.as_posix(), "--jobs", str(jobs)], cwd=root, stdout=out, stderr=subprocess.STDOUT)
        elapsed = time.perf_counter() - start
    lines = log.read_text(encoding="utf-8", errors="replace").strip().splitlines()
    if result.returncode or not lines:
        m.report(failed=tag, status=result.returncode, tail="\n".join(lines[-25:])[-3000:])
        raise RuntimeError(f"Failed build: {tag}")
    exe = Path(lines[-1].strip()).resolve()
    scratch = root / HOST / ".build"
    if not exe.is_relative_to(scratch) or exe.is_relative_to(scratch / "helpers-build"):
        raise RuntimeError(f"Unexpected Telegram.exe location: {exe}")
    # Never accept a VoiceBlob object from the separately compiled helpers.
    evidence = m.verify(exe, scratch / "out", marker, previous)
    after = m.stamps(root)
    changed = sorted(k for k in stamps.keys() | after.keys() if stamps.get(k) != after.get(k))
    stats = dict(case=case, cycle=cycle, jobs=jobs, seconds=round(elapsed, 3),
                 evidence=str(evidence) if evidence else "absent",
                 stamp_count=len(after), changed_stamps=changed)
    detail = {}
    for key, dirs in groups.items():
        stats[key], detail[key] = changes(before[key], snapshot(root, dirs))
    if marker and not stats["app"]["changed"]:
        raise RuntimeError(f"No observed application outputs changed for {tag}")
    if validate:
        validate(exe, marker, stats, detail)
    (logs / f"{tag}.files.json").write_text(json.dumps(detail), encoding="utf-8")
    with (logs / "results.jsonl").open("a", encoding="utf-8") as out:
        print(json.dumps(stats), file=out)
    m.report(**stats)
    # Only the warm-up predicate in measure.series consumes these booleans.
    warm = {p: dict(compile=bool(stats[p]["objects"]), emit=bool(stats[p]["modules"])) for p in groups}
    return dict(seconds=stats["seconds"], **warm), evidence


def main(root, engine, logs, jobs=4):
    if jobs not in (2, 4):
        raise ValueError("Choose 2 or 4 jobs")
    source, raw = inputs(root)
    groups = roots(root)
    logs.mkdir(parents=True, exist_ok=True)
    if (logs / "results.jsonl").exists():
        raise FileExistsError("Use a fresh log directory")
    summary = m.series(source, raw, lambda *args: sample(root, engine, logs, groups, *args, jobs=jobs))
    (logs / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    m.report(summary=summary, restored=True)


if __name__ == "__main__":
    if len(sys.argv) not in (4, 5):
        raise SystemExit("python -B measure_files.py ROOT ENGINE LOGS [2|4]")
    main(*(Path(arg).resolve() for arg in sys.argv[1:4]), jobs=int(sys.argv[4]) if len(sys.argv) == 5 else 4)

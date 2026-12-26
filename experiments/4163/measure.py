"""Fork-only #4163 experiment. Start from a completed Windows TelegramHost build.

python -B measure.py D:/t D:/e D:/logs
"""
import hashlib
import json
import mmap
import re
import statistics
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

CLIENT = "63182acc299a069bc3df1a292d750bdba71a26d0"
LOOM = "41ba261d763b173e0c5110789619662f8da9e50d"
VOICE = "feb9415f36ccafcd2affd9a280febfbde16388f6"
PREFIX = b"WINDOWS_LOOM_REBUILD_4163_"
MIX = b"    private static func mix(_ p: CGPoint, _ q: CGPoint, _ t: CGFloat) -> CGPoint {"
STEP = re.compile(r"^\[\s*\d+\s*/\s*\d+\s*\]\s+(.+)")
DONE = re.compile(r"^Build(?: of product '([^']+)')? complete! \(([\d.]+)\s*(?:s|secs?)\)")
TRACE = Path("D:/trace.json")


def report(**record):
    print(json.dumps(record, separators=(",", ":")), flush=True)


def checked_source(root):
    loom = root / "packages/Loom"
    for folder, expected in ((root, CLIENT), (loom, LOOM)):
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=folder, text=True).strip()
        if head != expected:
            raise RuntimeError(f"Unexpected HEAD in {folder}: {head}")
    source = loom / "Sources/LoomCore/VoiceBlob.swift"
    raw = source.read_bytes()
    data = raw.replace(b"\r\n", b"\n")
    if hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() != VOICE:
        raise RuntimeError("VoiceBlob.swift differs from the pinned source")
    return source, raw


def edit(raw, kind, cycle):
    nl = b"\r\n" if b"\r\n" in raw else b"\n"
    site = MIX + nl + b"        CGPoint("
    if raw.count(site) != 1 or PREFIX in raw:
        raise ValueError("Unexpected mix implementation")
    marker = PREFIX + f"{kind}_{cycle}".encode()
    if kind == "private":
        # Keep the original result. The debug object retains the long string.
        change = MIX + nl + b'        Swift.withExtendedLifetime("' + marker + b'") {}'
        change += nl + b"        return CGPoint("
    elif kind == "public":
        change = b'    public static func loomBuildProbe4163() -> String { "' + marker + b'" }' + nl + site
    else:
        raise ValueError(kind)
    return raw.replace(site, change), marker


def parse(lines):
    # Swift Build reports one line per file. The native Release build can
    # emit a single progress line for a whole module, so count events too.
    part = "app"
    stats = {name: {"compile": 0, "emit": 0, "link": 0, "seconds": [], "links": []}
             for name in ("app", "helpers")}
    files = {name: set() for name in stats}
    modules = {name: set() for name in stats}
    finished = []
    for line in lines:
        line = re.sub(r"\x1b\[[0-9;]*m", "", line).strip()
        if line.startswith("Building for production"):
            part = "helpers"
        if done := DONE.match(line):
            name, seconds = done.groups()
            stats[part]["seconds"].append(float(seconds))
            if part == "helpers" and name:
                finished.append(name)
            if name in ("Telegram", "Telegram.exe"):
                part = "helpers"
            continue
        step = STEP.match(line)
        if not step:
            continue
        action = step[1]
        current = stats[part]
        if compiled := re.match(r"Compiling (?:([\w.-]+) )?(.+?\.swift)(?: \(in target '([^']+)'.*\))?$", action):
            current["compile"] += 1
            for path in compiled[2].split(", "):
                files[part].add((compiled[3] or compiled[1] or "unknown", path))
        elif emitted := re.match(r"Emitting module (?:for )?(\S+)", action):
            current["emit"] += 1
            modules[part].add(emitted[1])
        elif action.startswith("Linking "):
            current["link"] += 1
            current["links"].append(action[8:])
    for name, current in stats.items():
        current["reported_files"] = len(files[name])
        current["modules"] = len(modules[name])
        current["emitted"] = sorted(modules[name])
        current["by_target"] = dict(Counter(t for t, _ in sorted(files[name])))
    stats["helper_products"] = finished
    return stats


def trace_stats(events):
    # Swift Build prints just the module or a progress bar on Windows.
    # Count driver tasks, not also their nested 'Compile <name>.swift' events.
    if isinstance(events, dict):
        events = events["traceEvents"]
    files, emitted, links = set(), set(), []
    compiled = emit = 0
    seen = 0
    odd = set()
    for event in events:
        if event.get("ph") != "X":
            continue
        args = event.get("args", {})
        name = args.get("description") or event.get("name", "")
        if args.get("result") in ("failed", "cancelled"):
            raise RuntimeError(f"Failed task in build trace: {name}")
        seen += 1
        if name.startswith("Compiling ") and ".swift" in name:
            job = re.search(r"(?:Compile|Planning Swift module) ([\w.-]+) \(", args.get("backtrace", ""))
            target = re.search(r"\(in target '([^']+)'", name)
            option = re.search(r"-module-name\s+([\w.-]+)", args.get("commandLine", ""))
            module = target or job or option
            owner = module[1] if module else "unknown"
            for path in re.findall(r"([^, ]+\.swift)\b", name):
                files.add((owner, path))
                compiled += 1
        elif found := re.match(r"Emit(?:ting)? (?:Swift )?module (?:for )?([\w.-]+)", name):
            emitted.add(found[1])
            emit += 1
        elif found := re.match(r"Link(?:ing)? (.+)", name):
            links.append(found[1])
        elif name.startswith(("Compiling ", "Emit", "Link")):
            odd.add(name[:96])
    return dict(source="swift-build-trace", events=seen, compile=compiled, emit=emit,
                link=len(links), links=links, reported_files=len(files), modules=len(emitted),
                emitted=sorted(emitted), by_target=dict(Counter(t for t, _ in sorted(files))),
                other_tasks=sorted(odd)[:6])


def stamps(root):
    folder = root / "packages/TelegramHost/.build/helpers"
    return {p.parent.name: p.read_bytes() for p in folder.glob("*/stamp")}


def find_marker(path):
    with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        pos = data.find(PREFIX)
        if pos != -1:
            return re.match(rb"[A-Za-z0-9_]+", data[pos:pos+64])[0]


def verify(exe, scratch, expected, previous):
    if not exe.is_file() or not exe.stat().st_size or exe.name.lower() != "telegram.exe":
        raise RuntimeError(f"No built Telegram.exe at {exe}")
    found = find_marker(exe)
    if found is not None:
        if found != expected:
            raise RuntimeError(f"Stale executable marker: {found!r}, wanted {expected!r}")
        return exe
    if previous and previous != exe:
        if not previous.is_file() or find_marker(previous) is not None:
            raise RuntimeError(f"Could not verify restored object at {previous}")
    if expected is not None:
        # A linker can discard an unused declaration. Only claim object-level
        # evidence when that happens, and check the same file on undo.
        for obj in scratch.rglob("VoiceBlob*.o*"):
            if obj.suffix in (".o", ".obj") and "LoomCore" in str(obj) and find_marker(obj) == expected:
                return obj
        raise RuntimeError(f"No binary or object evidence for {expected!r}")


def sample(root, engine, logs, case, cycle, marker=None, previous=None):
    tag = f"{cycle}-{case}"
    before = stamps(root)
    log = logs / (tag + ".log")
    if TRACE.exists():
        TRACE.rename(logs / (tag + "-previous.trace.json"))
    report(start=tag)
    with log.open("xb") as out:
        start = time.perf_counter()
        run = subprocess.run([sys.executable, "-B", "packages/TelegramHost/build.py",
                              "--engine", engine.as_posix(), "--jobs", "4"],
                             cwd=root, stdout=out, stderr=subprocess.STDOUT)
        elapsed = time.perf_counter() - start
    lines = log.read_text(encoding="utf-8", errors="replace").strip().splitlines()
    trace = logs / (tag + ".trace.json")
    if TRACE.exists():
        TRACE.rename(trace)
    if run.returncode or not lines:
        report(failed=tag, status=run.returncode, tail="\n".join(lines[-25:])[-3000:])
        raise RuntimeError(f"Failed build: {tag}")
    stats = parse(lines)
    if not trace.is_file():
        raise RuntimeError(f"Swift Build did not write a fresh trace: {tag}")
    stats["app"].update(trace_stats(json.loads(trace.read_bytes())))
    if marker and not stats["app"]["compile"]:
        raise RuntimeError(f"Missing Swift compile events for {tag}")
    exe = Path(lines[-1].strip())
    evidence = verify(exe, root / "packages/TelegramHost/.build", marker, previous)
    after = stamps(root)
    changed = sorted(h for h in before.keys() | after.keys() if before.get(h) != after.get(h))
    record = dict(case=case, cycle=cycle, seconds=round(elapsed, 3),
                  evidence=str(evidence) if evidence else "absent", changed_stamps=changed,
                  stamp_count=len(after), **stats)
    with (logs / "results.jsonl").open("a", encoding="utf-8") as out:
        print(json.dumps(record), file=out)
    report(**record)
    return record, evidence


def series(source, original, build):
    def check(wanted):
        if source.read_bytes() != wanted:
            raise RuntimeError(f"Unexpected concurrent change to {source}")

    check(original)
    for attempt in range(1, 4):
        warm, _ = build("warm", attempt)
        if all(not warm[p]["compile"] and not warm[p]["emit"] for p in ("app", "helpers")):
            break
    else:
        raise RuntimeError("No clean warm run in three attempts")

    times = {}
    def timed(case, marker=None, previous=None):
        record, evidence = build(case, cycle, marker, previous)
        times.setdefault(case, []).append(record["seconds"])
        return evidence

    for cycle in range(1, 4):
        check(original)
        timed("control")
        kinds = ("private", "public") if cycle != 2 else ("public", "private")
        for kind in kinds:
            check(original)
            changed, marker = edit(original, kind, cycle)
            source.write_bytes(changed)
            try:
                evidence = timed(kind, marker)
            finally:
                check(changed)
                source.write_bytes(original)
            timed("undo-" + kind, previous=evidence)
    check(original)
    return {case: dict(n=len(values), median=statistics.median(values), low=min(values), high=max(values))
            for case, values in times.items()}


def main(root, engine, logs):
    source, raw = checked_source(root)
    logs.mkdir(parents=True, exist_ok=True)
    if (logs / "results.jsonl").exists():
        raise FileExistsError("Use a fresh log directory")
    summary = series(source, raw, lambda *args: sample(root, engine, logs, *args))
    (logs / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    report(summary=summary)


if __name__ == "__main__":
    main(*(Path(arg).resolve() for arg in sys.argv[1:]))

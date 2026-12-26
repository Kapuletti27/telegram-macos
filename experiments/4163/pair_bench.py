"""Windows #4163. Measure TelegramHost's two LoomCompilerXPC helpers only.

python -B pair_bench.py D:/b D:/h D:/logs
Use full, clean Git checkouts with packages/Loom populated and a new log path.
Place asset_bench.py and measure.py beside this script when running in CI.
"""
import hashlib
import json
import platform
import re
import statistics
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path

HERE = Path(__file__).resolve().parent
SUPPORT = HERE if (HERE / "asset_bench.py").is_file() else HERE.parents[2] / "experiments/host-x64"
sys.path.insert(0, str(SUPPORT))
import asset_bench as asset
import measure


REVS = {"base": "814f749428b206e370756f23bbe8df62986d4e2d",
        "head": "bb70614e4df1ba80a7cb2ff070b1dba0fe0d4f54"}
LOOM = "57fc184eccf4eab2705d6e1e40b7f1ccbf1c0167"
PACKAGE = "LoomCompilerXPC"
COMPILER = "LoomCompileService"
PRODUCTS = [asset.SERVICE, COMPILER]
FLAGS = ["--configuration", "release", "--manifest-cache", "none", "-Xcxx",
         "-D_ALLOW_COMPILER_AND_STL_VERSION_MISMATCH"]
TIMED = ("control", "private", "public")


def inputs(root, variant):
    loom = root / "packages/Loom"
    for directory, rev, wanted in [(root, "HEAD", REVS[variant]), (root, "HEAD:packages/Loom", LOOM),
                                  (loom, "HEAD", LOOM)]:
        got = subprocess.check_output(["git", "rev-parse", rev], cwd=directory, text=True).strip()
        if got != wanted:
            raise RuntimeError(f"{directory} {rev}: {got}, expected {wanted}")
    for directory in (root, loom):
        subprocess.run(["git", "diff", "--quiet", "HEAD", "--"], cwd=directory, check=True)
    voice = loom / "Sources/LoomCore/VoiceBlob.swift"
    raw = voice.read_bytes()
    data = raw.replace(b"\r\n", b"\n")
    if hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() != measure.VOICE:
        raise RuntimeError("Unexpected VoiceBlob.swift")
    answer = root / "packages" / PACKAGE / asset.ANSWER
    return {"voice": (voice, raw), "answer": (answer, answer.read_bytes())}


def invoke(host, folder, tag):
    # One fresh process per pair, like separate build.py runs. tracked() has
    # an in-process cache and must never carry a previous source edit forward.
    if list(host.HELPERS[PACKAGE]) != PRODUCTS or host.HELPER_FLAGS != FLAGS:
        raise RuntimeError("Review the upstream helper order and flags")
    trace = folder / "trace.json"
    if trace.exists():
        raise FileExistsError(trace)
    start = time.perf_counter()
    sources = host.LinkedSources()
    version = host.run("swift", "--version", output=subprocess.PIPE)
    known = {name: host.fingerprint(sources, version, PACKAGE, name) for name in PRODUCTS}
    planned = time.perf_counter()
    # Instrument only the actual Swift builds. Preserve the upstream stamp
    # inputs, shared scratch directory, short drive, copies and forget_older.
    host.HELPER_FLAGS = FLAGS + ["--experimental-task-backtraces",
                                 "--experimental-trace-events-file", trace.as_posix()]
    services = {}
    for name, stamp in known.items():
        ready = folder / "helpers" / name
        before = time.perf_counter()
        hit = host.is_ready(ready, name, stamp)
        if not hit:
            host.build_helper(PACKAGE, name, ready, 4)
            host.stamp.finish(ready, stamp)
        elapsed = time.perf_counter() - before
        if not hit:
            trace.rename(folder / f"{tag}-{name}.trace.json")
        services[name] = dict(seconds=round(elapsed, 4), hit=hit, stamp=stamp)
    return dict(fingerprint_seconds=round(planned - start, 4), services=services,
                seconds=round(time.perf_counter() - start, 4))


def worker(root, folder, tag):
    # Import in an isolated Python interpreter. Do not call main(), build the
    # client, stage the Telegram engine or ask about unrelated helpers.
    sys.path.insert(0, str(root / "packages/TelegramHost"))
    import build
    if build.ROOT != root or build.SYSTEM != "Windows":
        raise RuntimeError("Unexpected TelegramHost checkout or platform")
    record = invoke(build, folder, tag)
    (folder / f"{tag}.json").write_text(json.dumps(record), encoding="utf-8")


def events(path):
    data = json.loads(path.read_bytes())
    stats = measure.trace_stats(data)
    if isinstance(data, dict):
        data = data["traceEvents"]
    # Some Swift Build versions report the filename without the owning
    # module. Preserve that evidence separately from the per-module counts.
    voice = core_job = False
    for event in data:
        if event.get("ph") != "X":
            continue
        args = event.get("args", {})
        name = args.get("description") or event.get("name", "")
        if name.partition(" ")[0] not in {"Compile", "Compiling", "SwiftCompile"}:
            continue
        voice |= "VoiceBlob.swift" in name
        # A whole-module task can omit filenames altogether. Do not count
        # planning a module, importing it or emitting its interface.
        core_job |= bool(re.search(r"^(?:SwiftCompile|Compiling|Compile) (?:normal x86_64 )?LoomCore\b", name)
                         or re.search(r"-module-name\s+LoomCore\b", args.get("commandLine", "")))
    return dict(core_files=stats["by_target"].get("LoomCore", 0), voice=voice, core_job=core_job,
                compiled=stats["reported_files"], emitted=stats["emitted"],
                links=stats["link"], linked=stats["links"], other=stats["other_tasks"])


def core_seen(info):
    return bool(info.get("core_files") or info.get("voice") or info.get("core_job"))


def evidence(folder, tag, record, case, marker):
    core_builds = links = 0
    for name, info in record["services"].items():
        exe = folder / "helpers" / name / (name + ".exe")
        if not exe.stat().st_size:
            raise RuntimeError(f"Empty product: {exe}")
        found = measure.find_marker(exe)
        # Optimised helper binaries need not retain an unused Core string.
        # The server-only probe, on the other hand, must enter the executable.
        must_find = case == "server" and name == asset.SERVICE
        if (found and found != marker) or (must_find and found != marker):
            raise RuntimeError(f"{tag} {name}: unexpected marker {found!r}")
        if case == "server" and name == COMPILER and found:
            raise RuntimeError("The asset probe leaked into the compiler")
        info.update(exe_bytes=exe.stat().st_size, marker=bool(found))
        if not info["hit"]:
            info.update(events(folder / f"{tag}-{name}.trace.json"))
            core_builds += int(core_seen(info))
            links += info["links"]
        if name == asset.SERVICE and case in ("server", "undo-server"):
            if not info.get("links"):
                raise RuntimeError(f"{tag}: missing server relink evidence")
    if case.removeprefix("undo-") in ("private", "public"):
        if record["services"][COMPILER]["hit"] or not core_builds:
            raise RuntimeError(f"{tag}: no observed LoomCore compilation across the pair")
    record.update(core_compiles=core_builds, links=links,
                  helper_seconds=round(sum(info["seconds"] for info in record["services"].values()), 4))


def sample(root, folder, variant, case, cycle, marker):
    tag = f"{cycle}-{case}"
    log = folder / f"{tag}.log"
    measure.report(start=f"{variant}/{tag}")
    try:
        with log.open("xb") as output:
            subprocess.run([sys.executable, "-I", "-B", str(Path(__file__).resolve()),
                            "--worker", str(root), str(folder), tag], cwd=root,
                           stdout=output, stderr=subprocess.STDOUT, check=True)
        row = json.loads((folder / f"{tag}.json").read_bytes())
        if any(not service["stamp"] for service in row["services"].values()):
            lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
            row["stamp_warnings"] = [s[:500] for s in lines if "is built in any case" in s][:2]
        evidence(folder, tag, row, case, marker)
    except Exception:
        for trace in folder.glob(f"{tag}-*.trace.json"):
            try:
                data = json.loads(trace.read_bytes())
                if isinstance(data, dict):
                    data = data["traceEvents"]
                names = (event.get("args", {}).get("description") or event.get("name", "")
                         for event in data if event.get("ph") == "X")
                measure.report(trace=trace.name, sample=list(dict.fromkeys(
                    name[:120] for name in names if "LoomCore" in name or name.startswith(("Link", "Compile"))))[:12])
            except (KeyError, ValueError, OSError, TypeError, AttributeError):
                measure.report(unreadable_trace=trace.name)
        tail = log.read_text(encoding="utf-8", errors="replace").splitlines()[-28:]
        measure.report(failed=f"{variant}/{tag}", tail="\n".join(tail)[-3200:])
        raise
    row.update(variant=variant, case=case, cycle=cycle)
    with (folder / "results.jsonl").open("a", encoding="utf-8") as out:
        print(json.dumps(row), file=out)
    measure.report(**row)
    return row


def edit(raw, case, cycle):
    if case == "server":
        marker = measure.PREFIX + b"asset_server"
        site = b"        LoomAssetProcessor.answer(request.payload)"
        change = (b'        if ProcessInfo.processInfo.environment["' + marker +
                  b'"] == "1" { return .failure(.malformedInput) }\n'
                  b'        return LoomAssetProcessor.answer(request.payload)')
        return asset.once(raw, site, change), marker
    data, marker = measure.edit(raw, case, cycle)
    if case == "public":
        # Three edits in succession must change the interface three times.
        data = asset.once(data, b"loomBuildProbe4163()", f"loomBuildProbe4163_{cycle}()".encode())
    return data, marker


def series(sources, build):
    rows = []

    def run(case, cycle, markers=None):
        # Counterbalance which checkout runs first, never reorder products.
        order = ("base", "head") if len(rows) % 4 == 0 else ("head", "base")
        for variant in order:
            row = build(variant, case, cycle, markers[variant] if markers else None)
            rows.append(row)
        return rows[-2:]

    run("cold", 0)
    for attempt in range(1, 4):
        warm = run("warm", attempt)
        if all(not core_seen(s) and not s.get("compiled") and not s.get("links") for row in warm
               for s in row["services"].values()):
            break
    else:
        raise RuntimeError("Both pairs must reach a warm state")
    for cycle in range(1, 4):
        run("control", cycle)
    for case in ("private", "public", "server"):
        key = "answer" if case == "server" else "voice"
        previous = {v: files[key][1] for v, files in sources.items()}
        with ExitStack() as stack:
            for cycle in range(1, 2 if case == "server" else 4):
                markers = {}
                for variant, files in sources.items():
                    path, original = files[key]
                    data, markers[variant] = edit(original, case, cycle)
                    stack.enter_context(asset.replace(path, previous[variant], data))
                    previous[variant] = data
                run(case, cycle, markers)
        run("undo-" + case, 0)
    for files in sources.values():
        for path, original in files.values():
            asset.check(path, original)
    return rows


def spread(values):
    return dict(median=statistics.median(values), low=min(values), high=max(values))


def summary(rows):
    output = {}
    for case in TIMED:
        groups = {}
        report = {}
        for variant in REVS:
            samples = sorted((r for r in rows if r["variant"] == variant and r["case"] == case),
                             key=lambda r: r["cycle"])
            if [s["cycle"] for s in samples] != [1, 2, 3]:
                raise ValueError(f"Incomplete {variant} {case} samples")
            groups[variant] = samples
            report[variant] = dict(pair=asset.summary(samples),
                                   helper_seconds=spread([r["helper_seconds"] for r in samples]),
                                   fingerprint_seconds=spread([r["fingerprint_seconds"] for r in samples]))
            for product in PRODUCTS:
                calls = [s["services"][product] for s in samples]
                report[variant][product] = dict(**spread([c["seconds"] for c in calls]),
                                                hits=sum(c["hit"] for c in calls),
                                                links=sum(c.get("links", 0) for c in calls),
                                                core_builds=sum(core_seen(c) for c in calls))
        for field in ("seconds", "helper_seconds"):
            delta = [round(b[field] - h[field], 4) for b, h in zip(groups["base"], groups["head"])]
            report["base_minus_head_" + field] = dict(pairs=delta, **spread(delta))
        output[case] = report
    return output


def main(base, head, logs):
    if platform.system() != "Windows" or platform.machine().lower() not in ("amd64", "x86_64"):
        raise RuntimeError("Use Windows x64")
    roots = {"base": base, "head": head}
    if base == head or any(logs.is_relative_to(path) for path in roots.values()):
        raise ValueError("Use independent checkouts and a new output directory outside them")
    sources = {v: inputs(root, v) for v, root in roots.items()}
    logs.mkdir(parents=True)
    for variant in roots:
        (logs / variant).mkdir()
    measure.report(revisions=REVS, loom=LOOM, products=PRODUCTS, flags=FLAGS,
                   traces=True, core_compiles="helper invocations with Core compile evidence")
    rows = series(sources, lambda v, *args: sample(roots[v], logs / v, v, *args))
    report = summary(rows)
    (logs / "summary.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    for case, stats in report.items():
        measure.report(case=case, summary=stats)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        worker(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4])
    else:
        main(*(Path(arg).resolve() for arg in sys.argv[1:]))

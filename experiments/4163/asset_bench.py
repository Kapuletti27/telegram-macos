"""Fork-only Windows x64 comparison of LoomAssetService, not the app.

python -B asset_bench.py D:/t D:/a
The second path must be new. Keep it short and outside the checkout.
"""
import hashlib
import json
import re
import statistics
import subprocess
import sys
import time
from collections import Counter, defaultdict
from contextlib import contextmanager, ExitStack
from pathlib import Path

import measure


SERVICE = "LoomAssetService"
SERVER = "LoomAssetHelperServer"
EDGE = {"LoomAssetHelper", "LoomAssetClient", "LoomCore"}
CONTRACT = "LoomAssetContract"
FLAGS = ["swift", "build", "--product", SERVICE, "--configuration", "release",
         "--build-system", "native", "--manifest-cache", "none", "-Xcxx",
         "-D_ALLOW_COMPILER_AND_STL_VERSION_MISMATCH", "--jobs", "4"]
MANIFEST = "Package.swift"
CLIENT = "Sources/LoomAssetHelper/LoomAssetHelper.swift"
ANSWER = "Sources/LoomAssetHelperServer/LoomAssetHelperService.swift"
PINS = {MANIFEST: "f6dbf23ddbc3b190cccd0559e2f1db33426473f6",
        CLIENT: "03b1e11f3fdc12b213d93ca70cc2e1bdaca3728e",
        ANSWER: "cb6af5ef7ab4d644247ce5deec71282000fb2838"}


def checked_files(package):
    originals = {}
    for name, pin in PINS.items():
        raw = (package / name).read_bytes()
        data = raw.replace(b"\r\n", b"\n")
        if hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() != pin:
            raise RuntimeError(f"Unexpected file: {name}")
        originals[name] = raw
    return originals


def once(raw, before, after):
    if raw.count(before) != 1:
        raise ValueError(f"Unexpected source at {before!r}")
    return raw.replace(before, after)


def split(originals):
    manifest, client, server = (originals[name].replace(b"\r\n", b"\n") for name in PINS)
    helper = b'        .target(\n            name: "LoomAssetHelper",\n            dependencies: [\n'
    target = b'''        .target(
            name: "LoomAssetContract",
            dependencies: [
                .product(name: "LoomAssetWire", package: "Loom"),
                .product(name: "PlatformServices", package: "PlatformServices"),
            ]),
'''
    manifest = once(manifest, helper, target + helper + b'                "LoomAssetContract",\n')
    dep = b'name: "LoomAssetHelperServer",\n            dependencies: [\n                "LoomAssetHelper",'
    manifest = once(manifest, dep, dep.replace(b'"LoomAssetHelper"', b'"LoomAssetContract"'))
    server = once(server, b"import LoomAssetHelper\n", b"import LoomAssetContract\n")
    start = client.index(b"public extension IsolatedHelper")
    end = client.index(b"public enum IsolatedLoomAssets")
    contract = once(client[:end], b"import LoomAssetClient\n", b"").rstrip() + b"\n"
    contract = once(contract, b"extension LoomAssetServiceInterface.Operation {",
                    b"public extension LoomAssetServiceInterface.Operation {")
    client = client[:start].rstrip() + b"\n@_exported import LoomAssetContract\n\n" + client[end:]
    return {MANIFEST: manifest, CLIENT: client, ANSWER: server}, contract


def check(path, expected):
    if path.read_bytes() != expected:
        raise RuntimeError(f"Unexpected concurrent edit to {path}")


@contextmanager
def replace(path, old, new):
    check(path, old)
    path.write_bytes(new)
    try:
        yield
    finally:
        check(path, new)
        path.write_bytes(old)
        check(path, old)


@contextmanager
def experiment(package, originals):
    changed, contract = split(originals)
    path = package / "Sources/LoomAssetContract/LoomAssetContract.swift"
    path.parent.mkdir()
    try:
        with path.open("xb") as out:
            out.write(contract)
        try:
            with ExitStack() as stack:
                for name, data in changed.items():
                    stack.enter_context(replace(package / name, originals[name], data))
                yield changed[ANSWER]
        finally:
            check(path, contract)
            path.unlink()
    finally:
        path.parent.rmdir()


def link_inputs(folder, variant):
    # The native linker response file is product-specific. The package's
    # description also lists unrelated products, including LoomCompileService.
    path = folder / "LoomAssetService.product/Objects.LinkFileList"
    modules = set(re.findall(r"[/\\]([\w.-]+)\.build[/\\]", path.read_text(encoding="utf-8")))
    required = {SERVICE, SERVER, "LoomAssetWire", "LoomAssetCore"}
    included, excluded = (EDGE, {CONTRACT}) if variant == "baseline" else ({CONTRACT}, EDGE)
    if not (required | included) <= modules or excluded & modules:
        raise RuntimeError(f"Unexpected {variant} link inputs: {sorted(modules)}")
    return sorted(modules)


def parse(lines):
    # Native Release uses whole-module optimisation. Count progress events,
    # never infer how many files were compiled from the single displayed file.
    compiled = Counter()
    links = 0
    duration = None
    for raw in lines:
        line = re.sub(r"\x1b\[[0-9;]*m", "", raw).strip()
        if done := measure.DONE.match(line):
            if done[1] in (None, SERVICE, SERVICE + ".exe"):
                duration = float(done[2])
        if step := measure.STEP.match(line):
            if match := re.match(r"Compiling ([\w.-]+)(?: |$)", step[1]):
                compiled[match[1]] += 1
            if step[1] in ("Linking LoomAssetService", "Linking LoomAssetService.exe"):
                links += 1
    if duration is None:
        raise RuntimeError("Missing native build completion")
    return dict(swift_seconds=duration, compiles=dict(compiled), core_compiles=compiled["LoomCore"],
                links=links)


def sample(package, folder, variant, case, cycle, marker=None):
    scratch = folder / "b"
    log = folder / f"{cycle}-{case}.log"
    measure.report(start=f"{variant}/{log.stem}")
    with log.open("xb") as out:
        start = time.perf_counter()
        result = subprocess.run([*FLAGS, "--scratch-path", scratch.as_posix()], cwd=package,
                                stdout=out, stderr=subprocess.STDOUT)
        seconds = round(time.perf_counter() - start, 3)
    lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    try:
        result.check_returncode()
        stats = parse(lines)
        release = scratch / "x86_64-unknown-windows-msvc/release"
        exe = release / "LoomAssetService.exe"
        if not exe.stat().st_size:
            raise RuntimeError("Empty service executable")
        # A Release linker may either discard or retain the unrelated Core
        # string. Only the server probe must survive optimisation and linking.
        accepted = {marker}
        if variant == "baseline" and case in ("private", "public"):
            accepted.add(measure.PREFIX + f"{case}_{cycle}".encode())
        if measure.find_marker(exe) not in accepted:
            raise RuntimeError("Missing or stale probe in executable")
        # SwiftPM can build loom-plans and its own copy of LoomCore while
        # preparing plugins. Keep those events in the timing and counts.
        # Only the product-specific link file proves what the service links.
        linked = link_inputs(release, variant)
        if case == "cold":
            stats["linked_modules"] = linked
            if not stats["links"] or not stats["compiles"].get(SERVER):
                raise RuntimeError("Missing cold service build events")
        stats["core_linked"] = "LoomCore" in linked
        if variant == "contract" and (EDGE - {"LoomCore"}).intersection(stats["compiles"]):
            raise RuntimeError("Contract service still compiles a client dependency")
        if case in ("server", "undo-server") and (not stats["compiles"].get(SERVER) or not stats["links"]):
            raise RuntimeError("A server edit must still compile and link")
        if variant == "baseline" and case.removeprefix("undo-") in ("private", "public") and not stats["core_compiles"]:
            raise RuntimeError("Baseline missed the edited LoomCore module")
    except Exception:
        measure.report(failed=log.stem, variant=variant, tail="\n".join(lines[-30:])[-3000:])
        raise
    record = dict(variant=variant, case=case, cycle=cycle, seconds=seconds, exe_bytes=exe.stat().st_size,
                  server_marker=bool(marker), **stats)
    with (folder / "results.jsonl").open("a", encoding="utf-8") as out:
        print(json.dumps(record), file=out)
    measure.report(**record)
    return record


def summary(rows):
    seconds = [row["seconds"] for row in rows]
    return dict(n=len(rows), median=statistics.median(seconds), low=min(seconds), high=max(seconds),
                core_compiles=sum(row["core_compiles"] for row in rows),
                links=sum(row["links"] for row in rows))


def series(voice, raw, server, answer, build):
    check(voice, raw)
    check(server, answer)
    cold = build("cold", 0)
    for attempt in range(1, 4):
        warm = build("warm", attempt)
        if not warm["compiles"] and not warm["links"]:
            break
    else:
        raise RuntimeError("No clean warm run")
    rows = defaultdict(list)
    for cycle in range(1, 4):
        check(voice, raw)
        rows["control"].append(build("control", cycle))
        for kind in (("public", "private") if cycle == 2 else ("private", "public")):
            changed, _ = measure.edit(raw, kind, cycle)
            with replace(voice, raw, changed):
                rows[kind].append(build(kind, cycle))
            rows["undo-" + kind].append(build("undo-" + kind, cycle))
    # Positive control outside the timing matrix. This branch survives -O.
    # The service is built but never run, and its original body is restored.
    probe = measure.PREFIX + b"asset_server"
    site = b"        LoomAssetProcessor.answer(request.payload)"
    change = (b'        if ProcessInfo.processInfo.environment["' + probe +
              b'"] == "1" { return .failure(.malformedInput) }\n'
              b'        return LoomAssetProcessor.answer(request.payload)')
    with replace(server, answer, once(answer, site, change)):
        build("server", 1, probe)
    build("undo-server", 1)
    check(voice, raw)
    check(server, answer)
    return dict(cold_seconds=cold["seconds"], exe_bytes=cold["exe_bytes"],
                cases={case: summary(samples) for case, samples in rows.items()})


def main(root, logs):
    if logs.is_relative_to(root):
        raise ValueError("Use a fresh log directory outside the checkout")
    package = root / "packages/LoomCompilerXPC"
    voice, raw = measure.checked_source(root)
    originals = checked_files(package)
    logs.mkdir(parents=True)

    def run(variant, answer):
        folder = logs / variant
        folder.mkdir()
        return series(voice, raw, package / ANSWER, answer,
                      lambda *args: sample(package, folder, variant, *args))

    with experiment(package, originals) as modified:
        results = {"contract": run("contract", modified)}
    for name, original in originals.items():
        check(package / name, original)
    results["baseline"] = run("baseline", originals[ANSWER])
    check(voice, raw)
    for name, original in originals.items():
        check(package / name, original)
    (logs / "summary.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    measure.report(product=SERVICE, summary=results, restored=True)


if __name__ == "__main__":
    main(*(Path(arg).resolve() for arg in sys.argv[1:]))

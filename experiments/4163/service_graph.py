"""Check the two Windows target closures without compiling any targets.

python -B experiments/host-x64/service_graph.py [BASE_CHECKOUT HEAD_CHECKOUT]
The default uses the pinned manifest copies in .work/host63/pkg.
"""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]


def toolchain():
    if (PROJECT / ".work/s64").is_dir() and (PROJECT / "swift_env.py").is_file():
        sys.path.insert(0, str(PROJECT))
        import swift_env
        env = swift_env.environment()
        return env, swift_env.executable(env, "swift")
    compiler = shutil.which("swift")
    if not compiler:
        raise RuntimeError("Swift for Windows is missing")
    return dict(os.environ), compiler


PACKAGE = "LoomCompilerXPC"
ASSET = "LoomAssetService"
COMPILER = "LoomCompileService"
HEAD = PACKAGE + "_head"


def closure(packages, start):
    seen = set()
    queue = deque([(PACKAGE, start)])
    while queue:
        pkg, item = queue.popleft()
        if (pkg, item) in seen:
            continue
        seen.add((pkg, item))
        target = next((t for t in packages[pkg]["targets"] if t["name"] == item), None)
        if target is None:
            raise ValueError(f"No target {pkg}/{item}")
        for edge in target["dependencies"]:
            (kind, args), = edge.items()
            condition = args[-1] if isinstance(args[-1], dict) else {}
            if condition.get("platformNames") and "windows" not in condition["platformNames"]:
                continue
            name = args[0]
            if kind == "target" or (kind == "byName" and any(
                    t["name"] == name for t in packages[pkg]["targets"])):
                queue.append((pkg, name))
            elif kind in ("product", "byName"):
                if kind == "byName":
                    declared = {Path(path["path"]).name for dep in packages[pkg]["dependencies"]
                                for path in dep.get("fileSystem", [])}
                    candidates = [k for k in declared if k in packages
                                  and any(p["name"] == name for p in packages[k]["products"])]
                    if len(candidates) != 1:
                        raise ValueError(f"Unresolved product {pkg}/{name} in {sorted(declared)}")
                    origin = candidates[0]
                else:
                    origin = args[1]
                provider = next((p for p in packages[origin]["products"] if p["name"] == name), None)
                if not provider:
                    raise ValueError(f"No product {origin}/{name}")
                queue.extend((origin, child) for child in provider["targets"])
            else:
                raise ValueError(f"Unexpected dependency: {edge!r}")
    return seen


def compare(before, after):
    service, changed = closure(before, ASSET), closure(after, ASSET)
    compiler = closure(before, COMPILER)
    if closure(after, COMPILER) != compiler or ("Loom", "LoomCore") not in compiler:
        raise ValueError("The compiler's dependency set changed or lacks LoomCore")
    removed = service - changed
    if not {("Loom", "LoomCore"), ("Loom", "LoomAssetClient"), (PACKAGE, "LoomAssetHelper")} <= removed:
        raise ValueError("An indirect route still reaches the asset client or Core")
    if changed - service != {(PACKAGE, "LoomAssetContract")}:
        raise ValueError("Unexpected new dependencies")
    required = {("Loom", "LoomAssetCore"), ("Loom", "LoomAssetWire"), ("PlatformServices", "PlatformServices"),
                ("PlatformIsolation", "IsolatedProcess"), (PACKAGE, "LoomAssetHelperServer")}
    if not required <= service & changed:
        raise ValueError("Missing shared service dependencies")
    return dict(asset_before=len(service), asset_after=len(changed), compiler_both=len(compiler),
                removed=sorted("/".join(pair) for pair in removed),
                added=sorted("/".join(pair) for pair in changed - service),
                shared_before=len(service & compiler), shared_after=len(changed & compiler),
                pair_before=len(service | compiler), pair_after=len(changed | compiler))


def main(roots):
    if sys.platform != "win32" or len(roots) not in (0, 2):
        raise SystemExit("Run on Windows, optionally with BASE_CHECKOUT HEAD_CHECKOUT")
    pins = json.loads((HERE / "packages.json").read_text(encoding="utf8"))
    sdk, swift = toolchain()
    version = subprocess.check_output([swift, "--version"], env=sdk, text=True, timeout=30)
    if "Swift version 6.4.4 " not in version or "x86_64-unknown-windows-msvc" not in version:
        raise RuntimeError(f"Expected Windows x64 Swift 6.4.4, found {version}")
    sources = {}
    for key, pin in pins.items():
        pkg = PACKAGE if key == HEAD else key
        folder = Path(roots[int(key == HEAD)]) / "packages" / pkg if roots else PROJECT / ".work/host63/pkg" / key
        data = (folder / "Package.swift").read_bytes().replace(b"\r\n", b"\n")
        if hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() != pin:
            raise RuntimeError(f"Unexpected input for {key}")
        if roots and key not in (HEAD, PACKAGE):
            copy = (Path(roots[1]) / "packages" / key / "Package.swift").read_bytes().replace(b"\r\n", b"\n")
            if copy != data:
                raise RuntimeError(f"Candidate changed {key}")
        sources[key] = data

    def dump(key):
        with tempfile.TemporaryDirectory(dir=sdk["TMP"], prefix="loom-graph-") as temp:
            (Path(temp) / "Package.swift").write_bytes(sources[key])
            output = subprocess.check_output(
                [swift, "package", "--manifest-cache", "none", "--cache-path", "cache",
                 "--config-path", "config", "--security-path", "security", "dump-package"],
                cwd=temp, env=sdk, timeout=120)
            return key, json.loads(output)
    with ThreadPoolExecutor(max_workers=2) as pool:
        packages = dict(pool.map(dump, pins))
    updated = packages.pop(HEAD)
    print(json.dumps(compare(packages, {**packages, PACKAGE: updated}), indent=2))


if __name__ == "__main__":
    main(sys.argv[1:])

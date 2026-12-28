# #4163 — why a LoomCore edit reaches both Windows document helpers

Source investigation on 28 December 2026. Follow-up to the [measured full-client build stages](PHASE_BREAKDOWN.md) and [issue comment](https://github.com/TelegramMessenger/telegram-macos/issues/4163#issuecomment-8156044033). No new build, speedup, change to helper isolation, or product code.

## Exact revisions

| | Measured historical checkout | Current source inspection |
| --- | --- | --- |
| Client | [cdf1db37](https://github.com/TelegramMessenger/telegram-macos/commit/cdf1db37a7a71ffe1e3dcf1669b95ee2c5298e4c) | [7cb1192d](https://github.com/TelegramMessenger/telegram-macos/commit/7cb1192dbba60f1e6c5aadad94ff4ee0d9bdaa00) |
| Loom | [57fc184e](https://github.com/TelegramMessenger/Loom/commit/57fc184eccf4eab2705d6e1e40b7f1ccbf1c0167) | [d5c8a02e](https://github.com/TelegramMessenger/Loom/commit/d5c8a02e8569f3dbf10889bfe11c0bf2cc26d1b9) |

The current Loom main was examined separately, not staged and built with today's client. The Windows source-level edges below occur in both revisions.

## A real dependency, not just a package declaration

Both executables have the same declared production targets (apart from their own entry point): DocumentPortableServer, DocumentXPC and IsolatedProcess. DocumentPortableServer reaches DocumentTextCore both directly and through DocumentImportCore. The TextDetection product from LoomTelegramAPI is a dependency of DocumentTextCore; on Windows TextDetection depends on LoomCore.

- [Old DocumentXPC, lines 28–29](https://github.com/TelegramMessenger/telegram-macos/blob/cdf1db37a7a71ffe1e3dcf1669b95ee2c5298e4c/packages/DocumentXPC/Package.swift#L28-L29), [81–87](https://github.com/TelegramMessenger/telegram-macos/blob/cdf1db37a7a71ffe1e3dcf1669b95ee2c5298e4c/packages/DocumentXPC/Package.swift#L81-L87).
- [Current DocumentXPC, lines 30–31](https://github.com/TelegramMessenger/telegram-macos/blob/7cb1192dbba60f1e6c5aadad94ff4ee0d9bdaa00/packages/DocumentXPC/Package.swift#L30-L31), [83–89](https://github.com/TelegramMessenger/telegram-macos/blob/7cb1192dbba60f1e6c5aadad94ff4ee0d9bdaa00/packages/DocumentXPC/Package.swift#L83-L89).
- [Old TextDetection product L22](https://github.com/TelegramMessenger/telegram-macos/blob/cdf1db37a7a71ffe1e3dcf1669b95ee2c5298e4c/packages/LoomTelegramAPI/Package.swift#L22), [current L23](https://github.com/TelegramMessenger/telegram-macos/blob/7cb1192dbba60f1e6c5aadad94ff4ee0d9bdaa00/packages/LoomTelegramAPI/Package.swift#L23).

Checked all 22 old and 10 current Swift files in DocumentTextCore. Only DocumentInlineMarkdownParser imports TextDetection or uses TextDetector. The call still exists [old L157](https://github.com/TelegramMessenger/telegram-macos/blob/cdf1db37a7a71ffe1e3dcf1669b95ee2c5298e4c/packages/DocumentXPC/Sources/DocumentTextCore/DocumentInlineMarkdownParser.swift#L157), [current L66](https://github.com/TelegramMessenger/telegram-macos/blob/7cb1192dbba60f1e6c5aadad94ff4ee0d9bdaa00/packages/DocumentXPC/Sources/DocumentTextCore/DocumentInlineMarkdownParser.swift#L66), despite the current Rust inline parser. The Swift TextDetector wrapper is byte-identical (git blob 005251ed070eb12bf1905674314e9c2553fbca6a) and the non-Darwin path [calls detectedTextLinks](https://github.com/TelegramMessenger/telegram-macos/blob/7cb1192dbba60f1e6c5aadad94ff4ee0d9bdaa00/packages/LoomTelegramAPI/Sources/TextDetection/TextDetector.swift). The shared detector implementation is still in [old LoomCore TextBuiltins.swift](https://github.com/TelegramMessenger/Loom/blob/57fc184eccf4eab2705d6e1e40b7f1ccbf1c0167/Sources/LoomCore/TextBuiltins.swift#L1297-L1316), [current TextBuiltins.swift](https://github.com/TelegramMessenger/Loom/blob/d5c8a02e8569f3dbf10889bfe11c0bf2cc26d1b9/Sources/LoomCore/TextBuiltins.swift#L1274-L1293). Dropping the dependency without preserving the actual detector would break the portable implementation or its link/range behavior. Do not duplicate the scanner or weaken the tests.

DocumentPortableServer and DocumentIcons also use LoomWireBytes, which is a separate [dependency-free target](https://github.com/TelegramMessenger/Loom/blob/d5c8a02e8569f3dbf10889bfe11c0bf2cc26d1b9/Package.swift#L78). A package-wide string search alone would confuse this with a LoomCore dependency and include unrelated products, e.g. Strings/Colors. The actual phone numbers product alone uses PlatformServices (old and current [L58](https://github.com/TelegramMessenger/telegram-macos/blob/7cb1192dbba60f1e6c5aadad94ff4ee0d9bdaa00/packages/Strings/Package.swift#L58)).

## Relation to the measured cost

The [old walker](https://github.com/TelegramMessenger/telegram-macos/blob/cdf1db37a7a71ffe1e3dcf1669b95ee2c5298e4c/packages/TelegramHost/linked.py) includes the folders of reachable targets in the fingerprint, and [the current walker](https://github.com/TelegramMessenger/telegram-macos/blob/7cb1192dbba60f1e6c5aadad94ff4ee0d9bdaa00/packages/TelegramHost/linked.py) retains that rule with exact sources/resources. VoiceBlob.swift lives in LoomCore, the source folder reached through the detector. Both helpers' dependent fingerprints are therefore expected to change for that file, consistent with the recorded four invalidations.

The build driver shares the helpers-build scratch folder for all helpers and builds DocumentService before DocumentFastService ([old L35](https://github.com/TelegramMessenger/telegram-macos/blob/cdf1db37a7a71ffe1e3dcf1669b95ee2c5298e4c/packages/TelegramHost/build.py#L35), [L141–146](https://github.com/TelegramMessenger/telegram-macos/blob/cdf1db37a7a71ffe1e3dcf1669b95ee2c5298e4c/packages/TelegramHost/build.py#L141-L146)). Thus the approximately 250 s reported for the first helper stage may include work shared with subsequent helpers; it is not proof of 250 s attributable to its own sources. Current helpers also include the TelegramRust native library; the [native-stamp check](https://github.com/TelegramMessenger/telegram-macos/blob/7cb1192dbba60f1e6c5aadad94ff4ee0d9bdaa00/packages/TelegramHost/build.py#L223-L241) remains necessary. A source edge cut alone does not prove a helper can be reused after an arbitrary engine change.

## Decision

No safe client-only removal of the real TextDetection dependency was identified. Keep the existing implementation and all helper checks. A future shared detector placement or an already-proven equivalent bridge would require preserved UTF-16 ranges, URL normalization, Unicode and malformed input behavior, parity tests on both portable OSes, and measured full-client before/after on one worker. Moving the engine implementation, duplicating code, or starting a separate Loom claim is not part of this investigation. Do not repeat the slower previous helper contract split.

## Reproducible source audit

Static checks use the exact manifests and source files, then exercise both real revisions of LinkedSources on an explicitly hand-transcribed Windows production graph projection. LoomCore is intentionally terminal in the fixture (reachability goal, not the full SwiftPM closure). The projected edge removal is only a counterfactual, not a proposed manifest patch. A synthetic second dependency path is a negative control. This does not run SwiftPM, compare actual linker inputs, prove exhaustive graph closure, or measure runtime. The source evidence above is independent of the fixture.

To reproduce, put the historical and current client checkouts (or copies of their packages directories) in directories 0 and 1 alongside the saved script below; place the corresponding Loom checkout beneath each as Loom. Use the exact revisions in the table. Run Python 3 with no Swift toolchain needed.

Local output on Linux x86_64:
```
3.12.16 source checks + manifest projection; not SwiftPM
cdf1db37: 22 DocumentTextCore files; TextDetection use: DocumentInlineMarkdownParser.swift; both helper closures include LoomCore + LoomWireBytes; removing only the modeled edge drops LoomCore, retains LoomWireBytes; entry point is the only difference in this projection. PASS
7cb1192d: 10 DocumentTextCore files; TextDetection use: DocumentInlineMarkdownParser.swift; both helper closures include LoomCore + LoomWireBytes; removing only the modeled edge drops LoomCore, retains LoomWireBytes; entry point is the only difference in this projection. PASS

Linux x86_64; exit 0.
```

<details><summary>check_dependencies.py</summary>

```python
"""Pinned-source checks plus a Windows manifest projection for LinkedSources.
This is not a swift package describe result or a compiler/build measurement.
The projection treats LoomCore (the reachability goal) as a terminal node.
"""
from pathlib import Path
import hashlib
import importlib.util
import sys
import tempfile

ROOT = Path(__file__).resolve().parent

def read(rev, path):
    return (ROOT / str(rev) / path).read_text(encoding="utf-8")

def blob(s):
    b = s.encode()
    return hashlib.sha1(f"blob {len(b)}\0".encode() + b).hexdigest()

def graph(rev, cut=False):
    # A projection of production target edges only, with Windows conditions
    # applied; targets beyond the goal LoomCore are deliberately not expanded.
    G = {}
    def add(pkg, target, *deps):
        G[pkg, target] = [(pkg, dep) if isinstance(dep, str) else dep for dep in deps]
    def pair(p, t): return (p, t)
    P = pair("PlatformServices", "PlatformServices")
    R = pair("TelegramRust", "TelegramRust")
    W = pair("Loom", "LoomWireBytes")
    D = "DocumentXPC"
    rust = (R,) if rev else ()
    add("Loom", "LoomCore")
    add("Loom", "LoomWireBytes")
    add("LoomTelegramAPI", "TextDetection", *([] if cut else [pair("Loom", "LoomCore")]))
    add("PlatformServices", "PathRaster")
    add("PlatformServices", "PlatformWindowsPathsNative")
    add("PlatformServices", "PlatformServices", "PathRaster", *rust, * (("PlatformWindowsPathsNative",) if rev else ()))
    add("BoundedInflate", "BoundedInflate", *rust)
    add("BoundedInflate", "BoundedInflateNative", "BoundedInflate")
    add("BoundedInflate", "ContentDigest")
    add("BoundedInflate", "PictureCompression", *rust)
    add("Svg", "SvgPlayback", *rust)
    add("Svg", "Svg", "SvgPlayback", pair("PlatformServices", "PathRaster"), *rust)
    add("SwiftMath", "SwiftMath", P, *rust)
    add("Strings", "PhoneNumbers", P)
    add("PlatformIsolation", "IsolatedProcessNative")
    add("PlatformIsolation", "IsolatedProcess", "IsolatedProcessNative", P)
    if rev:
        add("TelegramRust", "CTelegramRust")
        add("TelegramRust", "TelegramRust", "CTelegramRust")
    add(D, "DocumentRecords", *rust)
    add(D, "DocumentMessages", "DocumentRecords")
    add(D, "DocumentContactCore", "DocumentRecords", *rust)
    add(D, "DocumentTextCore", "DocumentRecords", pair("LoomTelegramAPI", "TextDetection"), *rust)
    add(D, "DocumentImportCore", "DocumentMessages", "DocumentRecords", "DocumentContactCore", "DocumentTextCore", *([pair("Strings", "PhoneNumbers"), R] if rev else []))
    add(D, "DocumentClientCore", "DocumentRecords", pair("BoundedInflate", "ContentDigest"), P)
    add(D, "DocumentXPC", "DocumentClientCore", "DocumentMessages", "DocumentRecords", pair("BoundedInflate", "ContentDigest"), P, *rust)
    add(D, "DocumentIcons", "DocumentRecords", pair("Svg", "Svg"), P, W, *rust)
    add(D, "DocumentPDF", pair("Svg", "Svg"), pair("BoundedInflate", "BoundedInflate"), *([] if rev else [pair("BoundedInflate", "ContentDigest")]), pair("PlatformServices", "PathRaster"), pair("BoundedInflate", "PictureCompression"), *rust)
    add(D, "DocumentWindowsPDFNative")
    add(D, "DocumentPortableServer", "DocumentIcons", "DocumentImportCore", "DocumentMessages", "DocumentPDF", "DocumentRecords", "DocumentTextCore", "DocumentXPC", pair("Svg", "Svg"), pair("SwiftMath", "SwiftMath"), P, W, "DocumentWindowsPDFNative", pair("BoundedInflate", "BoundedInflateNative"), *([] if rev else [pair("Strings", "PhoneNumbers")]))
    for service in ("DocumentService", "DocumentFastService"):
        add(D, service, "DocumentPortableServer", "DocumentXPC", pair("PlatformIsolation", "IsolatedProcess"))
    assert all(d in G for deps in G.values() for d in deps)
    return G

def run_walker(rev, graph):
    path = ROOT / str(rev) / "packages/TelegramHost/linked.py"
    spec = importlib.util.spec_from_file_location(f"linked_{rev}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with tempfile.TemporaryDirectory() as tmp:
        temp = Path(tmp)
        # SwiftPM describe-shaped *fixture*; one product per target. Product
        # names used by this graph match the manifests.
        packages = {}
        for (pkg, target), deps in graph.items():
            package = packages.setdefault(temp / pkg, dict(name=pkg, products=[], targets=[], dependencies=[]))
            package["products"].append(dict(name=target, targets=[target]))
            package["targets"].append(dict(name=target, path="Sources/" + target, sources=["Fixture.swift"], target_dependencies=[t for p,t in deps if p==pkg], product_dependencies=[t for p,t in deps if p!=pkg]))
            for p,t in deps:
                if p!=pkg and not any(d["identity"]==p for d in package["dependencies"]):
                    package["dependencies"].append(dict(identity=p, path=str(temp/p), type="fileSystem"))
        sources = module.LinkedSources(describe=lambda folder: packages[folder])
        out = {}
        for name in ("DocumentService", "DocumentFastService"):
            result = sources.of(temp/"DocumentXPC", name)
            out[name] = {str(p.relative_to(temp)) for p in result[1]}
        return out

def check(rev):
    manifest = read(rev,"packages/DocumentXPC/Package.swift")
    api = read(rev,"packages/LoomTelegramAPI/Package.swift")
    engine = read(rev,"Loom/Package.swift")
    detector = read(rev,"packages/LoomTelegramAPI/Sources/TextDetection/TextDetector.swift")
    root = ROOT/str(rev)/"packages/DocumentXPC/Sources/DocumentTextCore"
    src = sorted(root.glob("*.swift"))
    users = [p.name for p in src if "import TextDetection" in p.read_text() or "TextDetector." in p.read_text()]
    assert users == ["DocumentInlineMarkdownParser.swift"], users
    assert "for match in TextDetector.links(in: text)" in (root/users[0]).read_text()
    assert 'name: "DocumentTextCore", dependencies: ["DocumentRecords", .product(name: "TextDetection", package: "LoomTelegramAPI")' in manifest
    assert 'name: "DocumentImportCore", dependencies: ["DocumentMessages", "DocumentRecords", "DocumentContactCore", "DocumentTextCore"' in manifest
    assert 'name: "DocumentPortableServer", dependencies: [' in manifest
    assert '"DocumentImportCore", "DocumentMessages", "DocumentPDF", "DocumentRecords", "DocumentTextCore", "DocumentXPC"' in manifest
    assert 'services.map { .executableTarget(name: $0, dependencies: ["DocumentPortableServer", "DocumentXPC", process]' in manifest
    assert 'name: "TextDetection", dependencies: [.product(name: "LoomCore", package: "Loom", condition: .when(platforms: [.linux, .windows' in api
    assert '.target(name: "LoomWireBytes"),' in engine
    assert blob(detector) == "005251ed070eb12bf1905674314e9c2553fbca6a"
    assert "import LoomCore" in detector and "detectedTextLinks(in: text)" in detector
    assert "public func detectedTextLinks(in text:" in read(rev,"Loom/Sources/LoomCore/TextBuiltins.swift")
    g = graph(rev)
    intact = run_walker(rev,g)
    hypothetical = run_walker(rev,graph(rev,cut=True))
    core, wire = "Loom/Sources/LoomCore", "Loom/Sources/LoomWireBytes"
    for name in intact:
        assert core in intact[name] and wire in intact[name]
        assert core not in hypothetical[name] and wire in hypothetical[name]
        assert intact[name]-hypothetical[name] == {core}
    # Same closure except for their own entry point: not independent builds.
    assert intact["DocumentService"] ^ intact["DocumentFastService"] == {
        "DocumentXPC/Sources/DocumentService","DocumentXPC/Sources/DocumentFastService"}
    negative = graph(rev, cut=True)
    negative["PlatformServices", "PlatformServices"].append(("Loom", "LoomCore"))
    assert all(core in paths for paths in run_walker(rev, negative).values())
    print(f"{['cdf1db37','7cb1192d'][rev]}: {len(src)} DocumentTextCore files; TextDetection use: {users[0]}; both helper closures include LoomCore + LoomWireBytes; removing only the modeled edge drops LoomCore, retains LoomWireBytes; entry point is the only difference in this projection. PASS")

if __name__ == "__main__":
    print(sys.version.split()[0], "source checks + manifest projection; not SwiftPM")
    for rev in (0,1): check(rev)
```

</details>

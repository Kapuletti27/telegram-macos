"""Verify a *completed* measure_files.py job log. Counters are changed paths, never commands."""
import json
import math
import re
import statistics
import sys
from pathlib import Path, PureWindowsPath

PINS = {
    "814f749428b206e370756f23bbe8df62986d4e2d": "57fc184eccf4eab2705d6e1e40b7f1ccbf1c0167",
    "bb70614e4df1ba80a7cb2ff070b1dba0fe0d4f54": "57fc184eccf4eab2705d6e1e40b7f1ccbf1c0167",
    "63182acc299a069bc3df1a292d750bdba71a26d0": "41ba261d763b173e0c5110789619662f8da9e50d",
    "cdf1db37a7a71ffe1e3dcf1669b95ee2c5298e4c": "57fc184eccf4eab2705d6e1e40b7f1ccbf1c0167",
}
COUNTERS = ("objects", "modules", "executables", "libraries")


def require(ok, why):
    if not ok:
        raise ValueError(why)


def records(lines):
    for line in lines:
        require("##[error]" not in line, "Actions error")
        raw = re.sub(r"^\d{4}-\d\d-\d\dT[\d:.]+Z\s+", "", line).strip()
        if raw.startswith("{"):
            item = json.loads(raw)
            require(isinstance(item, dict) and "failed" not in item, "failed sample")
            yield item


def canonical(obj):
    return json.dumps(obj, sort_keys=True, allow_nan=False)


def check(data):
    data = list(data)
    stream = iter(data)
    hdr = next(stream, {})
    client = hdr.get("client")
    require(client in PINS and hdr.get("loom") == PINS[client], "unknown client or Loom")
    require(hdr.get("trace") is False and hdr.get("commands_counted") is False, "wrong driver")
    require(hdr.get("observations") == "output paths with changed mtime_ns or size", "wrong units")
    kind = data[1].get("grouped") if len(data) > 1 else None
    if kind is not None:
        require(kind in ("private", "public") and next(stream) == {"grouped": kind}, "unknown group")
    rows, jobs = [], set()

    def take(case, cycle):
        label = f"{cycle}-{case}"
        require(next(stream, {}) == {"start": label}, "expected " + label)
        r = next(stream, {})
        require(r.get("case") == case and type(r.get("cycle")) is int and r["cycle"] == cycle,
                "sample order " + label)
        seconds = r.get("seconds")
        require(type(seconds) in (float, int) and math.isfinite(seconds) and seconds > 0, "time")
        require(type(r.get("jobs")) is int and r["jobs"] in (2, 4), "parallelism")
        jobs.add(r["jobs"])
        require(len(jobs) == 1, "parallelism changed")
        stamps = r.get("changed_stamps")
        require(type(r.get("stamp_count")) is int and r["stamp_count"] >= 0 and
                isinstance(stamps, list) and all(isinstance(s, str) and s.strip() for s in stamps)
                and stamps == sorted(set(stamps)), "invalid fingerprints")
        for group in ("app", "helpers"):
            output = r[group]
            for field in (*COUNTERS, "changed", "removed", "observed"):
                require(type(output[field]) is int and output[field] >= 0, "output count")
            require(output["observed"] > 0, "no output coverage")
            targets, products = output.get("by_target"), output.get("products")
            require(isinstance(targets, dict) and len(targets) <= 24 and
                    all(type(x) is int and x > 0 for x in targets.values()) and
                    sum(targets.values()) <= output["changed"] and isinstance(products, list)
                    and all(isinstance(s, str) for s in products)
                    and len(products) == min(24, output["executables"] + output["libraries"]),
                    "invalid output detail")
            require(sum(output[k] for k in COUNTERS) == output["changed"] <= output["observed"],
                    "inconsistent outputs")
            if kind and rows:
                before = rows[-1][group]["observed"]
                require(output["removed"] <= before and
                        0 <= output["observed"] - before + output["removed"] <= output["changed"],
                        "impossible inventory")
        if kind:
            exe = PureWindowsPath(r.get("verified_exe", ""))
            require(exe.is_relative_to(PureWindowsPath("D:/t/packages/TelegramHost/.build/out"))
                    and ".." not in exe.parts and exe.name.casefold() == "telegram.exe"
                    and (not rows or exe == PureWindowsPath(rows[0]["verified_exe"])),
                    "inconsistent executable")
            require(r["stamp_count"] >= max(1, len(stamps)) and
                    (not rows or r["stamp_count"] == rows[0]["stamp_count"]), "stamp count")
            if case == "control":
                require(not stamps, "unstable control")
        edit = case in ("private", "public")
        path = PureWindowsPath(r["evidence"])
        if edit:
            require(path.is_absolute() and ".." not in path.parts and
                    path.is_relative_to(PureWindowsPath("D:/t/packages/TelegramHost/.build")) and
                    not {"helpers", "helpers-build", "checkouts", "repositories", "artifacts", ".git"}.intersection(p.lower() for p in path.parts),
                    "unexpected marker path")
            if kind:
                require(path == exe, "different marker path")
            binary = path.name.lower() == "telegram.exe"
            obj = (not kind and path.is_relative_to(PureWindowsPath("D:/t/packages/TelegramHost/.build/out")) and
                   path.name.lower().startswith("voiceblob") and path.suffix.lower() in (".o", ".obj")
                   and "loomcore" in str(path).lower())
            require((binary or obj) and r["app"]["executables" if binary else "objects"],
                    "no application evidence")
        else:
            require(r["evidence"] == "absent", "marker survived undo")
            if case.startswith("undo-"):
                binary = PureWindowsPath(rows[-1]["evidence"]).name.lower() == "telegram.exe"
                require(r["app"]["executables" if binary else "objects"], "undo without output")
        rows.append(r)
        return r

    def quiet(r):
        return all(not r[g][k] for g in ("app", "helpers") for k in ("objects", "modules"))

    for attempt in (1, 2, 3):
        if quiet(take("warm", attempt)):
            break
    else:
        raise ValueError("never reached warm state")
    for n in (1, 2, 3):
        require(quiet(take("control", n)), "control recompiled")
        if not kind:
            for case in (("public", "private") if n == 2 else ("private", "public")):
                take(case, n)
                take("undo-" + case, n)
    names = ("control", "private", "undo-private", "public", "undo-public")
    if kind:
        names = ("control", kind, "undo-" + kind)
        for n in (1, 2, 3):
            take(kind, n)
        take("undo-" + kind, 0)
        require(all(
            r["stamp_count"] and "LoomCompileService" in r["changed_stamps"]
            and all(r[g]["executables"] and product in map(str.casefold, r[g]["products"])
                    for g, product in (("app", "telegram.exe"), ("helpers", "loomcompileservice.exe")))
            for r in rows[-4:]),
            "missing executable or helper invalidation")
    final = next(stream, {})
    if kind:
        require(final.get("stamps_restored") is True, "missing fingerprint restoration")
    require(final.get("restored") is True, "missing restoration")
    require(canonical(rows) == canonical(list(stream)), "missing or different JSONL cleanup copy")
    totals, output = {}, {}
    for name in names:
        group = [r for r in rows if r["case"] == name]
        times = [r["seconds"] for r in group]
        totals[name] = dict(n=len(times), median=statistics.median(times), low=min(times), high=max(times))
        output[name] = dict(**totals[name], evidence=[r["evidence"] for r in group],
                            changed_stamps=[r["changed_stamps"] for r in group],
                            changed_paths={g: {k: [r[g][k] for r in group] for k in COUNTERS}
                                           for g in ("app", "helpers")})
    require(canonical(final["summary"]) == canonical(totals), "incorrect time summary")
    return dict(client=client, loom=hdr["loom"], jobs=jobs.pop(), results=output)


if __name__ == "__main__":
    with Path(sys.argv[1]).open(encoding="utf-8-sig") as log:
        print(json.dumps(check(records(log)), indent=2))

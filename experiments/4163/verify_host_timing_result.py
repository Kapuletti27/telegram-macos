import json
import math
from pathlib import Path
from statistics import mean

p = Path(__file__).with_name("host-timing-pair-52394803126.json")
d = json.loads(p.read_text())
rows = d["observations"]
keys = ["direct-warm-0", "direct-control-1", "timed-control-2", "timed-control-3",
        "direct-control-4", "direct-private-1", "direct-undo-1", "timed-private-2", "timed-undo-2"]
assert d["order"] == keys == list(rows)
assert set(d["log_copies"]) == set(keys) and all(n == 2 for n in d["log_copies"].values())
assert d["complete"]["complete"] and d["complete"]["restored"] and d["complete"]["stamps_restored"]
assert d["complete"]["observations"] == 9 and d["complete"]["control_path"] == "early-return"
assert len({r["executable"] for r in rows.values()}) == 1
for key,r in rows.items():
    mode,case,cycle = key.split("-")
    assert (r["mode"],r["case"],r["cycle"]) == (mode,case,int(cycle))
    assert math.isfinite(r["seconds"]) and r["seconds"] > 0
    assert r["probe"] == ("WINDOWS_LOOM_REBUILD_4163_private_" + cycle if case=="private" else None)
    assert set(r["outputs"]) == {"app","helpers"}
    assert all(g["observed"] > 0 and g["removed"] == 0 for g in r["outputs"].values())
    if case == "control":
        assert r["early_return"] and not r["changed_stamps"]
        assert all(g["changed"] == 0 for g in r["outputs"].values())
    if case in ("private","undo"):
        assert not r["early_return"] and "LoomCompileService" in r["changed_stamps"]
        assert "Telegram.exe" in r["outputs"]["app"]["products"]
        assert "LoomCompileService.exe" in r["outputs"]["helpers"]["products"]
    if mode == "timed":
        t = r["timeline"]
        assert t["status"] == "returned" and t["jobs"] == d["metadata"]["jobs"]
        assert t["driver_sha256"] == d["metadata"]["driver_sha256"] == t["expected_normalized_sha256"]
        phases = t["phases"]
        assert phases["main"]["calls"] == 1
        assert all(p == "main" or p.rsplit("/",1)[0] in phases for p in phases)
        for phase,x in phases.items():
            assert x["failed"] == 0 and x["calls"] > 0
            assert x["wall_ns"] >= x["self_ns"] >= 0
            kids = [v["wall_ns"] for k,v in phases.items() if "/" in k and k.rsplit("/",1)[0] == phase]
            assert x["self_ns"] + sum(kids) == x["wall_ns"]
        assert sum(x["self_ns"] for x in phases.values()) == phases["main"]["wall_ns"]
        assert t["load_ns"] + phases["main"]["wall_ns"] <= r["seconds"]*1e9
        if case in ("private","undo"):
            assert phases["main/build_app"]["calls"] == 1
            assert phases["main/build_helpers/build_helper/run.swift_build"]["calls"] == 6
print("PASS: nine records, order, duplicates, markers, output summaries, stamp-restoration report, and four phase trees")
for mode in ("direct","timed"):
    times=[r["seconds"] for r in rows.values() if r["mode"]==mode and r["case"]=="control"]
    print(f"{mode} no-change controls: {', '.join(f'{t:.3f}' for t in times)} s; mean {mean(times):.3f} s")
for case in ("private","undo"):
    a,b = rows[f"direct-{case}-1"],rows[f"timed-{case}-2"]
    wall=b["seconds"]
    p=b["timeline"]["phases"]
    h=p["main/build_helpers"]["wall_ns"]/1e9
    app=p["main/build_app"]["wall_ns"]/1e9
    fingerprints=p["main/build_helpers/fingerprints"]["wall_ns"]/1e9
    print(f"{case}: direct {a['seconds']:.3f} s, timed {wall:.3f} s, mean not estimated; difference {(wall/a['seconds']-1)*100:+.3f}%")
    print(f"  helper phase {h:.3f} s ({h/wall*100:.2f}%), app phase {app:.3f} s ({app/wall*100:.2f}%), remainder {wall-h-app:.3f} s; helper fingerprints {fingerprints:.3f} s (nested)")

# #4163 — where the completed full Windows builds spent time (28 December 2026)

These are new attributions from the two already completed Windows x64 full TelegramHost measurements, **not new builds**. No change to product code or helper isolation; no speedup is claimed.

- Private: [run 51966769797, job 160672226991](https://github.com/Kapuletti27/Loom/actions/runs/51966769797/job/160672226991), EPYC 9V45.
- Public: [run 52006496406, job 160798591209](https://github.com/Kapuletti27/Loom/actions/runs/52006496406/job/160798591209), EPYC 9V74.
- Each worker: Windows Server 2022 x64, 2 cores / 4 threads, 16 GiB, Swift 6.4.4 NoAsserts, Debug Telegram / Release helpers, 4 warm-build jobs; no other workload of ours. Never pool workers or compare these two series as an optimization.
- Client [cdf1db37](https://github.com/TelegramMessenger/telegram-macos/commit/cdf1db37a7a71ffe1e3dcf1669b95ee2c5298e4c); Loom [57fc184e](https://github.com/TelegramMessenger/Loom/commit/57fc184eccf4eab2705d6e1e40b7f1ccbf1c0167). Driver [ff768d436](https://github.com/Kapuletti27/telegram-macos/blob/ff768d43616921dba49d55958d731f5e34b702f2/experiments/4163/grouped_host.py).

The workflows preserve the first ten matching build lines and last 35 matching completion/link/probe lines. In all 16 sections, the SwiftPM completion durations occur in two identical ordered copies. Each control/warm section has one completion in each copy; each edit/undo has exactly five. The pinned [build.py](https://github.com/TelegramMessenger/telegram-macos/blob/cdf1db37a7a71ffe1e3dcf1669b95ee2c5298e4c/packages/TelegramHost/build.py#L35) builds Telegram first ([lines 300–307](https://github.com/TelegramMessenger/telegram-macos/blob/cdf1db37a7a71ffe1e3dcf1669b95ee2c5298e4c/packages/TelegramHost/build.py#L300-L307)), then iterates helper fingerprints in declaration order ([131–170](https://github.com/TelegramMessenger/telegram-macos/blob/cdf1db37a7a71ffe1e3dcf1669b95ee2c5298e4c/packages/TelegramHost/build.py#L131-L170)). Four changed helper fingerprints are independently recorded in each edit/undo and the product path counters include their executables. The recorded completion vector therefore maps in order to Telegram, DocumentService, DocumentFastService, LoomAssetService, LoomCompileService. On controls, only the Telegram completion is visible.

Completion duration is SwiftPM's reported elapsed build time, not compiler CPU time or individual Swift invocations. The public workflow copies selective excerpts, not all raw per-build logs; attribution depends on the pinned sequential driver and exact expected cardinality, not on named timing spans. Other time is total subprocess wall time minus printed completion durations; it includes all unclassified work and is not attributed to a specific cause. The original checked records confirm all markers, the two copies and final undo/restoration; no new UI, runtime, compile or test claim is made.

## Three edit samples per worker (seconds)

| Phase | Private median (range) | Public median (range) |
|---|---:|---:|
| Telegram | 132.090 (131.490–136.210) | 411.960 (403.670–416.930) |
| DocumentService | 249.850 (249.420–253.690) | 385.290 (370.180–388.290) |
| DocumentFastService | 4.210 (4.190–5.170) | 6.540 (6.200–7.730) |
| LoomAssetService | 3.680 (3.620–4.380) | 8.820 (8.030–9.390) |
| LoomCompileService | 6.130 (5.940–7.190) | 390.060 (378.160–393.430) |
| all helpers | 263.680 (263.360–270.430) | 792.470 (762.570–797.080) |
| other | 108.276 (106.540–110.085) | 147.961 (145.757–151.443) |
| helper fraction percent | 52.375 (52.335–52.463) | 58.375 (58.123–58.598) |

The helper sum is calculated per build, then summarized, not the sum of separate medians. Helpers make up 52.375% median of total private edits and 58.375% of public edits. DocumentService alone accounts for about 250 seconds of the private edit on that worker, even though only four application object paths changed. Public edits also make LoomCompileService expensive. Before attempting another separation, trace the actual current document-service and compiler-service dependency graph and check whether a reduction is available within the claimed scope; prior two-helper split was not a win. This result is not a proposal to skip correctness checks or reuse stale helper outputs.

## All extracted rows (seconds; each vector was matched twice)

| Series | Case | Whole build | Telegram | DocumentService | DocumentFastService | LoomAssetService | LoomCompileService | Other |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| private | 1-warm | 130.699 | 47.66 | — | — | — | — | 83.039 |
| private | 1-control | 98.574 | 22.37 | — | — | — | — | 76.204 |
| private | 2-control | 99.352 | 22.20 | — | — | — | — | 77.152 |
| private | 3-control | 98.835 | 22.36 | — | — | — | — | 76.475 |
| private | 1-private | 516.725 | 136.21 | 253.69 | 5.17 | 4.38 | 7.19 | 110.085 |
| private | 2-private | 503.446 | 131.49 | 249.85 | 4.21 | 3.68 | 5.94 | 108.276 |
| private | 3-private | 501.990 | 132.09 | 249.42 | 4.19 | 3.62 | 6.13 | 106.540 |
| private | 0-undo-private | 511.663 | 133.13 | 255.41 | 4.47 | 4.00 | 6.28 | 108.373 |
| public | 1-warm | 178.782 | 67.95 | — | — | — | — | 110.832 |
| public | 1-control | 134.359 | 31.32 | — | — | — | — | 103.039 |
| public | 2-control | 133.392 | 30.69 | — | — | — | — | 102.702 |
| public | 3-control | 132.024 | 30.37 | — | — | — | — | 101.654 |
| public | 1-public | 1352.391 | 411.96 | 385.29 | 7.73 | 9.39 | 390.06 | 147.961 |
| public | 2-public | 1365.453 | 416.93 | 388.29 | 6.54 | 8.82 | 393.43 | 151.443 |
| public | 3-public | 1311.997 | 403.67 | 370.18 | 6.20 | 8.03 | 378.16 | 145.757 |
| public | 0-undo-public | 1304.995 | 397.92 | 373.85 | 6.01 | 7.80 | 375.07 | 144.345 |

## Reproduction

Use the entire timestamped job log from each Actions job. In the existing checkout, save the code below as `experiments/4163/phase-breakdown/breakdown_host_log.py` (it imports the existing `check_host_log.py` one directory above), and run `python3 -B experiments/4163/phase-breakdown/breakdown_host_log.py JOB.log`. Check Actions job success independently. For the tests below, save the two logs as `private.log` / `public.log` in the same directory.

Local verification: Linux x86_64, Python 3.12.16. Both successful job logs retrieved; no Actions error lines. Kept only JSON records and timestamped completion/measurement lines for local fixtures. Existing host analyzer at blob 6b7c651e4bc92f26f26e53c5edec08f04eb70905: 6 tests passed (0.027s). New extraction: 6 tests passed (0.011s), including missing, corrupted, duplicate, impossible and missing-section cases. No new CI or Swift build.

```python
"""Attribute existing group logs' SwiftPM completion durations, not compiler counts.

Only the two grouped Windows jobs pinned to cdf1db37 are supported. The cleanup
prints the first 10 matching lines and the last 35 duration/link/probe lines;
accept only exact duplicated completion vectors with the expected cardinality.
The original driver recorded total wall time independently.
"""
import json
import re
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from check_host_log import check, records, require

CLIENT = "cdf1db37a7a71ffe1e3dcf1669b95ee2c5298e4c"
# cdf1db37 packages/TelegramHost/build.py HELPERS dictionary insertion order.
HELPERS = ("DocumentService", "DocumentFastService", "LoomAssetService", "LoomCompileService")
TIMESTAMP = re.compile(r"^\d{4}-\d\d-\d\dT[\d:.]+Z\s+")
SECTION = re.compile(r"MEASUREMENT (\d+-(?:warm|control|private|public|undo-private|undo-public))\.log")
DURATION = re.compile(r"Build complete! \(([\d,]+\.\d{2}) secs\)")


def durations(lines):
    groups, current = {}, None
    for line in lines:
        body = TIMESTAMP.sub("", line).strip()
        if match := SECTION.fullmatch(body):
            current = match[1]
            require(current not in groups, "duplicate measurement section")
            groups[current] = []
        elif current and (match := DURATION.fullmatch(body)):
            groups[current].append(float(match[1].replace(",", "")))
    return groups


def breakdown(lines):
    lines = list(lines)
    data = list(records(lines))
    result = check(data)
    require(result["client"] == CLIENT and result["jobs"] == 4, "unsupported source or job count")
    kind = data[1].get("grouped")
    require(kind in ("private", "public"), "expected grouped series")
    final, = [i for i, row in enumerate(data) if "summary" in row]
    samples = data[final+1:]
    groups = durations(lines)
    require(set(groups) == {f"{r['cycle']}-{r['case']}" for r in samples}, "missing or extra section")
    detail = []
    for row in samples:
        label = f"{row['cycle']}-{row['case']}"
        names = ("Telegram", *[h for h in HELPERS if h in row["changed_stamps"]])
        expected = set() if row["case"] in ("warm", "control") else set(HELPERS)
        require(set(row["changed_stamps"]) == expected, "unexpected helper set: " + label)
        values = groups[label]
        n = len(names)
        require(len(values) == 2*n and values[:n] == values[n:], "incomplete or different copies: " + label)
        require(all(v > 0 for v in values), "nonpositive duration")
        phases = dict(zip(names, values[:n]))
        total = row["seconds"]
        remainder = round(total - sum(phases.values()), 3)
        require(remainder >= 0, "durations exceed wall time: " + label)
        detail.append(dict(case=row["case"], cycle=row["cycle"], wall_seconds=total,
                           swiftpm_seconds=phases, other_seconds=remainder))
    edits = [r for r in detail if r["case"] == kind]
    def stats(xs):
        return {"median": statistics.median(xs), "low": min(xs), "high": max(xs)}
    split = {phase: stats([r["swiftpm_seconds"][phase] for r in edits])
             for phase in ("Telegram", *HELPERS)}
    split["all_helpers"] = stats([round(sum(r["swiftpm_seconds"][h] for h in HELPERS), 2) for r in edits])
    split["other"] = stats([r["other_seconds"] for r in edits])
    split["helper_fraction_percent"] = stats([round(100*sum(r["swiftpm_seconds"][h] for h in HELPERS)/r["wall_seconds"], 3) for r in edits])
    return {"group": kind, "client": result["client"], "loom": result["loom"],
            "samples": detail, "edit_summary": split}


if __name__ == "__main__":
    print(json.dumps(breakdown(Path(sys.argv[1]).read_text().splitlines()), indent=2))

```

```python
import unittest
from pathlib import Path
from breakdown_host_log import breakdown

class TestBreakdown(unittest.TestCase):
    def setUp(self):
        self.logs = {k: Path(k + ".log").read_text().splitlines() for k in ("private", "public")}

    def test_two_complete_jobs(self):
        for k, expected in (("private", (132.09, 249.85, 263.68)), ("public", (411.96, 385.29, 792.47))):
            with self.subTest(k=k):
                result = breakdown(self.logs[k])
                self.assertEqual(result["group"], k)
                self.assertEqual(len(result["samples"]), 8)
                self.assertEqual(tuple(result["edit_summary"][p]["median"] for p in ("Telegram", "DocumentService", "all_helpers")), expected)

    def test_missing_duration(self):
        lines = self.logs["private"].copy()
        i = next(i for i, l in enumerate(lines) if "Build complete! (133.13 secs)" in l)
        del lines[i]
        with self.assertRaisesRegex(ValueError, "incomplete or different copies"):
            breakdown(lines)

    def test_corrupted_duration_copy(self):
        lines = self.logs["public"].copy()
        i = next(i for i, l in enumerate(lines) if "Build complete! (397.92 secs)" in l)
        lines[i] = lines[i].replace("397.92", "397.93")
        with self.assertRaisesRegex(ValueError, "incomplete or different copies"):
            breakdown(lines)

    def test_duplicate_measurement(self):
        lines = self.logs["private"].copy()
        i = next(i for i, l in enumerate(lines) if "MEASUREMENT 0-undo-private.log" in l)
        lines.insert(i, lines[i])
        with self.assertRaisesRegex(ValueError, "duplicate measurement section"):
            breakdown(lines)

    def test_impossible_sum(self):
        lines = [l.replace("Build complete! (397.92 secs)", "Build complete! (9999.92 secs)") for l in self.logs["public"]]
        with self.assertRaisesRegex(ValueError, "durations exceed wall time"):
            breakdown(lines)

    def test_missing_section(self):
        lines = [l for l in self.logs["private"] if "MEASUREMENT 0-undo-private.log" not in l]
        with self.assertRaisesRegex(ValueError, "missing or extra section"):
            breakdown(lines)

if __name__ == "__main__":
    unittest.main()

```

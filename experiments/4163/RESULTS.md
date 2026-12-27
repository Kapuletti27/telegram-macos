# What a Loom change rebuilds on Windows x64

[Task 4163](https://github.com/TelegramMessenger/telegram-macos/issues/4163#issuecomment-8086521137) · 26 December 2026

## Decision

Keep the current dependency for now. Extracting the asset service contract made the two helpers together 3.19% faster on a private body change but 10.21% slower on a public method. The public edit cost an extra 103.55 s by the difference of medians. All three public edits took longer. Nothing here establishes a speedup for Telegram.exe.

## Running the helpers in order

[Job and logs](https://github.com/Kapuletti27/Loom/actions/runs/51916605176/job/160513861512) · [Measurement driver](https://github.com/Kapuletti27/telegram-macos/blob/57e24dad9c5187dd12f8aafbc29db71844e22491/experiments/4163/pair_bench.py) · [Change under test](https://github.com/Kapuletti27/telegram-macos/compare/814f749428b206e370756f23bbe8df62986d4e2d...bb70614e4df1ba80a7cb2ff070b1dba0fe0d4f54)

Windows Server 2022 x64 on one hosted AMD EPYC 7763 worker with 2 cores, 4 threads and 16 GiB. No concurrent workload of mine. Swift 6.4.4 NoAsserts, Release, no manifest cache. Loom 57fc184e. Each checkout shared one build folder between LoomAssetService and LoomCompileService. The checkout that went first alternated. Cells show the median and range of three warm runs, in seconds. Times include input fingerprinting.

| Change | Base 814f7494 | Split bb70614e | Change in median |
|---|---:|---:|---:|
| None | 14.3584 (14.2987–14.6976) | 14.6318 (14.6007–14.7044) | +1.90% |
| Private body | 506.3954 (505.6038–513.0713) | 490.2479 (489.6030–495.4461) | −3.19% |
| Public method | 1014.0542 (1011.6043–1021.0144) | 1117.6082 (1117.1892–1126.5086) | +10.21% |

The number of links went from three to two, but Core still compiled once per edit. Its compilation moved from the first service to the second. With the public change, LoomCompileService alone took 1102.5–1111.8 seconds in the split version. One cold run per checkout took 1263.49 and 1348.44 s respectively.

Checked all 30 builds against their JSONL echoes, the alternating order, component times, link counts, input fingerprints, public markers and summaries. The private probe checks build activity. The public marker reached each rebuilt executable and disappeared on undo. A separate change to the asset server rebuilt it even with the split. The original input fingerprints returned after each group was undone, and the final source checks passed.

[The single-service prototype](https://github.com/Kapuletti27/Loom/actions/runs/51921177117/job/160528509981) reduced the private edit from 298.786 to 6.548 seconds on a different baseline. It omits the next service that still needs Core. Its times cannot be added to or subtracted from the table above.

## Full application baselines

The [original](https://github.com/Kapuletti27/Loom/actions/runs/51919446852/job/160522965445) and [updated](https://github.com/Kapuletti27/Loom/actions/runs/51927632212/job/160549174629) clients have different revisions, build layouts and workers. Neither has the split. Analyze each successful job separately using its complete plain-text job log with timestamps.

```sh
python -B -m unittest discover -s experiments/4163 -p test_check_host_log.py
python -B experiments/4163/check_host_log.py JOB.log
```

Check the job conclusion in Actions separately. A partial log or an interrupted series cannot support a three-run comparison. The counters are output paths whose size or modification time changed. They do not count compiler invocations. An object marker proves less than an executable marker, so the report preserves the exact path.

### Original Windows x64 job stopped during the second public edit

[51919446852](https://github.com/Kapuletti27/Loom/actions/runs/51919446852/job/160522965445) was cancelled at the 350-minute limit. [Seven completed records](partial-51919446852.json) matched the seven JSONL copies printed during cleanup. The first warm rebuild took 236.159 s. There was only **one** complete private/public cycle on this runner (Windows 2022, Swift 6.4.4, four build jobs).

| Step | Seconds | App object paths changed | All tracked app paths changed |
| --- | ---: | ---: | ---: |
| Control 1 | 174.934 | 0 | 0 |
| Private body | 1997.915 | 4 | 7 |
| Undo private | 1369.414 | 4 | 7 |
| Public method | 2291.257 | 289 | 294 |
| Undo public | 2243.685 | 289 | 294 |
| Control 2 | 177.488 | 0 | 0 |

Both markers reached Telegram.exe and disappeared on the respective undo. The fingerprints for DocumentFastService, DocumentService, LoomAssetService and LoomCompileService changed on both edits. There is no second public observation, final restoration check or three-sample median. These data do not establish a client speedup.

### Shorter protocol for a job that cannot fit the limit

The inactive template grouped-host.yml.in is scoped to the public Loom fork. Pin the driver revision before use. Each worker builds the unmodified full client and runs one edit family. After warming up it records three controls, three successive edits, and a single timed undo. The public edits add a method and then rename it twice. They are not three independent additions from a clean tree. Keep each worker's controls and range with its own samples. Do not pool the two machines or compare their medians as a speedup.

The grouped driver checks the actual changed path of the executable, all probe markers, helper output and fingerprints, and the restored bytes. The analyzer requires a complete series plus its duplicate cleanup records. Run all tests with `python -B -m unittest discover -s experiments/4163 -v`. The tests use synthetic files and do not measure Windows performance.


### Updated Windows x64 job stopped during the third private edit

[51927632212, job 160549174629](https://github.com/Kapuletti27/Loom/actions/runs/51927632212/job/160549174629) completed its clean full-app build and then was cancelled at 350 minutes during `3-private`. [Twelve complete records](partial-51927632212.json) match the twelve JSONL cleanup copies exactly. Client `cdf1db37a7a71ffe1e3dcf1669b95ee2c5298e4c`, Loom `57fc184eccf4eab2705d6e1e40b7f1ccbf1c0167`, Windows x64, Swift 6.4.4 NoAsserts, four build jobs. Counters are observed changed output paths, not invocations.

| Completed step | Cycle 1 seconds | Cycle 2 seconds | Cycle 3 seconds | App object paths changed (each completed sample) | All tracked app paths changed |
| --- | ---: | ---: | ---: | ---: | ---: |
| Control | 173.056 | 178.360 | 174.802 | 0 | 0 |
| Private body | 960.828 | 939.487 | — | 4 | 7 |
| Undo private | 950.148 | 931.677 | — | 4 | 7 |
| Public method | 1846.696 | 1819.517 | — | 289 | 294 |
| Undo public | 1828.087 | 1826.227 | — | 289 | 294 |

Warm build: 233.068 s, no tracked output changes. Both completed edit families invalidated the four fingerprints (DocumentFastService, DocumentService, LoomAssetService, LoomCompileService). Each marker reached the actual `Telegram.exe` and disappeared upon the corresponding completed undo. No final source/fingerprint restoration summary for the interrupted third cycle and no third edit observation. Neither run should be pooled with another revision or worker; no before/after optimization or client speedup was measured.

The observed time budget explains why the old serial schedule did not fit: setup and first warm build ended about 142 minutes into the job, then the two public edits plus undos alone consumed 122 minutes, with two private edit/undo pairs about 63 minutes. A separate worker per family with three consecutive edits (distinct public interface names) plus one final undo and three controls changes the protocol, not the candidate source. Report each worker independently and do not treat the sequential edit series as a set of independent clean-tree changes. The grouped driver and log checker passed all 15 synthetic unit tests; these are not timing data.

### Grouped Windows x64: completed private-body family

[51966769797, private job 160672226991](https://github.com/Kapuletti27/Loom/actions/runs/51966769797/job/160672226991) concluded **success**. The full unmodified TelegramHost was built first. Client `cdf1db37a7a71ffe1e3dcf1669b95ee2c5298e4c`, Loom `57fc184eccf4eab2705d6e1e40b7f1ccbf1c0167`, workflow `7987fca0b31f78b365d9d339141fb41f0994c526`, driver `ff768d43616921dba49d55958d731f5e34b702f2`. Windows Server 2022 Datacenter x64, GitHub-hosted AMD EPYC 9V45 (2 exposed cores, 4 logical processors, approximately 16 GiB RAM), Swift 6.4.4 NoAsserts, four build jobs, debug client. This is the untouched dependency layout, not a before/after optimization.

| Step | Run 1 seconds | Run 2 seconds | Run 3 seconds | Median (range), seconds | App object / all changed paths | Helper all changed paths |
| --- | ---: | ---: | ---: | --- | --- | --- |
| Warm | 130.699 | — | — | — | 0 / 0 | 0 |
| Unchanged control | 98.574 | 99.352 | 98.835 | 98.835 (98.574–99.352) | 0 / 0 | 0, 0, 0 |
| Private body edit | 516.725 | 503.446 | 501.990 | 503.446 (501.990–516.725) | 4 / 7 each | 11, 7, 7 |
| Final undo | 511.663 | — | — | — | 4 / 7 | 9 |

The edits were sequential on the same worker (different private markers, one undo). All three edited markers reached the same actual `Telegram.exe` under TelegramHost's Debug-windows-x86_64 Products directory; the final undo removed them, restored the source and fingerprints, and relinked the application. All three edits and the undo invalidated DocumentFastService, DocumentService, LoomAssetService and LoomCompileService. Every edit changed three app executable paths (Telegram.exe, loom-plans.exe, loom-screens.exe) and four app object paths; controls changed none. The inventories stayed at 17,198 app and 4,573 helper paths. These are observed changed output paths, not compiler-command counts.

[Eight verified records and checked summary](grouped-private-51966769797.json): the pinned analyzer at [bb3ba648](https://github.com/Kapuletti27/telegram-macos/blob/bb3ba648b1cb23aecdb0bd34e548697b9bab8947/experiments/4163/check_host_log.py) accepted the **entire successful job log**, all 8 ordered records, their 8 identical JSONL cleanup copies, final restoration and timing summary. The 15 synthetic driver/analyzer tests also pass locally.

The earlier [public group 160672226800](https://github.com/Kapuletti27/Loom/actions/runs/51966769797/job/160672226800) failed in the initial full build before any timed edit. Its log reported a failure touching the resource bundle and a nonzero SwiftCompile exit. The public run below used a fresh worker and limited the cold build to two jobs. A successful build on that worker does not establish the cause of the earlier failure.

### Full Windows x64 build after a public API change

[Completed job 160798591209](https://github.com/Kapuletti27/Loom/actions/runs/52006496406/job/160798591209) · [Workflow](https://github.com/Kapuletti27/Loom/blob/465b97bbc91a1aeb2c23f506ebba197f0d00b322/.github/workflows/measure-grouped-host-4163.yml) · [Driver](https://github.com/Kapuletti27/telegram-macos/blob/ff768d43616921dba49d55958d731f5e34b702f2/experiments/4163/grouped_host.py) · [Eight build records and checked summary](grouped-public-52006496406.json)

TelegramHost Debug at [cdf1db37](https://github.com/TelegramMessenger/telegram-macos/commit/cdf1db37a7a71ffe1e3dcf1669b95ee2c5298e4c) with Loom [57fc184e](https://github.com/TelegramMessenger/Loom/commit/57fc184eccf4eab2705d6e1e40b7f1ccbf1c0167), Windows Server 2022 x64, Swift 6.4.4 NoAsserts, EPYC 9V74, two cores, four threads, 16 GiB. All timed builds ran on one GitHub-hosted worker with four jobs and no concurrent workload of mine. Times cover the complete `TelegramHost/build.py` subprocess. Inventory scans and marker checks ran outside the interval.

| Build | Seconds in execution order | Median, s | Range, s | Changed app paths | Changed helper paths |
| --- | --- | ---: | --- | ---: | --- |
| Warm-up | 178.782 | — | — | 0 | 0 |
| Unchanged | 134.359, 133.392, 132.024 | 133.392 | 132.024–134.359 | 0 | 0 |
| Public method | 1352.391, 1365.453, 1311.997 | 1352.391 | 1311.997–1365.453 | 294 each | 13, 9, 9 |
| Undo | 1304.995 | — | — | 294 | 11 |

Each edit introduced a distinct public method name and marker in `LoomCore/VoiceBlob.swift`. The driver found exactly the current marker in the same `Telegram.exe` after each edit. Undo removed all markers and restored the source and all 12 fingerprints. DocumentFastService, DocumentService, LoomAssetService and LoomCompileService changed fingerprints on each edit and on undo.

Of the 294 app output paths that changed each time, 289 were objects, two were modules and three were executables (`Telegram.exe`, `loom-plans.exe`, `loom-screens.exe`). Counts use modification time or size. The driver lists at most 24 target names. This limits attribution, and the path counts do not measure compiler invocations. Inventories held at 17,198 app and 4,573 helper paths. The private-body measurements above ran on a different worker. These baselines establish no improvement in build or runtime speed.

To check the full timestamped job log, run `python -B experiments/4163/check_host_log.py path/to/job.log` and compare the output with `checked_summary` in the linked JSON. The check covers the build order, the eight cleanup copies, all summary statistics and the final restoration flags.

# #4163: full Windows host timing comparison

[Completed GitHub Actions job 162068151209](https://github.com/Kapuletti27/Loom/actions/runs/52394803126/job/162068151209)
(29 December 2026 UTC), success. One standard hosted Windows Server 2022
x64 worker (2 physical cores, 4 logical processors, 17,174,360,064 bytes
RAM), Swift 6.4.4, fixed 4 jobs.

- Evidence: [c3f1e066](https://github.com/Kapuletti27/telegram-macos/commit/c3f1e066c3202c25f9eb93bf7d97c689dd683ab4)
- Runner: [4d9c5c0b](https://github.com/Kapuletti27/Loom/commit/4d9c5c0b6c3fa2a4b78166c21e1999333a523164)
- Client `6884dfa840d54df5a4e3afb10adeebb278990d31`
- Loom `0632493b11fe8f18b3ade96536981f67b4f494f7`
- Public iOS `ab2c2ee06f717e6dbec69c5429e68085cc60f389`
- Normalized driver SHA-256
  `e70ab376339dd8ad95a23a45fb0dfb3f160aacecb72cc688e00b981eff72b225`.

The previous synthetic failure is fixed: Windows ran 71 tests (69 passed,
2 skipped until the pinned source copies were available), then passed both
pinned-source suites (8/8 and 7/7). Native prerequisites, full application
build, and all nine subsequent driver observations succeeded. The comparator
verified the actual executable's path/name, private marker present only after
the edit, marker absent after undo, output changes and helper stamp transitions,
and final source/stamp restoration. The job also checked source diffs with git.

## Observed process wall time (seconds)

| Phase | Direct | Instrumented |
| --- | ---: | ---: |
| Initial warm build (not an early return) | 154.036 | — |
| No-change control 1 | 1.387 | 1.241 |
| No-change control 2 | 1.267 | 1.310 |
| Private edit | 525.519 | 526.413 |
| Undo | 521.634 | 531.047 |

The controls ran in ABBA order and all four took the driver's early-return
path. They changed no observed outputs or stamps. The control rows above are
grouped by mode (not simultaneous pairs). The warm run fell through the
driver but metadata and stamps did not change; it is not an edit sample.
There is only one edit/undo per mode, so the observed +0.170% and +1.804%
differences do not establish statistical overhead or a speedup.

## The instrumented driver separates the actual application build

| Inclusive phase, seconds | Private edit | Undo |
| --- | ---: | ---: |
| Whole driver subprocess | 526.413 | 531.047 |
| build_helpers | 362.210 (68.81%) | 363.487 (68.45%) |
| build_app | 155.735 (29.58%) | 159.486 (30.03%) |
| Remaining process wall | 8.468 | 8.074 |
| build_helpers / fingerprints (already in helpers) | 14.132 | 14.906 |
| build_helpers / six swift build waits (already in helpers) | 339.556 | 340.169 |

Nested phase accounting uses inclusive wall time, not a sum of overlapping
parent and child phases. The measured helper phase includes shared dependency
work, actual Swift build waits, and fingerprinting; it is **not** the app phase
or individual helper CPU usage. The two edits and two undos changed six app
output files each, including Telegram.exe and loom-screens.exe, and six
helper executable products in all four rebuilds (the first direct edit also
changed three tooling executables). Seven named stamps changed each time,
including LoomCompileService. No observed outputs were removed.

## Verification and limits

The [structured observations](host-timing-pair-52394803126.json) contain the
nine unique JSON records and their original observation order from the
public CI log. The two copies of each record (live report and final dump)
were parsed and compared for exact JSON value equality; all nine match.
The data file retains one copy per observation; the copy counts describe
the log extraction. The independent offline [accounting check](verify_host_timing_result.py)
checks the records, including exact integer parent/child/self time sums
and that all self times sum to main wall time. It checks reported markers,
output summaries and restoration flags; it does not re-read the executables
or raw stamps on the historical runner.

Linux x86_64 / Python 3.12.16:

```text
$ python3 -B verify_host_timing_result.py
PASS: nine records, order, duplicates, markers, output summaries, stamp-restoration report, and four phase trees
direct no-change controls: 1.387, 1.267 s; mean 1.327 s
timed no-change controls: 1.241, 1.310 s; mean 1.276 s
private: direct 525.519 s, timed 526.413 s, mean not estimated; difference +0.170%
  helper phase 362.210 s (68.81%), app phase 155.735 s (29.58%), remainder 8.468 s; helper fingerprints 14.132 s (nested)
undo: direct 521.634 s, timed 531.047 s, mean not estimated; difference +1.804%
  helper phase 363.487 s (68.45%), app phase 159.486 s (30.03%), remainder 8.074 s; helper fingerprints 14.906 s (nested)
```

No UI sample launch, screenshot, current-loom build, Mac/Linux full build,
multi-run uncertainty estimate, independent person review, or performance
improvement has been established by this experiment. No product code was
changed. This result validates the opt-in measurement method at the pinned
source revisions and supplies one decomposition of real full-driver times.

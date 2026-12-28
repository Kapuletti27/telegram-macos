# #4163 — opt-in full Windows host driver timeline

The previous [phase breakdown](PHASE_BREAKDOWN.md) left 76–77 s of the
control and approximately 106–110 s of the private edit unattributed.
The original logs start and stop at selected build steps. This experiment
adds a main-thread timeline to the actual full build driver, rather than
treating standalone helper timings as application rebuilds.

Pin: telegram-macos loom `5dd6cfac04f84e73e50e4a6a3547b0b598a7a09b`,
`packages/TelegramHost/build.py` blob `15e9f8e751ca77194d83ff36d78ff35921e2eaaf`.
The normalized source SHA256 is pinned in the script; any other source is
rejected pending review. CRLF checkouts are accepted and the actual bytes'
digest is saved separately. This is fork-only test tooling, not a change
to the production build driver or shared build-speed tools.

## Usage (Windows, staged engine and fresh pinned checkout)

From the evidence branch, with an existing external output directory:

```powershell
python -B experiments/4163/host_timing.py --checkout D:/t --engine D:/e --output D:/timings/control-1.json --jobs 4
```

The wrapper calls the original build.py main with --engine and --jobs
(default Debug, normal prerequisites and helpers). No --only-app or
--unchecked. Original stdout and errors remain available to the caller.
The JSON gives nested inclusive wall and exclusive self nanoseconds,
call counts, and exception counts. Non-overlapping self totals sum to
the main wall interval. Driver-load time is separate; the script does
not persist arguments or raw logs. The main thread includes wait time for
parallel workers, not summed worker CPU time. Main self is still
unclassified; module calls and subprocess/compiler internals are not all
individually traced. products/run.swift_build includes --show-bin-path,
not a second application compilation. A failed run may lack load_ns;
a normal main return alone is not proof of a rebuilt, runnable product.

## Verification

Cloud Linux x86_64, Python 3.12.16; actual pinned driver's source was
checked for phase names and its main guard. For the source audit only,
place a copy of the pinned build.py next to the tests as build.pinned.py.
It is not part of this commit. Synthetic baseline verifies the direct
CLI output and argument preservation; failure propagation/exit code,
thread exclusion, nesting and accounting have separate tests.

```text
test_cli_exit_status_restored (test_host_timing.TimingTests.test_cli_exit_status_restored) ... ok
test_exact_accounting (test_host_timing.TimingTests.test_exact_accounting) ... ok
test_nested_failure_propagates_and_restores (test_host_timing.TimingTests.test_nested_failure_propagates_and_restores) ... ok
test_pinned_source_names_and_guard (test_host_timing.TimingTests.test_pinned_source_names_and_guard) ... ok
test_preserve_cli_output_and_argv (test_host_timing.TimingTests.test_preserve_cli_output_and_argv) ... ok
test_repeated_calls_aggregate (test_host_timing.TimingTests.test_repeated_calls_aggregate) ... ok
test_unknown_driver_rejected (test_host_timing.TimingTests.test_unknown_driver_rejected) ... ok
test_worker_calls_are_not_double_counted (test_host_timing.TimingTests.test_worker_calls_are_not_double_counted) ... ok

----------------------------------------------------------------------
Ran 8 tests in 0.096s

OK
```

No full Windows build or application launch was run for this change.
No speedup is claimed. Next: validate wrapper overhead against the
unmodified driver on the same worker, then collect separate comparable
warm control / private edit / undo runs of the full client on the exact
client and Loom revisions. Record hashes, OS, jobs, log build markers,
artifact/stamp validity and actual `--sample` launch separately. Reject
early no-change returns as rebuild measurements. Do not resume obsolete
incomplete jobs or compare standalone service timings to the application.

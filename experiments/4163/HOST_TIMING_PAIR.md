# #4163 — same-worker Windows x64 full-driver comparison

This is a fork-only experiment. It does not modify the production driver,
the Loom probe permanently, the shared build tools or on-disk cache rules.
It follows the prior timeline tool ([HOST_TIMING.md](HOST_TIMING.md)).

## Identical inputs

- Client loom: 6884dfa840d54df5a4e3afb10adeebb278990d31.
- Client-pinned Loom: 0632493b11fe8f18b3ade96536981f67b4f494f7.
- Public Telegram-iOS mirror: ab2c2ee06f717e6dbec69c5429e68085cc60f389 (not the inaccessible private gitlink).
- Source blobs: driver 15e9f8e751ca77194d83ff36d78ff35921e2eaaf, probe be75e7608c1e60bf9c3fc6170c252519df711944.
- Windows Server 2022 x64 standard GitHub-hosted worker, Swift 6.4.4 NoAsserts, Debug app / Release helpers. The initial full unwrapped build chooses four jobs or two on the specifically diagnosed memory failure; every measurement uses that same count. No credentials persisted, no paid or self-hosted runner, no shared cache change.

## Test sequence

After a full unwrapped build, run one warm-up, then four unchanged
controls in direct / timed / timed / direct order on the same worker.
Controls are classified as early-return or normal paths and must all
match. Output metadata and helper stamps must remain unchanged.

Then run one private body edit and undo directly, and one private body
edit and undo with the timeline wrapper. Each edit inserts a distinct
equal-length marker, preserving the return value. The *whole* executable
must contain exactly the expected marker, not just an object or helper.
Undo must remove the marker and restore source bytes and helper stamps.
The edited and reverted application executable and compiler-helper
output must be observed changing; successful process exit alone is not
evidence. Timed rows must have non-overlapping nested accounting and
a successful app build phase for each changed input. Main-thread waits
are wall time, not worker CPU time. All JSON/report paths stay outside
source and engine; stdout and exit code are from the actual driver.

The two no-change controls per mode are not a stable performance
benchmark, and one private edit and undo per mode cannot establish a
general rebuild overhead or speedup. It is a first real-driver validation,
not a replacement for the prior three-sample baselines. If the current
driver returns early on controls, characterize those as early-return cost,
not rebuild cost. A full sample launch is still a separate test; absent a
successful launch, this only validates rebuild outputs.

## Local tests (Linux x86_64 / Python 3.12.16)

The two pinned source copies are audit inputs only, not committed.
The simulated series exercises all modes, verifies output marker and
stamp transitions, rejects malformed timeline accounting and checks
source restoration both on success and injected failure.

```text
test_current_pinned_source (test_compare_host_timing.CompareTests.test_current_pinned_source) ... ok
test_failed_edit_restores_source_and_stops (test_compare_host_timing.CompareTests.test_failed_edit_restores_source_and_stops) ... ok
test_failure_stale_digest_and_skipped_build (test_compare_host_timing.CompareTests.test_failure_stale_digest_and_skipped_build) ... ok
test_full_simulated_series_validates_binary_and_stamp (test_compare_host_timing.CompareTests.test_full_simulated_series_validates_binary_and_stamp) ... ok
test_nested_accounting_and_actual_build_phase (test_compare_host_timing.CompareTests.test_nested_accounting_and_actual_build_phase) ... ok
test_order_and_restoration (test_compare_host_timing.CompareTests.test_order_and_restoration) ... ok
test_cli_exit_status_restored (test_host_timing.TimingTests.test_cli_exit_status_restored) ... ok
test_exact_accounting (test_host_timing.TimingTests.test_exact_accounting) ... ok
test_nested_failure_propagates_and_restores (test_host_timing.TimingTests.test_nested_failure_propagates_and_restores) ... ok
test_pinned_source_names_and_guard (test_host_timing.TimingTests.test_pinned_source_names_and_guard) ... ok
test_preserve_cli_output_and_argv (test_host_timing.TimingTests.test_preserve_cli_output_and_argv) ... ok
test_repeated_calls_aggregate (test_host_timing.TimingTests.test_repeated_calls_aggregate) ... ok
test_unknown_driver_rejected (test_host_timing.TimingTests.test_unknown_driver_rejected) ... ok
test_worker_calls_are_not_double_counted (test_host_timing.TimingTests.test_worker_calls_are_not_double_counted) ... ok

----------------------------------------------------------------------
Ran 14 tests in 0.063s

OK
```

Workflow YAML parsed with PyYAML BaseLoader; asserted exact fork/branch/path,
read-only permissions, single standard hosted runner, no matrix, no secrets
or persisted credentials. PowerShell and actual Windows full-client
execution have not been verified locally. No performance result is claimed.

## Follow-up: canonical input paths (2026-12-29 MSK)

Windows hosted run [52384700684](https://github.com/Kapuletti27/Loom/actions/runs/52384700684)
stopped at the initial synthetic unit tests (70 discovered, 67 passed,
one error, two pinned-source checks skipped before checkout).
`test_full_simulated_series_validates_binary_and_stamp` raised
`Unexpected application executable`; the production build was not reached.
The logs do not establish the exact spelling of the Windows temporary path.

Reproduced the same failure locally with an existing directory followed by
`..` in the checkout path. The comparator resolved the reported executable
but compared it against a lexical scratch path when called directly.
Normalize root, engine and log paths once at the common entry point, before
the containment check; the CLI uses the same entry point. The executable
name, existence, location, identity, marker, stamp, output and timeline
checks are unchanged. Added an aliased log-path regression test ensuring
an output directory inside the input checkout is rejected before creation.

Linux x86_64 / Python 3.12.16, exact pinned source copies:

```text
$ python3 -B -m unittest discover -v
# Original comparator with the strengthened tests:
ERROR: test_canonical_log_path_keeps_containment_check
ERROR: test_full_simulated_series_validates_binary_and_stamp
RuntimeError: Unexpected application executable
Ran 71 tests
FAILED (errors=2)

# Corrected comparator, same tests:
Ran 71 tests
OK
```

The simulated nine-observation series still checks the executable and all
marker/stamp transitions; both pinned sources were audited. No actual
Windows build duration, full-client launch, or improvement is claimed.

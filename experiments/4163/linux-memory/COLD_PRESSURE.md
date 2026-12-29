# #4163 — cold app compilation under memory pressure (next experiment)

The [previous warm comparison](RESULT_52449802940.md) reached about 3.1 GiB
in an 8 GiB leaf, without sustained pressure. This is a **different
workload**, not a rerun of the private ChatListRow edit. It does not change
production scheduling.

## Proposed hosted Linux trial

Use a standard public GitHub-hosted x64 Linux runner, the previously
qualified cgroup v2 measurement wrapper and a pinned, compatible full
TelegramHost source/engine/iOS triple. Build the full Debug client once
with the stable environment from `warm_builds.environment()`, establish
its unchanged hit and retain the helpers and native outputs. Stage all
dependencies before timing, and verify the source pins and ancestry,
compiler versions, cgroup ancestors, available memory and disk.
No parallel builds.

Run the new driver against that prepared tree:

    python3 -B -u experiments/4163/linux-memory/cold_pressure.py CLIENT ENGINE RUNNER_TEMP/new-cold4163

The runner creates one new directory outside the source/engine and probe
checkout. It copies only the ready helper directory into a clean SwiftPM
app scratch directory; no app build database, object files, generated
modules, or last-build stamp are seeded. It uses the normal
`build.py --only-app --scratch` command (not a helper-only build, and not
a clean build of every native library). It verifies the ready helper
contents before/after each trial, the default effective CPU affinity,
fresh scope, unchanged memory/CPU policy, ELF/stamp and link on a successful
cold trial, and an exact unchanged-build hit afterward. Both job counts
use the same absolute scratch path. The first owned trial scratch is
removed before the second; raw reports and logs remain. Non-OOM failures,
missing records, mismatched input fingerprints and controls stop the
comparison. A recorded, unsuccessful OOM is a failure, not a speed sample.
An unrecorded failure is not automatically classified as OOM.

One exploratory pair (default jobs then half; one cold build plus a
no-change control for each successful variant). Each command runs in a
fresh cgroup with 8 GiB memory.max, 3 GiB memory.high, zero swap and no CPU
quota. The explicit high watermark induces reclaim/throttling only if
actual usage warrants it; it is not equivalent to a physical 3 GiB RAM
machine. The evidence gate requires high/max events *and* at least one
second of full PSI stall, not merely a peak near the cap. Record wall
time, charged memory peak, high/max, OOM and PSI totals for each command.
The previous native qualification verifies 8 GiB/no-swap scopes but
**does not exercise MemoryHigh**; still qualify this new policy on the
future runner. At least one build must show meaningful pressure to make
this follow-up informative. The last successful variant can be started
with offline --sample if it is retained; otherwise report the missing
sample and retain the original baseline. No visible UI change.

This intentionally shares already built native libraries, helpers,
OS/file caches, package downloads, and source tree, not an entirely cold
machine. The first/second order is confounded with cache warming and host
noise. Even a successful pair is diagnostic only, not a statistically
supported speed improvement or reason to change default_jobs. Before any
production proposal, repeat meaningful comparisons in alternating order
with the current supported loom combination and relevant CPU/memory caps.

## Local verification

No Swift build or cgroup service was started for this tooling commit.
The earlier 33 fixture tests and 11 new fixture tests pass (44 total).
New tests cover pressure versus cap alone, OOM versus success, policy,
command, scope, missing PSI, status, fresh same-path scratch, preserved
baseline helpers, no-change controls, source fingerprint and worker drift,
non-OOM errors and existing-directory protection. This is synthetic
orchestration coverage; real scratch reuse, disk space, MemoryHigh and
host build are still unverified. The workflow and real CI have not been
sent. See COLD_PRESSURE_TESTS.txt for the complete local output.

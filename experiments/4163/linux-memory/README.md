# Linux low-memory build-job experiment (#4163)

This is measurement tooling, not a change to the default job count. The narrow
scope follows [miuton's released investigation](https://github.com/TelegramMessenger/telegram-macos/issues/4163#issuecomment-8169867193).
It does not repeat CPU-affinity #4480, fixed-flag experiments, the Rust cache,
or the previous Windows timing work.

## First tested component

`measure_cgroup.py` executes one explicitly supplied command without changing
its arguments, captures monotonic process wall time, command status and
cgroup-v2 memory, OOM, swap-event and pressure observations. It refuses an
unlimited/mismatched `memory.max`, a shared or non-leaf scope, changed scope
limits/CPU affinity and reset counters. It never creates, changes or resets
a cgroup. Its own process, child processes and charged page cache are included;
this is cgroup memory, not compiler RSS or app runtime memory.
`scope_peak_bytes` is the absolute observed high-water mark, not a difference:
when no new peak is observed it is null. Missing kernel counters remain null.
Swap events indicate limit-related events, not total swap I/O; only reported
swap counters are available. A failed command is a measured failure, not a
successful build; status must be checked.

Run each invocation in a *fresh, dedicated leaf* of cgroup v2, with the same
CPU affinity, CPU quota, memory limit and swap limit for both job-count
variants. The caller must independently confirm the fresh scope, ancestor
limits, isolation, available host resources and that no competing builds
or background processes share it. Do not infer effective capacity from
the local limit alone. The wrapper does not provision the scope. An example
after an appropriate isolated scope has been provisioned and exec'd into:

```sh
python3 experiments/4163/linux-memory/measure_cgroup.py \
  --memory-max-bytes 8589934592 --log one-build.log --result one-build.json -- \
  python3 packages/TelegramHost/build.py --engine /path/to/prepared-engine --jobs 2
```

Use distinct log/result names; existing files will not be overwritten. Only
synthetic cgroup fixtures and one real child process against synthetic
counters have been tested so far. See `TESTS.txt`. The present Linux
environment does not expose its cgroup mount, and the measurement fails
before launching the command (exit 2). No native cgroup behavior, full
TelegramHost build, UI/sample, improvement or job heuristic is claimed.

## Planned qualification (not run)

On one standard free Linux hosted runner, first prove that dedicated scopes
are visible and collect a small native memory/exit-status smoke test; if the
runner's controls don't support this, stop rather than report misleading
measurements. Establish a full pinned client/Loom/engine baseline outside
the measured series. Use the same build tree and source restoration for each
run; isolate the memory experiment without changing CPU affinity or jobs
flags elsewhere. At each supported budget, compare the actual default
job count against a fixed smaller positive count in the same constrained
environment. Discard none of the failure records. At least three alternating
pairs per variant with identical edit/undo and no-change controls, verified
executable and relevant stamps before/after, output and source integrity.
Use full-driver wall time and explicit phases, do not conflate helpers with
the application or claim speedup from a single run. Report median/range,
failed/OOM runs, pressure and available swap counters. If there is no
meaningful win, retain existing default behavior. An actual code change
would need independent review and a current full application sample check.

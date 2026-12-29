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
  --memory-max-bytes 8589934592 --log "$RUNNER_TEMP/one-build.log" --result "$RUNNER_TEMP/one-build.json" -- \
  python3 packages/TelegramHost/build.py --engine /path/to/prepared-engine --jobs 2
```

Keep logs/results outside the client, engine and any scanned source or output
tree. Even untracked logs alter the TelegramHost fingerprint, as do most
environment variables. The wrapper rejects paths inside its own Git checkout.
Use distinct names and a stable build environment across transient services.

`TESTS.txt` records the initial 17 tests at b1bc0bb6. The expanded suite
checks the output path, memory controls, missing OOM counters, retention of
failed measurements and qualification checks. In the local sandbox the
cgroup mount is unavailable, so native trials require the hosted worker.

## Worker qualification

On a standard hosted Linux runner in the public fork, run both commands.

```sh
python3 -B -m unittest discover -s experiments/4163/linux-memory -v
python3 -B experiments/4163/linux-memory/qualify.py "$RUNNER_TEMP/tg4163"
```

The latter creates two transient system services with the runner UID, an
8 GiB cap and zero swap. Each touches 64 MiB and exits with a known status
(0 or 7). Check both raw reports in Actions. A missing or invalid result is
a failed trial. Never pool such trials with successful builds. A successful
qualification only checks the measurement path. Repeat the checks on the
worker used for actual builds.

## Pinned warm-build comparison

The Ubuntu job for this fork is in Kapuletti27/Loom on branch
`experiment/linux-memory-scheduling-4163`, workflow
`.github/workflows/warm-linux-memory-4163.yml`. It checks out three pinned
sources and runs the probe from a separate checkout.

- Telegram client `6884dfa840d54df5a4e3afb10adeebb278990d31`
- Loom gitlink `0632493b11fe8f18b3ade96536981f67b4f494f7`
- Public Telegram-iOS `ab2c2ee06f717e6dbec69c5429e68085cc60f389`

This is an earlier public build combination. The latest pair had reported
engine API mismatches (telegram-macos #7077 and #7135). Do not use this
baseline alone to justify a change on the current branch.

`warm_builds.py` stages no dependencies. After the workflow stages them, it
calls the stock TelegramHost driver, using one Debug build tree. It requires
a genuine unchanged-build hit after warm-up. The driver supplies its own
default worker count. Each of three pairs compares that count with half as
many jobs, in alternating order. Each configuration has three phases.

1. Insert an ephemeral string in the implementation of ChatListRow.init.
2. Restore the original source bytes and rebuild.
3. Run again without edits and require the existing program and stamp.

Each trial uses a separate 8 GiB service with swap disabled. Both counts are
explicit, and the environment stays fixed. A source change must change the
input and output stamps and toggle the marker inside the linked ELF. A control
must preserve the stamp, executable metadata and exact no-change notice.
A failed trial stops the series. Keep its evidence and do not infer a speedup
or the outcome of unattempted trials. Job logs contain the machine details,
raw reports, checks, wall-time medians and ranges for complete series.
The final offline sample is a startup check only.

The memory peak includes charged cache and the wrapper. Shared pages may
already be charged to another cgroup. This measures a warm build under a
per-service memory budget, not an entire low-memory laptop. No default or
shipping code is changed by this experiment.

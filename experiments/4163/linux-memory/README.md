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

## Build plan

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

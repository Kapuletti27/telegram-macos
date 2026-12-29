"""Check the Linux worker before measuring TelegramHost. No build is run."""
import json
import os
from pathlib import Path
import subprocess
import sys

from measure_cgroup import check_outputs

HERE = Path(__file__).resolve().parent
BUDGET = 8 * 1024 ** 3
PAYLOAD = 64 * 1024 ** 2
CHILD = """
import os, sys
data = bytearray(int(sys.argv[1]))
for offset in range(0, len(data), 4096):
    data[offset] = 1
print(os.getuid(), len(data))
sys.exit(int(sys.argv[2]))
"""


def verify(report, expected_status, unit):
    if not report.get("valid") or report.get("status") != expected_status:
        raise ValueError("missing valid child status")
    if Path(report["scope"]).name != unit:
        raise ValueError("wrong transient service")
    limits = report["limits"]
    if (limits["memory.max"], limits["memory.swap.max"], limits["memory.high"]) != (
            str(BUDGET), "0", "max"):
        raise ValueError("unexpected memory limits")
    if (report.get("scope_peak_bytes") or 0) < PAYLOAD:
        raise ValueError("could not observe the allocated memory")
    if any(report["delta"]["events"][k] for k in ("oom", "oom_kill")):
        raise ValueError("unexpected OOM")
    return limits, report["affinity"], report["kernel"]


def trial(folder, status):
    unit = f"tg4163-{os.getpid()}-{status}.service"
    result, log = folder / f"{status}.json", folder / f"{status}.log"
    # Run the measurement as the ordinary runner. Keep transient unit identifiers
    # out of the environment hashed by TelegramHost's incremental build driver.
    command = [
        "sudo", "-n", "systemd-run", "--quiet", "--collect", "--wait", "--pipe",
        "--service-type=exec", "--same-dir", "--unit", unit,
        "--uid", str(os.getuid()), "--gid", str(os.getgid()),
        "-p", "CPUWeight=100", "-p", f"MemoryMax={BUDGET}", "-p", "MemorySwapMax=0",
        "/usr/bin/env", "-i", "PATH=/usr/bin:/bin", "LANG=C.UTF-8",
        "/usr/bin/python3", "-B", str(HERE / "measure_cgroup.py"),
        "--memory-max-bytes", str(BUDGET), "--log", str(log), "--result", str(result),
        "--", "/usr/bin/python3", "-B", "-c", CHILD, str(PAYLOAD), str(status)]
    proc = subprocess.run(command, check=False, timeout=60)
    print(f"{unit} supervisor exit {proc.returncode}", flush=True)
    if not result.is_file() or not result.stat().st_size:
        raise ValueError("missing measurement, including possible wrapper termination")
    print(result.read_text(), flush=True)
    report = json.loads(result.read_text())
    if proc.returncode != int(status != 0):
        raise ValueError("wrapper status did not distinguish success from failure")
    if log.read_text().strip() != f"{os.getuid()} {PAYLOAD}":
        raise ValueError("child identity or output mismatch")
    return verify(report, status, unit)


def main(folder):
    if os.getuid() == 0 or os.getenv("GITHUB_ACTIONS") != "true":
        raise SystemExit("run as the hosted Actions user")
    check_outputs([folder], HERE.parents[2])
    folder.mkdir()
    for parent in (Path("/sys/fs/cgroup"), Path("/sys/fs/cgroup/system.slice")):
        if not parent.is_dir():
            raise ValueError("unified system slice missing")
        for key in ("memory.max", "memory.high", "memory.swap.max", "cpu.max"):
            path = parent / key
            if path.exists():
                value = path.read_text().strip()
                print(path, value, flush=True)
                if key in ("memory.max", "memory.high") and value != "max" and int(value) < BUDGET:
                    raise ValueError("ancestor memory limit below trial budget")
    if trial(folder, 0) != trial(folder, 7):
        raise ValueError("inconsistent worker limits, kernel or CPU affinity")
    print("Qualified two fresh services. No Telegram build or speed estimate.")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())

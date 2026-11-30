from __future__ import annotations

import argparse
import json
import signal
import subprocess
import time
from pathlib import Path
from typing import Any, Optional

DESCRIPTION = """\
Sample every container of a compose project on the target host at a fixed interval.

One JSONL row per sample: per container its start time, restart count, OOM flag,
cgroup v2 CPU usage and throttling counters (cpu.stat), memory current and peak and
oom_kill events (memory.events); the host load average and MemAvailable; and, with
--caddy-container, Caddy's per-upstream in-flight request and failure counts from its
admin API. Differences between two rows give cores used, the throttled share of CFS
periods and memory growth over any window. Runs on the target as root, standard
library only.
"""


def run(*args: str) -> str:
    return subprocess.run(args, capture_output=True, text=True, timeout=20, check=False).stdout


def cgroup_dir(container_id: str) -> Optional[Path]:
    for candidate in (
        Path(f"/sys/fs/cgroup/system.slice/docker-{container_id}.scope"),
        Path(f"/sys/fs/cgroup/docker/{container_id}"),
    ):
        if (candidate / "cpu.stat").exists():
            return candidate
    return None


def key_values(path: Path) -> dict[str, int]:
    values: dict[str, int] = {}
    try:
        for line in path.read_text().splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                values[parts[0].rstrip(":")] = int(parts[1])
    except OSError:
        pass
    return values


def first_int(path: Path) -> int:
    try:
        return int(path.read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return 0


def sample_containers(prefix: str) -> dict[str, Any]:
    names = [n for n in run("docker", "ps", "-a", "--format", "{{.Names}}").split() if n.startswith(prefix)]
    if not names:
        return {}
    fmt = "{{.Name}} {{.Id}} {{.State.StartedAt}} {{.RestartCount}} {{.State.OOMKilled}} {{.State.Status}}"
    containers: dict[str, Any] = {}
    for line in run("docker", "inspect", "-f", fmt, *names).splitlines():
        parts = line.split()
        if len(parts) != 6:
            continue
        name, container_id, started, restarts, oom, status = parts
        cgroup = cgroup_dir(container_id)
        cpu = key_values(cgroup / "cpu.stat") if cgroup else {}
        events = key_values(cgroup / "memory.events") if cgroup else {}
        containers[name.lstrip("/")] = {
            "cgroup": cgroup is not None,
            "started": started,
            "restarts": int(restarts),
            "oom_killed": oom == "true",
            "status": status,
            "usage_usec": cpu.get("usage_usec", 0),
            "nr_periods": cpu.get("nr_periods", 0),
            "nr_throttled": cpu.get("nr_throttled", 0),
            "throttled_usec": cpu.get("throttled_usec", 0),
            "mem": first_int(cgroup / "memory.current") if cgroup else 0,
            "mem_peak": first_int(cgroup / "memory.peak") if cgroup else 0,
            "oom_kill_events": events.get("oom_kill", 0),
        }
    return containers


def sample_caddy(container: str, admin_url: str) -> dict[str, Any]:
    try:
        upstreams = json.loads(run("docker", "exec", container, "wget", "-qO-", admin_url))
    except ValueError as exc:
        return {"caddy_err": type(exc).__name__}
    return {"caddy": {u["address"]: [u.get("num_requests", 0), u.get("fails", 0)] for u in upstreams}}


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", required=True, help="JSONL output, appended")
    parser.add_argument("--container-prefix", required=True, help="e.g. the compose project name and a dash")
    parser.add_argument("--interval", type=float, default=10.0, help="seconds between samples")
    parser.add_argument("--caddy-container", default=None, help="Caddy container name; omit to skip upstreams")
    parser.add_argument("--caddy-admin-url", default="http://127.0.0.1:2019/reverse_proxy/upstreams")
    parser.add_argument("--duration", type=float, default=0.0, help="seconds; 0 samples until SIGTERM")
    args = parser.parse_args(argv)
    if args.interval <= 0:
        parser.error("--interval must be greater than 0")

    stopping = False

    def stop(_signum: int, _frame: object) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    deadline = time.time() + args.duration if args.duration else None
    with open(args.out, "a", buffering=1) as out:
        while not stopping and (deadline is None or time.time() < deadline):
            started = time.time()
            record: dict[str, Any] = {"t": started, "c": sample_containers(args.container_prefix)}
            if args.caddy_container:
                record.update(sample_caddy(args.caddy_container, args.caddy_admin_url))
            try:
                record["host_load"] = Path("/proc/loadavg").read_text().split()[:3]
                record["host_mem_avail_kb"] = key_values(Path("/proc/meminfo")).get("MemAvailable", 0)
            except OSError:
                pass
            out.write(json.dumps(record) + "\n")
            remaining = args.interval - (time.time() - started)
            while remaining > 0 and not stopping:
                time.sleep(min(remaining, 1.0))
                remaining -= 1.0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

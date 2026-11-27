from __future__ import annotations

import argparse
import csv
import json
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable, Optional

DESCRIPTION = """\
Summarise one campaign run directory written by campaign/run.sh as one JSON object.

Load minutes are the whole minutes after the warm-up. With a restart they split
into the 10 minutes before the restart minute and every minute from it; without
one into the first and last 15 load minutes, so a latency that grows with time
shows. Per window:

ledger_*      the target's own outcome ledger (otlp_outcome_minutes): requests,
              refused (busy, db_unavailable, inbox_full, too_large, undecodable,
              failed, client_gone_lost), worst minute, max slot wait
gen_*         otlp_ingest.py windows: achieved rate, latency p50/p95/p99 minute
              medians and maxima, status counts, lost batches
heavy_*       concurrent_load.py heavy-queries minutes: rate, latency, statuses
mcp           streams opened and errors during load
caddy         Caddy non-2xx answers per status (caddy_log.py --summary): a 503
              Caddy writes itself never reaches the ledger
containers    per container cores, throttled share of CFS periods, memory max,
              OOM kills and restarts over the load window (container_sampler.py)
drain         telemetry health polls: drain lag, sessions behind, failed jobs
restart       admin restart acknowledgements and per-replica restart log lines,
              and the replica share of ledger requests per minute after it
"""

REFUSED = {"busy", "db_unavailable", "inbox_full", "too_large", "undecodable", "failed", "client_gone_lost"}
PROCESSING = {"processed", "processing_undecodable", "processing_failed"}


def parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def floor_minute(value: datetime) -> datetime:
    return value.replace(second=0, microsecond=0)


def median(values: Iterable[Optional[float]], digits: int = 1) -> Optional[float]:
    present = [v for v in values if v is not None]
    return round(statistics.median(present), digits) if present else None


def jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text().splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


class Run:
    def __init__(self, directory: Path) -> None:
        self.dir = directory
        lines = (directory / "timeline.txt").read_text().splitlines()
        header = lines[0].split()
        self.meta = dict(kv.split("=", 1) for kv in header[2:] if "=" in kv)
        self.t0 = next(parse_ts(line.split("T0=")[1].split()[0]) for line in lines if "T0=" in line)
        duration = int(next(line.split("duration=")[1].split()[0] for line in lines if "duration=" in line))
        warm = duration - int(self.meta["load"])
        self.load_start = floor_minute(self.t0 + timedelta(seconds=warm)) + timedelta(minutes=1)
        self.load_end = floor_minute(self.t0 + timedelta(seconds=duration))
        self.restart = next((parse_ts(line.split()[0]) for line in lines if line.split()[1:2] == ["restart"]), None)
        self.minutes = []
        minute = self.load_start
        while minute < self.load_end:
            self.minutes.append(minute)
            minute += timedelta(minutes=1)
        if self.restart:
            restart_minute = floor_minute(self.restart)
            self.before = [m for m in self.minutes if m < restart_minute][-10:]
            self.after = [m for m in self.minutes if m >= restart_minute]
        else:
            self.before, self.after = self.minutes[:15], self.minutes[-15:]


def ledger(run: Run) -> dict[str, Any]:
    path = run.dir / "ledger.csv"
    if not path.exists():
        return {}
    per_minute: dict[datetime, Counter[str]] = defaultdict(Counter)
    per_replica: dict[datetime, Counter[str]] = defaultdict(Counter)
    wait_max: Counter[datetime] = Counter()
    with path.open() as handle:
        for row in csv.DictReader(handle):
            if row["outcome"] in PROCESSING:
                continue
            minute = parse_ts(row["minute"] + ":00Z")
            count = int(row["requests"])
            per_minute[minute][row["outcome"]] += count
            per_replica[minute][row["replica"].split(":")[0]] += count
            wait_max[minute] = max(wait_max[minute], int(row["wait_ms_max"] or 0))

    def refused(minute: datetime) -> int:
        return sum(per_minute[minute][o] for o in REFUSED)

    def window(minutes: list[datetime]) -> dict[str, Any]:
        total = sum(sum(per_minute[m].values()) for m in minutes)
        worst = max(minutes, key=lambda m: refused(m) / max(1, sum(per_minute[m].values())), default=None)
        outcomes: Counter[str] = Counter()
        for m in minutes:
            outcomes.update(per_minute[m])
        return {
            "requests": total,
            "refused": sum(refused(m) for m in minutes),
            "busy": outcomes["busy"],
            "refused_pct": round(100.0 * sum(refused(m) for m in minutes) / max(1, total), 4),
            "worst_minute": worst.strftime("%H:%M") if worst else None,
            "worst_minute_pct": round(100.0 * refused(worst) / max(1, sum(per_minute[worst].values())), 3)
            if worst
            else None,
            "outcomes": dict(outcomes),
            "wait_ms_max": max((wait_max[m] for m in minutes), default=0),
        }

    result: dict[str, Any] = {
        "ledger_all": window(run.minutes),
        "ledger_before": window(run.before),
        "ledger_after": window(run.after),
    }
    if run.restart:
        hostmap = replica_hosts(run.dir / "replicas.txt")
        shares = []
        for m in run.after:
            total = max(1, sum(per_replica[m].values()))
            shares.append({name: round(100.0 * per_replica[m][host] / total, 1) for name, host in hostmap.items()})
        result["replica_share_after_pct"] = shares
    return result


def replica_hosts(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    pairs = (line.split() for line in path.read_text().splitlines())
    return {p[0]: p[1] for p in pairs if len(p) == 2}


def generator(run: Run) -> dict[str, Any]:
    windows = [w for w in jsonl(run.dir / "otlp.jsonl") if w.get("type") == "window" and w.get("phase") == "load"]

    def window(minutes: list[datetime]) -> dict[str, Any]:
        wanted = set(minutes)
        chosen = [w for w in windows if floor_minute(run.t0 + timedelta(seconds=w["window_start_s"])) in wanted]
        statuses: Counter[str] = Counter()
        for w in chosen:
            statuses.update(w["statuses"])
        latency = [w["latency_ms"] for w in chosen]
        return {
            "windows": len(chosen),
            "achieved_rpm_med": median(w["achieved_rpm"] for w in chosen),
            "p50_med": median(lat["p50"] for lat in latency),
            "p95_med": median(lat["p95"] for lat in latency),
            "p95_max": max((lat["p95"] or 0 for lat in latency), default=None),
            "p99_med": median(lat["p99"] for lat in latency),
            "p99_max": max((lat["p99"] or 0 for lat in latency), default=None),
            "statuses": dict(statuses),
            "lost_batches": sum(w["batches"]["lost"] for w in chosen),
            "timeout_share_max": max((w.get("timeout_share") or 0 for w in chosen), default=0),
        }

    if not windows:
        return {}
    result = {"gen_all": window(run.minutes), "gen_before": window(run.before), "gen_after": window(run.after)}
    summaries = [r for r in jsonl(run.dir / "otlp.jsonl") if r.get("type") == "step_summary"]
    if summaries:
        last = summaries[-1]
        result["gen_step_summary"] = {
            k: last.get(k) for k in ("achieved_rpm", "statuses", "refusal_reasons", "batches", "latency_ms")
        }
    return result


def heavy(run: Run) -> dict[str, Any]:
    rows = jsonl(run.dir / "heavy.jsonl")
    if not rows:
        return {}

    def window(minutes: list[datetime]) -> dict[str, Any]:
        wanted = {m.timestamp() for m in minutes}
        chosen = [r for r in rows if r["minute"] in wanted]
        statuses: Counter[str] = Counter()
        for r in chosen:
            statuses.update(r["statuses"])
        return {
            "minutes": len(chosen),
            "rate_med": median(sum(r["statuses"].values()) for r in chosen),
            "p50_med_s": median((r["p50"] for r in chosen), 2),
            "p95_med_s": median((r["p95"] for r in chosen), 2),
            "p95_max_s": round(max((r["p95"] or 0 for r in chosen), default=0), 2),
            "statuses": dict(statuses),
        }

    return {"heavy_all": window(run.minutes), "heavy_before": window(run.before), "heavy_after": window(run.after)}


def mcp(run: Run) -> dict[str, Any]:
    rows = jsonl(run.dir / "mcp.jsonl")
    if not rows:
        return {}
    low, high = run.load_start.timestamp(), run.load_end.timestamp()
    errors = [r for r in rows if r.get("ev") == "error"]
    return {
        "mcp": {
            "opened": sum(1 for r in rows if r.get("ev") == "open"),
            "errors_in_load": sum(1 for r in errors if low <= r.get("t", 0) <= high),
            "error_kinds": sorted({f"{r.get('status')}/{r.get('err')}" for r in errors}),
            "non_200_opens": sum(1 for r in rows if r.get("ev") == "open" and r.get("status") != 200),
        }
    }


def caddy(run: Run) -> dict[str, Any]:
    path = run.dir / "caddy-summary.txt"
    if not path.exists():
        return {}
    by_status: Counter[str] = Counter()
    by_minute: Counter[str] = Counter()
    for line in path.read_text().splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        minute, status, count = parts
        by_status[status] += int(count)
        if status in ("502", "503", "504"):
            by_minute[minute] += int(count)
    return {
        "caddy": {"non_2xx_by_status": dict(by_status), "gateway_errors_by_minute": dict(sorted(by_minute.items()))}
    }


def containers(run: Run) -> dict[str, Any]:
    low, high = run.load_start.timestamp(), run.load_end.timestamp()
    rows = [r for r in jsonl(run.dir / "sampler.jsonl") if low <= r["t"] <= high]
    if len(rows) < 3:
        return {}
    first, last = rows[0], rows[-1]
    seconds = max(1.0, last["t"] - first["t"])
    result: dict[str, Any] = {}
    for name, end in last["c"].items():
        start = first["c"].get(name)
        if not start:
            continue
        periods = end["nr_periods"] - start["nr_periods"]
        used = end["usage_usec"] - start["usage_usec"]
        memory = [r["c"][name]["mem"] for r in rows if name in r["c"]]
        result[name] = {
            "cores": round(used / 1e6 / seconds, 2) if used >= 0 else None,
            "throttled_share": round((end["nr_throttled"] - start["nr_throttled"]) / periods, 3)
            if periods > 0
            else None,
            "mem_gib_max": round(max(memory) / 2**30, 2),
            "mem_gib_end": round(memory[-1] / 2**30, 2),
            "oom_kill_events": end["oom_kill_events"] - start["oom_kill_events"],
            "restarts": end["restarts"] - start["restarts"],
        }
    loads = [float(r["host_load"][0]) for r in rows if "host_load" in r]
    available = [r["host_mem_avail_kb"] for r in rows if r.get("host_mem_avail_kb")]
    return {
        "containers": result,
        "host_load_max": max(loads, default=None),
        "host_mem_avail_gib_min": round(min(available) / 2**20, 1) if available else None,
    }


def drain(run: Run) -> dict[str, Any]:
    end = run.load_end + timedelta(minutes=3)
    polls = [
        r for r in jsonl(run.dir / "health.jsonl") if "freshness" in r and run.load_start <= parse_ts(r["t"]) <= end
    ]
    if not polls:
        return {}
    fresh = [p["freshness"] for p in polls]
    return {
        "drain": {
            "polls": len(polls),
            "lag_s_max": max((f.get("lag_seconds") or 0 for f in fresh), default=None),
            "sessions_behind_max": max((f.get("sessions_behind") or 0 for f in fresh), default=None),
            "queued_jobs_max": max((f.get("queued_jobs") or 0 for f in fresh), default=None),
            "failed_jobs_max": max((f.get("failed_jobs_in_period") or 0 for f in fresh), default=None),
            "behind_any": any(f.get("behind") for f in fresh),
        }
    }


def restart(run: Run) -> dict[str, Any]:
    result: dict[str, Any] = {}
    requests_path = run.dir / "restarts.json"
    if requests_path.exists() and requests_path.stat().st_size:
        try:
            listing = json.loads(requests_path.read_text())
        except ValueError:
            listing = {}
        requests = listing.get("requests") or []
        if requests:
            acks = requests[0].get("acks") or []
            result["restart_acks"] = [(a.get("acknowledged_at"), a.get("process_id"), a.get("outcome")) for a in acks]
    log_path = run.dir / "restart-log.txt"
    if log_path.exists():
        lines = []
        for line in log_path.read_text().splitlines():
            container, _, rest = line.partition(" ")
            try:
                record = json.loads(rest)
            except ValueError:
                continue
            lines.append((str(record.get("time", "")), container, str(record.get("message", ""))[:120]))
        result["restart_log"] = sorted(lines)
    return result


def analyze(directory: Path) -> dict[str, Any]:
    run = Run(directory)
    out: dict[str, Any] = {
        "run": directory.name,
        "meta": run.meta,
        "load_start": run.load_start.isoformat(),
        "load_end": run.load_end.isoformat(),
        "load_minutes": len(run.minutes),
        "restart": run.restart.isoformat() if run.restart else None,
    }
    for section in (ledger, generator, heavy, mcp, caddy, containers, drain, restart):
        out.update(section(run))
    return out


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run_dirs", nargs="+", type=Path, help="one or more run directories")
    args = parser.parse_args(argv)
    for directory in args.run_dirs:
        print(json.dumps(analyze(directory), default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

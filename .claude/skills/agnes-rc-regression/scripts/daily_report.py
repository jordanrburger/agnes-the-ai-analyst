import argparse
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path

STATUSES = [
    ("deferred:cap", r"deferred:\s*cap"),
    ("deferred:time", r"deferred:\s*time"),
    ("pass", r"pass"),
    ("fail", r"fail"),
    ("blocked", r"blocked(:.*)?"),
]
CLOSED_STATUSES = ("resolved", "not-a-bug", "duplicate")
FINDING_FIELDS = ("id", "severity", "class", "pr", "repro_count", "title", "changed_in_diff", "evidence")


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []


def pr_ref(value: object) -> str | None:
    if value in (None, ""):
        return None
    digits = re.sub(r"\D", "", str(value))
    return f"#{digits}" if digits else str(value)


def finding_view(finding: dict, source: str, overrides: dict[str, dict]) -> dict:
    merged = {**finding, **{k: v for k, v in overrides.get(finding.get("id") or "", {}).items() if k != "id"}}
    view = {k: merged.get(k) for k in FINDING_FIELDS}
    view["pr"] = pr_ref(view["pr"])
    view["source"] = source
    for extra in ("status", "lead_note", "domain"):
        if merged.get(extra):
            view[extra] = merged[extra]
    return view


def instant(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def minutes(start: str, end: str) -> float:
    return round((instant(end) - instant(start)).total_seconds() / 60, 1)


def steps(run: Path) -> dict[str, list[dict]]:
    path = run / "runs.jsonl"
    events = [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []
    found: dict[str, list[dict]] = {}
    opened: dict[str, str] = {}
    for e in events:
        if "start" in e and "end" in e:
            found.setdefault(e["step"], []).append(
                {"start": e["start"], "end": e["end"], "minutes": minutes(e["start"], e["end"])}
            )
        elif e.get("event") in ("point", "start") and e["step"] in ("timed_window", "verdict"):
            found.setdefault(e["step"], []).append({"at": e["t"]})
        elif e.get("event") == "start":
            opened[e["step"]] = e["t"]
        elif e.get("event") == "end" and e["step"] in opened:
            found.setdefault(e["step"], []).append(
                {"start": opened[e["step"]], "end": e["t"], "minutes": minutes(opened[e["step"]], e["t"])}
            )
    return found


def charter(run: Path, cid: str, overrides: dict[str, dict]) -> dict:
    must = run / "scope" / f"must_check_{cid}.md"
    assigned = (
        [
            m.group(1)
            for line in must.read_text().splitlines()
            if (m := re.match(rf"^({cid}-\d+) ", line)) and "[DEFERRED: over cap]" not in line
        ]
        if must.exists()
        else []
    )
    over_cap = (
        sum(
            1
            for line in must.read_text().splitlines()
            if re.match(rf"^{cid}-\d+ ", line) and "[DEFERRED: over cap]" in line
        )
        if must.exists()
        else 0
    )
    checklist = run / cid / "checklist.md"
    lines = checklist.read_text().splitlines() if checklist.exists() else []
    rows: dict[str, str] = {}
    on_parts: Counter[str] = Counter()
    blocked: Counter[str] = Counter()
    for line in lines:
        match = re.match(rf"^\s*\|?\s*({cid}-\d+)(-[A-Za-z][\w-]*)?(?:\s+#?\w+)?\s*\|\s*([^|]*)", line)
        if not match:
            continue
        field = match.group(3).strip()
        status = next((name for name, rx in STATUSES if re.fullmatch(rx, field, re.I)), "unknown")
        if match.group(2):
            if match.group(2) == "-on":
                on_parts[status] += 1
            continue
        if match.group(1) in rows:
            continue
        rows[match.group(1)] = status
        if status == "blocked":
            reason = re.match(r"blocked:\s*([a-z-]+)", field, re.I)
            blocked[reason.group(1) if reason else "unspecified"] += 1
    counts = Counter(rows.values())
    unfinished = [rid for rid in assigned if rid not in rows]
    timing_path = run / cid / "timing.json"
    timing = json.loads(timing_path.read_text()) if timing_path.exists() else {}
    findings = load_jsonl(run / cid / "findings.jsonl")
    return {
        "rows_assigned": len(assigned),
        "rows_over_cap": over_cap,
        "status": dict(counts),
        "unfinished": unfinished,
        "blocked_by_reason": dict(blocked),
        "switched_on_parts": dict(on_parts),
        "agent_minutes": minutes(timing["start"], timing["end"]) if timing.get("start") and timing.get("end") else None,
        "findings": [finding_view(f, cid, overrides) for f in findings],
    }


def failure_reasons(check: dict) -> list[str]:
    stated = check.get("reasons") or ([check["reason"]] if check.get("reason") else [])
    if stated:
        return stated
    found = []
    for field, label in (("page_errors", "page error"), ("http_5xx", "HTTP 5xx"), ("console_errors", "console error")):
        items = check.get(field) or []
        if items:
            found.append(f"{len(items)} {label}(s), first: {items[0]}")
    return found or ["failed without a recorded reason"]


def health(run: Path, slow: float) -> dict:
    path = run / "lead" / "health.log"
    samples = [line.split() for line in path.read_text().splitlines() if line.strip()] if path.exists() else []
    times = sorted(float(s[2]) for s in samples if len(s) >= 3)
    return {
        "samples": len(samples),
        "non_200": sum(1 for s in samples if len(s) >= 2 and s[1] != "200"),
        "over_slow": sum(1 for t in times if t > slow),
        "max_s": times[-1] if times else None,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Count the daily run's coverage and timing for its report.")
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("daily_config.json"))
    args = parser.parse_args()
    run = args.run_dir
    config = json.loads(args.config.read_text())
    scope = json.loads((run / "scope" / "summary.json").read_text())
    overrides = {r["id"]: r for r in load_jsonl(run / "triage" / "lead.jsonl") if r.get("id")}
    charters = {
        c["id"]: charter(run, c["id"], overrides)
        for c in config["charters"]
        if (run / "scope" / f"must_check_{c['id']}.md").exists()
    }
    total: Counter[str] = Counter()
    blocked: Counter[str] = Counter()
    for c in charters.values():
        total.update(c["status"])
        blocked.update(c["blocked_by_reason"])
    unfinished = sum(len(c["unfinished"]) for c in charters.values())
    switched_on: Counter[str] = Counter()
    for c in charters.values():
        switched_on.update(c["switched_on_parts"])
    lead_findings = [finding_view(f, "lead", overrides) for f in load_jsonl(run / "lead" / "findings.jsonl")]
    findings = [f for c in charters.values() for f in c["findings"]] + lead_findings
    known = {f["id"] for f in findings}
    unknown_overrides = sorted(fid for fid in overrides if fid not in known)
    closed = [f for f in findings if f.get("status") in CLOSED_STATUSES]
    live = [f for f in findings if f.get("status") not in CLOSED_STATUSES]
    rank = {"blocker": 0, "major": 1, "minor": 2, "trivial": 3}
    confirmed = sorted(
        (f for f in live if (f.get("repro_count") or 0) >= 2),
        key=lambda f: (f.get("class") != "regression", rank.get(f.get("severity") or "", 4)),
    )
    timeline = steps(run)
    window = timeline.get("timed_window", [{}])[0]
    verdict = timeline.get("verdict", [{}])[0]
    start = window.get("start") or window.get("at")
    verdict_at = verdict.get("at") or verdict.get("end")
    checks_path = run / "checks" / "results.json"
    checks = json.loads(checks_path.read_text()) if checks_path.exists() else []
    summary = {
        "window_start": start,
        "verdict_at": verdict_at,
        "minutes_to_verdict": minutes(start, verdict_at) if start and verdict_at else None,
        "window_minutes": config["window_minutes"],
        "prs": {
            "total": scope["prs_total"],
            "no_testable_surface": scope["no_web_surface"],
            "without_charter": scope["without_charter"],
        },
        "rows": {
            "in_scope": scope["rows_in_scope"],
            "over_cap": sum(c["rows_over_cap"] for c in charters.values()),
            "with_verdict": total["pass"] + total["fail"],
            "pass": total["pass"],
            "fail": total["fail"],
            "blocked": total["blocked"],
            "deferred_time": total["deferred:time"],
            "unfinished": unfinished,
            "unknown": total["unknown"],
        },
        "blocked_by_reason": dict(blocked),
        "switched_on_parts": dict(switched_on),
        "findings_confirmed": confirmed,
        "findings_unconfirmed": [f for f in live if (f.get("repro_count") or 0) < 2],
        "findings_closed": closed,
        "findings_lead": lead_findings,
        "agent_minutes": round(sum(c["agent_minutes"] or 0 for c in charters.values()), 1),
        "scripted_checks": dict(Counter(r["result"] for r in checks)),
        "scripted_check_failures": [
            {
                "check": r["check"],
                "where": " ".join(str(r[k]) for k in ("persona", "path") if r.get(k)),
                "reasons": failure_reasons(r),
            }
            for r in checks
            if r.get("result") == "fail"
        ],
        "health": health(run, config["health_slow_seconds"]),
        "steps": timeline,
        "charters": charters,
    }
    (run / "triage").mkdir(exist_ok=True)
    (run / "triage" / "summary.json").write_text(json.dumps(summary, indent=1))
    r = summary["rows"]
    late = summary["minutes_to_verdict"] is not None and summary["minutes_to_verdict"] > config["window_minutes"]
    if summary["minutes_to_verdict"] is None:
        print(
            "minutes to verdict: not measured yet (log the timed_window start and the verdict point, then run this again)"
        )
    else:
        print(
            f"minutes to verdict: {summary['minutes_to_verdict']} of {config['window_minutes']}"
            + (" (LATE: give the reason in the report)" if late else "")
        )
    print(
        f"rows: {r['in_scope']} in scope, {r['with_verdict']} with a verdict ({r['pass']} pass, {r['fail']} fail), "
        f"{r['blocked']} blocked, {r['over_cap']} over cap, {r['deferred_time']} deferred for time, {r['unfinished']} unfinished, {r['unknown']} unreadable"
    )
    print("blocked by reason:", json.dumps(summary["blocked_by_reason"]))
    print("switched-on parts behind an off switch:", json.dumps(summary["switched_on_parts"]))
    for f in confirmed:
        print("confirmed:", f.get("id"), f.get("severity"), f.get("class"), f.get("pr") or "-", "-", f.get("title"))
    print(
        "unconfirmed findings:",
        " ".join([str(len(summary["findings_unconfirmed"]))] + [f["id"] for f in summary["findings_unconfirmed"]]),
    )
    if closed:
        print("closed by the lead:", " ".join(f"{f['id']} ({f['status']})" for f in closed))
    for fid in unknown_overrides:
        print(f"warning: triage/lead.jsonl overrides {fid}, which no findings.jsonl has")
    for r in summary["scripted_check_failures"]:
        print(
            "scripted check failed:", " ".join(x for x in (r["check"], r["where"]) if x), "-", "; ".join(r["reasons"])
        )
    print(
        "agent-minutes:",
        summary["agent_minutes"],
        "| scripted checks:",
        json.dumps(summary["scripted_checks"]),
        "| health:",
        json.dumps(summary["health"]),
    )


main()

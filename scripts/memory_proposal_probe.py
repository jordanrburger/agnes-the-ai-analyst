"""Read-only probe of an instance's corporate-memory proposals and their checks.

Prints, for every memory proposal: its status, action, the signal kinds and
audience hint behind it, the statement, the latest check evaluation and the
checks drafted for it; then the memory config keys, the serving process's
roles and lanes, the memory jobs with their result totals, and the model calls
their latest runs made, by purpose, model, status and error type. Every HTTP
call is a GET.

    agnes login                                   # once, against the instance
    python scripts/memory_proposal_probe.py --server https://<your-host> [--redact] [--json out.json]

The token is the agnes CLI's saved token for that server (pick the profile with
AGNES_PROFILE, as for any agnes command); it is never printed. With --dsn the
script also reads the improvement agent's decision reason from Postgres, in a
connection opened read-only (default_transaction_read_only as a startup option).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from typing import Any

import httpx

CONFIG_SECTIONS = ("corporate_memory_v2", "session_analysis", "ai", "chat")
CHECK_JOB_KIND = "corporate-memory-check"
IMPROVE_JOB_KIND = "corporate-memory-improve"
JOBS_READ = 200
JOBS_WITH_CALLS = 20
PAGE = 200
CHECK_STATUSES = ("active", "superseded", "retired")
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _server(raw: str) -> str:
    url = httpx.URL(raw)
    if url.scheme != "https" and url.host not in LOCAL_HOSTS:
        sys.exit("--server must be an https URL (plain http only for localhost)")
    return str(url).rstrip("/")


def _token(server: str) -> str:
    from cli.config import saved_token_for

    token = saved_token_for(server)
    if not token:
        sys.exit("no saved token for this server: run `agnes login` against it, or set AGNES_PROFILE to its profile")
    return token


class Probe:
    def __init__(self, server: str, token: str) -> None:
        self.client = httpx.Client(
            base_url=server.rstrip("/"), headers={"Authorization": f"Bearer {token}"}, timeout=60
        )
        self.errors: list[str] = []

    def get(self, path: str, **params: Any) -> Any:
        response = self.client.get(path, params={k: v for k, v in params.items() if v is not None})
        if response.status_code != 200:
            self.errors.append(f"GET {path} {params} -> {response.status_code} {response.text[:200]}")
            return None
        return response.json()


def _proposals(probe: Probe) -> tuple[list[dict], list[str]]:
    seen: dict[str, dict] = {}
    truncated: list[str] = []
    for status in ("drafted", "evaluating", "unverified", "verified", "applied", "rejected"):
        rows = (probe.get("/api/memory/proposals", status=status, limit=PAGE, target_kind="memory") or {}).get(
            "proposals"
        ) or []
        if len(rows) >= PAGE:
            truncated.append(status)
        for row in rows:
            seen[row["id"]] = row
    return sorted(seen.values(), key=lambda r: r.get("created_at") or ""), truncated


def _detail(probe: Probe, proposal_id: str) -> dict:
    detail = probe.get(f"/api/memory/proposals/{proposal_id}") or {}
    checks = [
        check
        for status in CHECK_STATUSES
        for check in (probe.get("/api/memory/checks", proposal_id=proposal_id, status=status, limit=50) or {}).get(
            "checks"
        )
        or []
    ]
    runs: list[dict] = []
    for check in checks:
        body = probe.get(f"/api/memory/checks/{check['id']}") or {}
        for run in body.get("runs") or []:
            runs.append(
                {
                    "check_id": check["id"],
                    **{k: run.get(k) for k in ("arm", "role", "verdict", "passes", "attempts", "detail", "created_at")},
                }
            )
    return {"detail": detail, "checks": checks, "runs": runs}


def _decision_reasons(dsn: str, ids: list[str]) -> dict[str, dict]:
    import sqlalchemy as sa

    engine = sa.create_engine(dsn, connect_args={"options": "-c default_transaction_read_only=on"})
    query = sa.text(
        "SELECT p.id, p.payload->>'reason' AS reason, p.payload->>'audience_hint' AS audience_hint, "
        "p.created_by, p.status, "
        "(SELECT e.reason FROM memory_check_evaluations e WHERE e.proposal_id = p.id "
        " ORDER BY e.started_at DESC LIMIT 1) AS evaluation_reason, "
        "(SELECT count(*) FROM memory_check_evaluations e WHERE e.proposal_id = p.id) AS evaluations "
        "FROM improvement_proposals p WHERE p.id = ANY(:ids)"
    )
    with engine.connect() as conn:
        return {row.id: dict(row._mapping) for row in conn.execute(query, {"ids": ids})}


def _redacted(text: Any, redact: bool) -> Any:
    if not redact or not isinstance(text, str):
        return text
    return f"<{len(text)} chars>"


def _run_detail(detail: Any, redact: bool) -> Any:
    if not redact or not isinstance(detail, dict):
        return detail
    return {key: len(value) if isinstance(value, list) else value for key, value in detail.items()}


def _summarise(row: dict, extra: dict, reasons: dict, redact: bool) -> dict:
    detail = extra["detail"]
    evidence = detail.get("evidence") or []
    evaluation = row.get("evaluation") or {}
    return {
        "id": row["id"],
        "created_at": row.get("created_at"),
        "status": row.get("status"),
        "action": row.get("action"),
        "title": _redacted(row.get("title"), redact),
        "statement": _redacted(row.get("statement"), redact),
        "audience": row.get("audience"),
        "audience_hint": row.get("audience_hint"),
        "domain_ids": row.get("domain_ids"),
        "signal_kinds": sorted({e.get("signal_kind") or e.get("evidence_kind") for e in evidence}),
        "sources": sorted({e.get("source") or "" for e in evidence}),
        "signal_statements": [_redacted(e.get("statement"), redact) for e in evidence],
        "decision_reason": _redacted((reasons.get(row["id"]) or {}).get("reason"), redact),
        "directive_findings": len(row.get("directive_findings") or []),
        "evaluation_status": evaluation.get("status"),
        "evaluation_reason": evaluation.get("reason"),
        "evaluation_finished_at": evaluation.get("finished_at"),
        "verification": detail.get("verification"),
        "checks_drafted": len(extra["checks"]),
        "check_questions": [_redacted(c.get("question"), redact) for c in extra["checks"]],
        "runs": [{**run, "detail": _run_detail(run.get("detail"), redact)} for run in extra["runs"]],
    }


def _config(probe: Probe) -> dict:
    sections = (probe.get("/api/admin/server-config") or {}).get("sections") or {}
    return {section: sections.get(section) for section in CONFIG_SECTIONS}


def _jobs(probe: Probe, kind: str) -> list[dict]:
    rows = (probe.get("/api/jobs", kind=kind, limit=JOBS_READ) or {}).get("jobs") or []
    keep = ("id", "status", "attempts", "created_at", "started_at", "finished_at", "error")
    return [{**{k: r.get(k) for k in keep}, "result": (r.get("payload") or {}).get("result")} for r in rows]


def _job_totals(jobs: list[dict]) -> dict:
    totals: Counter = Counter()
    for job in jobs:
        for key, value in (job.get("result") or {}).items():
            if isinstance(value, int) and not isinstance(value, bool):
                totals[key] += value
    return dict(totals)


def _did_work(job: dict) -> bool:
    if job.get("status") == "failed" or job.get("error"):
        return True
    return any(isinstance(v, int) and not isinstance(v, bool) and v > 0 for v in (job.get("result") or {}).values())


def _model_calls(probe: Probe, jobs: list[dict]) -> dict:
    calls: Counter = Counter()
    for job in [j for j in jobs if _did_work(j)][:JOBS_WITH_CALLS]:
        cursor: dict = {}
        while True:
            body = probe.get("/api/admin/telemetry/llm-calls", job_id=job["id"], limit=PAGE, **cursor) or {}
            rows = body.get("rows") or []
            for row in rows:
                calls[" ".join(str(row.get(k)) for k in ("purpose", "model_requested", "status", "error_type"))] += 1
            if len(rows) < PAGE or not body.get("next_before"):
                break
            cursor = {"before": body["next_before"], "before_id": body.get("next_before_id")}
    return dict(calls)


def _print(report: dict) -> None:
    proposals = report["proposals"]
    print(f"memory proposals: {len(proposals)}")
    if report["truncated_statuses"]:
        print(f"  TRUNCATED: only the newest {PAGE} were read for {', '.join(report['truncated_statuses'])}")
    print("  by status:", dict(Counter(p["status"] for p in proposals)))
    print("  by signal kind:", dict(Counter(",".join(p["signal_kinds"]) for p in proposals)))
    print("  by evaluation:", dict(Counter(f"{p['evaluation_status']}/{p['evaluation_reason']}" for p in proposals)))
    for p in proposals:
        print()
        print(f"- {p['id']}  {p['created_at']}  {p['status']}  {p['action']}  {p['title']}")
        print(
            f"  signal: {p['signal_kinds']} from {p['sources']}  audience_hint={p['audience_hint']}  audience={p['audience']}"
        )
        for statement in p["signal_statements"]:
            print(f"  signal statement: {statement}")
        print(f"  proposal statement: {p['statement']}")
        print(f"  decision reason: {p['decision_reason']}")
        print(
            f"  check: {p['evaluation_status']} / {p['evaluation_reason']} at {p['evaluation_finished_at']}; "
            f"{p['checks_drafted']} checks drafted, {len(p['runs'])} runs"
        )
        for question in p["check_questions"]:
            print(f"    check question: {question}")
        for run in p["runs"]:
            print(
                f"    run {run['check_id']} {run['role']}/{run['arm']}: {run['verdict']} {run['passes']}/{run['attempts']} {run['detail']}"
            )
    print()
    print("config:")
    print(json.dumps(report["config"], indent=2, default=str))
    print("this process:", json.dumps(report["process"], default=str))
    for kind, jobs in report["jobs"].items():
        print(f"jobs {kind}: {len(jobs)} (latest first)")
        print("  by status:", dict(Counter(j.get("status") for j in jobs)))
        print("  result totals:", report["job_totals"][kind])
        print(f"  model calls of the latest {JOBS_WITH_CALLS} jobs that did work (purpose model status error):")
        for line, count in sorted(report["model_calls"][kind].items(), key=lambda item: -item[1]):
            print(f"    {count:4d}  {line}")
    if report["errors"]:
        print()
        print("calls that failed:")
        for error in report["errors"]:
            print("  ", error)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--server", required=True)
    parser.add_argument("--dsn", help="Postgres DSN, opened read-only, for the improvement agent's decision reason")
    parser.add_argument(
        "--redact",
        action="store_true",
        help="replace statements, titles and questions by their length, and check-run phrases by their count",
    )
    parser.add_argument("--json", dest="json_path", help="also write the full report to this file")
    args = parser.parse_args()

    server = _server(args.server)
    probe = Probe(server, _token(server))
    rows, truncated = _proposals(probe)
    extras = {row["id"]: _detail(probe, row["id"]) for row in rows}
    reasons = _decision_reasons(args.dsn, [r["id"] for r in rows]) if args.dsn and rows else {}
    jobs = {kind: _jobs(probe, kind) for kind in (CHECK_JOB_KIND, IMPROVE_JOB_KIND)}
    report = {
        "proposals": [_summarise(row, extras[row["id"]], reasons, args.redact) for row in rows],
        "truncated_statuses": truncated,
        "config": _config(probe),
        "process": (probe.get("/api/admin/processes/restarts") or {}).get("this_process"),
        "jobs": jobs,
        "job_totals": {kind: _job_totals(rows) for kind, rows in jobs.items()},
        "model_calls": {kind: _model_calls(probe, rows) for kind, rows in jobs.items()},
        "errors": probe.errors,
    }
    _print(report)
    if args.json_path:
        with open(args.json_path, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2, default=str)
    if probe.errors:
        sys.exit(f"{len(probe.errors)} request(s) failed; the report above is incomplete")


if __name__ == "__main__":
    main()

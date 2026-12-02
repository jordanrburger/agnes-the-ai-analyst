import argparse
import csv
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

DEFERRED_STATUSES = ("deferred:time", "not-reached")
VERDICT_STATUSES = ("pass", "fail", "blocked")


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def append_jsonl(path: Path, rows: list[dict]) -> None:
    with path.open("a") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")


def published_runs(ledger_dir: Path) -> list[dict]:
    done = subprocess.run(
        ["git", "-C", str(ledger_dir), "show", "origin/qa-ledger:runs.jsonl"], capture_output=True, text=True
    )
    if done.returncode != 0:
        sys.exit(f"cannot read runs.jsonl at origin/qa-ledger in {ledger_dir}: fetch origin qa-ledger first")
    return [json.loads(line) for line in done.stdout.splitlines() if line.strip()]


def last_head(rows: list[dict]) -> str | None:
    for row in reversed(rows):
        if row.get("status") == "ok" and row.get("head"):
            return row["head"]
    return None


def charter_outcome(summary: dict) -> tuple[list[str], list[str]]:
    reached, deferred = [], []
    for cid, charter in sorted(summary.get("charters", {}).items()):
        status = charter.get("status", {})
        if any(status.get(s) for s in VERDICT_STATUSES):
            reached.append(cid)
        if charter.get("unfinished") or charter.get("rows_over_cap") or any(status.get(s) for s in DEFERRED_STATUSES):
            deferred.append(cid)
    return reached, deferred


def check_keys(run: Path) -> dict[str, str]:
    keys: dict[str, str] = {}
    for path in sorted((run / "scope").glob("must_check_*.md")):
        for line in path.read_text().splitlines():
            parts = line.split()
            if len(parts) > 1 and parts[1].startswith("#") and "-" in parts[0]:
                keys[parts[0]] = f"{parts[0].split('-')[0]}:{parts[1]}"
    return keys


def agents_end(run: Path, summary: dict) -> str | None:
    ends = []
    for cid in summary.get("charters", {}):
        path = run / cid / "timing.json"
        if path.exists():
            end = json.loads(path.read_text()).get("end")
            if end:
                ends.append(end)
    return max(ends, key=as_utc) if ends else None


def as_utc(stamp: str) -> datetime:
    moment = datetime.fromisoformat(stamp)
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def ledger_rows(run: Path, args: argparse.Namespace, date: str, issues: dict) -> list[dict]:
    path = run / "triage" / "coverage_final.csv"
    if not path.exists():
        if args.empty_scope:
            return []
        sys.exit(f"{path} is missing: run coverage_final.py --rows-file first, or pass --empty-scope for a day with no rows")
    keys = check_keys(run)
    with path.open() as handle:
        rows = list(csv.DictReader(handle))
    return [
        {
            "row_id": r["id"],
            "check_key": keys.get(r["id"], r["id"]),
            "charter": r.get("owner") or r.get("by") or "",
            "date": date,
            "instance": args.instance,
            "build": args.build_tag,
            "commit": args.head,
            "result": r["status"],
            "issue": issues.get(r["id"], ""),
            "evidence": "",
            "mode": args.mode,
            "run_id": args.run_id,
        }
        for r in rows
    ]


def git_head(ledger_dir: Path, ref: str) -> str:
    done = subprocess.run(["git", "-C", str(ledger_dir), "rev-parse", ref], capture_output=True, text=True)
    if done.returncode != 0:
        sys.exit(f"cannot resolve {ref} in {ledger_dir}: fetch origin qa-ledger first")
    return done.stdout.strip()


def cmd_base(args: argparse.Namespace) -> None:
    if git_head(args.ledger_dir, "HEAD") != git_head(args.ledger_dir, "origin/qa-ledger"):
        sys.exit("the ledger worktree is not at origin/qa-ledger: publish or discard its unpublished rows, then fast-forward")
    head = last_head(published_runs(args.ledger_dir))
    if head is None:
        sys.exit("runs.jsonl holds no finished run: take the last stable-* tag before the previous :daily promotion")
    print(head)


def cmd_append(args: argparse.Namespace) -> None:
    run = args.run_dir
    args.run_id = args.run_id or run.name
    issues = json.loads(args.issues_file.read_text()) if args.issues_file else {}
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    summary_path = run / "triage" / "summary.json"
    skipped = args.skipped is not None
    summary = json.loads(summary_path.read_text()) if summary_path.exists() and not skipped else {}
    reached, deferred = ([], []) if skipped else charter_outcome(summary)
    ended = summary.get("verdict_at") or now
    date = ended[:10]
    row = {
        "run_id": args.run_id,
        "mode": args.mode,
        "date": date,
        "instance": args.instance,
        "build_tag": args.build_tag,
        "status": "skipped" if skipped else "ok",
        "reason": args.skipped or "",
        "base": args.base,
        "head": args.head,
        "diff_class": args.diff_class,
        "charters_reached": reached,
        "charters_deferred": deferred,
        "started": summary.get("window_start"),
        "ended": ended,
        "duration_minutes": summary.get("minutes_to_verdict"),
        "lanes": {"agents": None if skipped else agents_end(run, summary)},
        "tokens": args.tokens,
    }
    if not skipped:
        append_jsonl(args.ledger_dir / "ledger.jsonl", ledger_rows(run, args, date, issues))
    append_jsonl(args.ledger_dir / "runs.jsonl", [row])
    print(json.dumps(row))


def main() -> None:
    parser = argparse.ArgumentParser(description="Read the QA ledger's diff base and append a run to it.")
    sub = parser.add_subparsers(dest="command", required=True)
    base = sub.add_parser("base", help="print the head of the last finished run in runs.jsonl")
    base.add_argument("--ledger-dir", type=Path, required=True)
    base.set_defaults(func=cmd_base)
    append = sub.add_parser("append", help="append one runs.jsonl row and the run's ledger.jsonl rows")
    append.add_argument("--ledger-dir", type=Path, required=True)
    append.add_argument("--run-dir", type=Path, required=True)
    append.add_argument("--run-id")
    append.add_argument("--mode", choices=("daily", "weekly"), default="daily")
    append.add_argument("--instance", required=True)
    append.add_argument("--build-tag", required=True)
    append.add_argument("--base", required=True)
    append.add_argument("--head", required=True)
    append.add_argument("--diff-class", choices=("empty", "docs-tests", "normal", "large"), required=True)
    append.add_argument("--tokens", type=int)
    append.add_argument("--issues-file", type=Path)
    append.add_argument(
        "--empty-scope",
        action="store_true",
        help="the scope had no rows, so no coverage_final.csv was written; without it a missing file stops the append",
    )
    append.add_argument(
        "--skipped",
        metavar="REASON",
        help="the day was skipped (readiness failed, no verdict): writes a row that does not move the diff base",
    )
    append.set_defaults(func=cmd_append)
    args = parser.parse_args()
    args.func(args)


main()

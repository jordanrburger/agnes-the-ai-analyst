from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.eval.client_set.grade import grade
from scripts.eval.client_set.judge import ClaudeCliJudge, SafeJudge
from scripts.eval.client_set.report import describe, grade_attempts, write_report
from scripts.eval.client_set.run import (
    AskPlan,
    RunConflict,
    ask_set,
    check_run_identity,
    default_surfaces,
    load_attempts,
)
from scripts.eval.client_set.spec import SetError, load_set
from scripts.eval.client_set.truth import resolve_all


_LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


def _insecure(base_url: str) -> bool:
    parts = urlsplit(base_url)
    return not (parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in _LOCAL_HOSTS))


def _token(args: argparse.Namespace) -> str | None:
    if _insecure(args.base_url):
        print(f"error: {args.base_url} is not https; the token would be sent in clear text", file=sys.stderr)
        return None
    token = os.environ.get(args.token_env)
    if not token:
        print(f"error: environment variable {args.token_env} is empty", file=sys.stderr)
    return token or None


def _judge(args: argparse.Namespace) -> SafeJudge | None:
    if args.judge == "none":
        return None
    config_dir = Path(args.judge_config_dir).expanduser() if args.judge_config_dir else None
    return SafeJudge(ClaudeCliJudge(args.judge_model, config_dir=config_dir))


def _judge_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--judge", choices=("none", "claude"), default="none")
    p.add_argument("--judge-model", default="claude-sonnet-5-5")
    p.add_argument("--judge-config-dir", default=None)


def _cmd_validate(args: argparse.Namespace) -> int:
    qs = load_set(Path(args.set))
    kinds: dict[str, int] = {}
    for c in qs.checks:
        kinds[c.kind] = kinds.get(c.kind, 0) + 1
    attempts = sum(c.repeats for c in qs.checks)
    print(f"{qs.title}: {len(qs.checks)} checks, {attempts} attempts per full run, sha256 {qs.sha256[:12]}")
    print("kinds: " + ", ".join(f"{k} {n}" for k, n in sorted(kinds.items())))
    critical = [c.id for c in qs.checks if c.severity == "critical"]
    volatile = [c.id for c in qs.checks if c.stability == "volatile"]
    print(f"critical: {', '.join(critical) or 'none'}; volatile: {', '.join(volatile) or 'none'}")
    return 0


def _finish(qs, out_dir: Path, args: argparse.Namespace) -> int:
    judge = _judge(args)
    graded = grade_attempts(qs, load_attempts(out_dir), judge)
    summary = write_report(out_dir, qs, graded, Path(args.compare) if args.compare else None)
    print((out_dir / "scorecard.md").read_text())
    if judge is not None:
        print(f"[client_set] judge calls {judge.inner.calls}, ${judge.inner.cost_usd:.3f}, errors {len(judge.errors)}")
    return 1 if summary["confident_wrong"] else 0


def _cmd_ask(args: argparse.Namespace) -> int:
    qs = load_set(Path(args.set))
    token = _token(args)
    if token is None:
        return 2
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_dir = Path(args.out) if args.out else Path(".client-set-runs") / qs.id / stamp
    plan = AskPlan(
        qs=qs,
        checks=qs.select(args.only),
        base_url=args.base_url,
        token=token,
        out_dir=out_dir,
        timeout_s=args.timeout,
        repeats=args.repeats,
        agent_override=args.agent,
        pause_s=args.pause,
        handoff_wait_s=args.handoff_wait,
    )
    try:
        check_run_identity(plan)
    except RunConflict as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if not args.no_truth:
        _print_truth(resolve_all(plan.checks, args.base_url, token, out_dir))
    ask_set(plan, default_surfaces(args.base_url, args.agent))
    print(f"[client_set] attempts in {out_dir}")
    return _finish(qs, out_dir, args)


def _print_truth(results: list[dict]) -> None:
    for r in results:
        if r["status"] == "error":
            print(f"[truth] {r['check_id']}: error: {r['detail']}")
            continue
        changed = [f"{n} {f['stored']} → {f['live']}" for n, f in (r.get("fields") or {}).items() if not f["same"]]
        print(f"[truth] {r['check_id']}: {r['status']}" + (f" ({', '.join(changed)})" if changed else ""))


def _cmd_truth(args: argparse.Namespace) -> int:
    qs = load_set(Path(args.set))
    token = _token(args)
    if token is None:
        return 2
    results = resolve_all(qs.select(args.only), args.base_url, token, Path(args.out))
    _print_truth(results)
    return 1 if any(r["status"] != "ok" for r in results) else 0


def _cmd_grade(args: argparse.Namespace) -> int:
    qs = load_set(Path(args.set))
    return _finish(qs, Path(args.run), args)


def _cmd_try(args: argparse.Namespace) -> int:
    qs = load_set(Path(args.set))
    check = qs.select([args.id])[0]
    answer = Path(args.answer_file).read_text() if args.answer_file else args.answer
    if answer is None:
        print("error: give --answer or --answer-file", file=sys.stderr)
        return 2
    g = grade(check, answer, asked=args.asked, judge=_judge(args))
    print(describe(check, g))
    if args.json:
        print(json.dumps(g.to_dict(), default=str, ensure_ascii=False, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.eval.client_set")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("validate", help="check a question set file")
    p.add_argument("set")
    p.set_defaults(func=_cmd_validate)

    p = sub.add_parser("ask", help="ask a set's questions on an instance, then grade")
    p.add_argument("set")
    p.add_argument("--base-url", required=True)
    p.add_argument("--token-env", required=True, help="name of the env var holding the caller's token")
    p.add_argument("--agent", default=None, help="override every check's agent slug")
    p.add_argument("--only", nargs="*", default=None)
    p.add_argument("--repeats", type=int, default=None)
    p.add_argument("--timeout", type=float, default=300.0)
    p.add_argument("--pause", type=float, default=0.0)
    p.add_argument(
        "--handoff-wait",
        type=float,
        default=300.0,
        help="seconds to wait for the answer after the agent hands the question to another agent (0 = do not wait)",
    )
    p.add_argument("--out", default=None)
    p.add_argument("--compare", default=None, help="a previous run directory")
    p.add_argument("--no-truth", action="store_true", help="skip recomputing truth.sql before asking")
    _judge_args(p)
    p.set_defaults(func=_cmd_ask)

    p = sub.add_parser("truth", help="recompute every truth.sql on the instance; no model calls")
    p.add_argument("set")
    p.add_argument("--base-url", required=True)
    p.add_argument("--token-env", required=True)
    p.add_argument("--only", nargs="*", default=None)
    p.add_argument("--out", required=True)
    p.set_defaults(func=_cmd_truth)

    p = sub.add_parser("grade", help="grade (or re-grade) a run directory")
    p.add_argument("set")
    p.add_argument("--run", required=True)
    p.add_argument("--compare", default=None)
    _judge_args(p)
    p.set_defaults(func=_cmd_grade)

    p = sub.add_parser("try", help="grade one answer you paste in")
    p.add_argument("set")
    p.add_argument("--id", required=True)
    p.add_argument("--answer", default=None)
    p.add_argument("--answer-file", default=None)
    p.add_argument("--asked", action="store_true", help="the agent asked a clarifying question first")
    p.add_argument("--json", action="store_true")
    _judge_args(p)
    p.set_defaults(func=_cmd_try)

    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except SetError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

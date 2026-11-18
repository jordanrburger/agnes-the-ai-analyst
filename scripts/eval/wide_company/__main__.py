from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

DEFAULT_FIXTURE = Path("tests/fixtures/eval/outfitters_wide")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m scripts.eval.wide_company",
        description="Generate, check and load the wide company that Test B runs on. None of this calls a model.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    generate = sub.add_parser("generate", help="Rebuild the documents, truth tables, cases and lock from the seed.")
    generate.add_argument("--out", type=Path, default=DEFAULT_FIXTURE)
    generate.add_argument(
        "--seed", type=int, default=None, help="Another company from the same generator; the lock version names it"
    )
    generate.add_argument(
        "--adversarial",
        action="store_true",
        help="Also plant pairs of different entities whose names collide under a resolution rule",
    )
    check = sub.add_parser("check", help="Check every case against the truth tables and every fact against the text.")
    check.add_argument("--lock", type=Path, default=DEFAULT_FIXTURE / "protocol.lock")
    false_merges = sub.add_parser(
        "false-merges",
        help="Count the different entities each resolution rule would merge, from the truth tables and a saved build.",
    )
    false_merges.add_argument("--lock", type=Path, default=DEFAULT_FIXTURE / "protocol.lock")
    false_merges.add_argument(
        "--build", type=Path, default=None, help="A build folder holding extracted.jsonl to replay"
    )
    prove = sub.add_parser("prove", help="Upload and index every document on a stack, then time search.")
    prove.add_argument("--lock", type=Path, default=DEFAULT_FIXTURE / "protocol.lock")
    prove.add_argument("--base-url", default="http://127.0.0.1:8775")
    prove.add_argument("--instance-dir", type=Path, default=Path(".bench-runs/stub/instance"))
    answer = sub.add_parser(
        "answer",
        help="Ask arm A, B, C or D the cases of some tiers and keep each answer.",
    )
    answer.add_argument("--lock", type=Path, default=DEFAULT_FIXTURE / "protocol.lock")
    answer.add_argument(
        "--arm",
        choices=("A", "B", "C", "D"),
        default="A",
        help="A: graph off; B: graph, today's tools; C: graph with the aggregate tool (turns graph.exact_answers on); D: C on the lock's scripted, perfect build",
    )
    answer.add_argument("--tiers", required=True, help="Comma-separated: narrow, medium, wide")
    answer.add_argument("--runs", type=int, default=1, help="Answers per case")
    answer.add_argument("--max-usd", type=float, required=True, help="Stop before an answer would pass this spend")
    answer.add_argument(
        "--stack",
        choices=("scripted", "paid"),
        required=True,
        help="scripted: the stub stack, no spend; paid: the real engine",
    )
    answer.add_argument("--base-url", default="http://127.0.0.1:8765")
    answer.add_argument("--instance-dir", type=Path, default=Path(".bench-runs/instance"))
    answer.add_argument("--out", type=Path, required=True, help="Keeps checkpoint.jsonl; rerun to resume")
    answer.add_argument(
        "--answer-budget-usd",
        type=float,
        default=None,
        help="The most one answer may spend; set as the test agent's run budget. Required with --stack paid",
    )
    answer.add_argument("--plan-only", action="store_true", help="Print the count and estimate, then stop")
    score = sub.add_parser("score", help="Score saved answers and write the report. A paid provider calls a model.")
    score.add_argument("--lock", type=Path, default=DEFAULT_FIXTURE / "protocol.lock")
    score.add_argument(
        "--answers",
        action="append",
        required=True,
        help="ARM=PATH to an answers.jsonl or checkpoint.jsonl, or ARM=PATH#baseline to take one arm of a check. Repeatable",
    )
    score.add_argument("--out", type=Path, required=True, help="Keeps graded.jsonl, report.md and report.json")
    score.add_argument("--provider", choices=("anthropic", "vertex", "scripted"), required=True)
    score.add_argument("--max-usd", type=float, required=True, help="Refuses to start over this estimate")
    score.add_argument("--api-key-env", default=None)
    score.add_argument("--vertex-project", default=None)
    score.add_argument("--vertex-region", default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    from scripts.eval.wide_company.check import WideCompanyProblem, check_lock

    try:
        if args.command == "generate":
            from scripts.eval.wide_company.generate import write_fixture

            seed = {} if args.seed is None else {"seed": args.seed}
            lock = write_fixture(args.out, adversarial=args.adversarial, **seed)
            print(f"wrote {lock.path} sha256={lock.sha256}", file=sys.stderr)
            report = check_lock(lock.path)
        elif args.command == "check":
            report = check_lock(args.lock)
        elif args.command == "false-merges":
            from scripts.eval.lock import LockMismatch
            from scripts.eval.wide_company.false_merges import score_lock

            try:
                report = score_lock(args.lock, args.build)
            except LockMismatch as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 1
        elif args.command == "answer":
            from scripts.bench_memory.budget import BudgetExceeded
            from scripts.eval.checks import CheckRefused
            from scripts.eval.lock import LockMismatch
            from scripts.eval.spend import RoundBusy
            from scripts.eval.wide_company.answer import AnswerRequest, run_answers

            try:
                report = run_answers(
                    AnswerRequest(
                        lock=args.lock,
                        tiers=tuple(t.strip() for t in args.tiers.split(",") if t.strip()),
                        max_usd=args.max_usd,
                        out=args.out,
                        stack=args.stack,
                        base_url=args.base_url,
                        instance_dir=args.instance_dir,
                        runs=args.runs,
                        answer_budget_usd=args.answer_budget_usd,
                        plan_only=args.plan_only,
                        arm=args.arm,
                        command=" ".join(["python -m scripts.eval.wide_company", *sys.argv[1:]]),
                    )
                )
            except BudgetExceeded as exc:
                print(f"{exc}\nThe answers so far are kept; raise --max-usd and rerun to resume.", file=sys.stderr)
                return 3
            except (CheckRefused, LockMismatch, RoundBusy) as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 1
        elif args.command == "score":
            from scripts.eval.credentials import CredentialMissing
            from scripts.eval.lock import LockMismatch
            from scripts.eval.wide_company.score_run import ScoreRefused, ScoreRequest, run_score

            request = ScoreRequest(
                lock=args.lock,
                answers=tuple(args.answers),
                out=args.out,
                provider=args.provider,
                max_usd=args.max_usd,
                command=" ".join(["python -m scripts.eval.wide_company", *sys.argv[1:]]),
                api_key_env=args.api_key_env,
                vertex_project=args.vertex_project,
                vertex_region=args.vertex_region,
            )
            try:
                report = run_score(request)
            except (ScoreRefused, LockMismatch, CredentialMissing) as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 1
        else:
            from scripts.eval.wide_company.prove import prove_stack

            report = prove_stack(args.lock, args.base_url, args.instance_dir)
    except WideCompanyProblem as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

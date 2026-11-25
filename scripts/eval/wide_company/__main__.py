from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

DEFAULT_FIXTURE = Path("tests/fixtures/eval/outfitters_wide")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m scripts.eval.wide_company",
        description="Generate, check and load the wide company that Tests A and B run on. Only answer, plain and a paid score call a model.",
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
    registry = sub.add_parser(
        "registry-namesakes",
        help="Count the namesakes registry-first resolution would link, before and after the list lookup. Calls no model.",
    )
    registry.add_argument(
        "--lock", type=Path, default=DEFAULT_FIXTURE.with_name("outfitters_wide_adversarial") / "protocol.lock"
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
    answer.add_argument(
        "--cases", default="", help="Comma-separated case ids, asked instead of every case in the tiers"
    )
    plain = sub.add_parser(
        "plain",
        help="Test A: ask plain Claude (Claude Code, headless) the cases in a folder of the asker's documents.",
    )
    plain.add_argument("--lock", type=Path, default=DEFAULT_FIXTURE / "protocol.lock")
    plain.add_argument("--tiers", required=True, help="Comma-separated: narrow, medium, wide")
    plain.add_argument(
        "--per-tier", type=int, default=None, help="Ask this many cases per tier, picked by --sample-seed"
    )
    plain.add_argument("--sample-seed", type=int, default=0)
    plain.add_argument("--cases", default="", help="Comma-separated case ids, instead of --tiers sampling")
    plain.add_argument("--runs", type=int, default=1, help="Answers per case")
    plain.add_argument(
        "--max-usd", type=float, required=True, help="Stop before an answer, at its full limit, could pass this spend"
    )
    plain.add_argument("--answer-budget-usd", type=float, required=True, help="The most one answer may spend")
    plain.add_argument("--out", type=Path, required=True, help="Keeps checkpoint.jsonl; rerun to resume")
    plain.add_argument("--settings", type=Path, default=None, help="The plain arm's frozen settings file")
    plain.add_argument(
        "--facts",
        type=Path,
        default=None,
        help="A merged facts export from export-facts; adds each asker's readable facts as tables. "
        "Defaults the settings to plain_arm_prepared.yaml",
    )
    plain.add_argument("--api-key-env", default="ANTHROPIC_API_KEY")
    plain.add_argument("--claude-bin", default="claude")
    plain.add_argument(
        "--workspace-root",
        type=Path,
        default=None,
        help="Where the per-asker folders are built; outside the home folder. Defaults to the system temp folder",
    )
    plain.add_argument("--estimate-per-answer-usd", type=float, default=None)
    plain.add_argument("--plan-only", action="store_true", help="Print the cases, count and estimate, then stop")
    test_a = sub.add_parser("test-a-report", help="Test A's paired reading from scored answers. Calls no model.")
    test_a.add_argument(
        "--lock",
        type=Path,
        action="append",
        default=None,
        help="A world's lock; repeat for each world, in --graded order",
    )
    test_a.add_argument("--protocol", type=Path, default=Path("tests/fixtures/eval/test_a/protocol.yaml"))
    test_a.add_argument(
        "--graded", type=Path, action="append", required=True, help="graded.jsonl written by score; one per --lock"
    )
    test_a.add_argument(
        "--test-a-lock",
        type=Path,
        default=None,
        help="test_a.lock: keep only its chosen cases and check it pins each world",
    )
    test_a.add_argument(
        "--build-usd",
        type=float,
        default=None,
        help="What Agnes's graph build cost, for cost per right value; required unless --pilot",
    )
    test_a.add_argument(
        "--pilot", action="store_true", help="Compare only the cases the plain arm answered; no verdict"
    )
    test_a.add_argument(
        "--controls", type=Path, action="append", default=None, help="controls.jsonl from judge-controls, scored as J"
    )
    test_a.add_argument("--out", type=Path, required=True)
    worlds = sub.add_parser(
        "test-a-worlds",
        help="Test A: take the first passing seeds from --from-seed, build each world with its data layer, write test_a.lock.",
    )
    worlds.add_argument("--from-seed", type=int, default=20261115)
    worlds.add_argument("--count", type=int, default=2)
    worlds.add_argument("--root", type=Path, default=Path("tests/fixtures/eval/test_a"))
    test_a_check = sub.add_parser("test-a-check", help="Check test_a.lock, each world it pins and each data layer.")
    test_a_check.add_argument("--test-a-lock", type=Path, default=Path("tests/fixtures/eval/test_a/test_a.lock"))
    layer = sub.add_parser(
        "load-layer", help="Put a world's data layer on a bench stack: tables with row policies, metrics, memory items."
    )
    layer.add_argument("--lock", type=Path, required=True)
    layer.add_argument("--base-url", default="http://127.0.0.1:8765")
    layer.add_argument("--instance-dir", type=Path, default=Path(".bench-runs/instance"))
    export = sub.add_parser(
        "export-facts",
        help="Export a loaded build's merged graph, and check each asker sees in it what Agnes shows them. Calls no model.",
    )
    export.add_argument("--lock", type=Path, required=True)
    export.add_argument("--base-url", default="http://127.0.0.1:8765")
    export.add_argument("--instance-dir", type=Path, default=Path(".bench-runs/instance"))
    export.add_argument("--out", type=Path, required=True, help="The folder to write merged_facts.duckdb into")
    controls = sub.add_parser("judge-controls", help="Write planted answers whose scores are known, to score as arm J.")
    controls.add_argument("--lock", type=Path, default=DEFAULT_FIXTURE / "protocol.lock")
    controls.add_argument("--out", type=Path, required=True, help="The controls.jsonl to write")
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
        elif args.command == "registry-namesakes":
            from scripts.eval.lock import LockMismatch
            from scripts.eval.wide_company.registry_namesakes import score_lock as score_registry

            try:
                report = score_registry(args.lock)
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
                        case_ids=tuple(c.strip() for c in args.cases.split(",") if c.strip()),
                        command=" ".join(["python -m scripts.eval.wide_company", *sys.argv[1:]]),
                    )
                )
            except BudgetExceeded as exc:
                print(f"{exc}\nThe answers so far are kept; raise --max-usd and rerun to resume.", file=sys.stderr)
                return 3
            except (CheckRefused, LockMismatch, RoundBusy) as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 1
        elif args.command == "plain":
            from scripts.eval.checks import CheckRefused
            from scripts.eval.lock import LockMismatch
            from scripts.eval.spend import RoundBusy
            from scripts.eval.wide_company.plain import (
                DEFAULT_ESTIMATE_USD,
                DEFAULT_SETTINGS,
                PREPARED_SETTINGS,
                PlainRequest,
                PlainStopped,
                run_plain,
            )

            try:
                report = run_plain(
                    PlainRequest(
                        lock=args.lock,
                        tiers=tuple(t.strip() for t in args.tiers.split(",") if t.strip()),
                        max_usd=args.max_usd,
                        answer_budget_usd=args.answer_budget_usd,
                        out=args.out,
                        settings_file=args.settings or (PREPARED_SETTINGS if args.facts else DEFAULT_SETTINGS),
                        facts=args.facts,
                        runs=args.runs,
                        per_tier=args.per_tier,
                        sample_seed=args.sample_seed,
                        case_ids=tuple(c.strip() for c in args.cases.split(",") if c.strip()),
                        api_key_env=args.api_key_env,
                        claude_bin=args.claude_bin,
                        **({"workspace_root": args.workspace_root} if args.workspace_root else {}),
                        estimate_per_answer_usd=args.estimate_per_answer_usd or DEFAULT_ESTIMATE_USD,
                        plan_only=args.plan_only,
                        command=" ".join(["python -m scripts.eval.wide_company", *sys.argv[1:]]),
                    )
                )
            except PlainStopped as exc:
                print(str(exc), file=sys.stderr)
                return 3
            except (CheckRefused, LockMismatch, RoundBusy) as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 1
        elif args.command == "test-a-report":
            from scripts.eval.wide_company.test_a_run import run_test_a_report

            from scripts.eval.checks import CheckRefused

            try:
                report = run_test_a_report(
                    args.lock or [DEFAULT_FIXTURE / "protocol.lock"],
                    args.protocol,
                    args.graded,
                    args.out,
                    args.build_usd,
                    args.pilot,
                    args.controls or [],
                    args.test_a_lock,
                )
            except CheckRefused as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 1
        elif args.command == "test-a-worlds":
            from scripts.eval.wide_company.test_a_world import build_test_a

            report = build_test_a(
                args.root, args.from_seed, args.count, log=lambda line: print(line, file=sys.stderr, flush=True)
            )
        elif args.command == "test-a-check":
            from scripts.eval.wide_company.test_a_world import check_test_a

            report = check_test_a(args.test_a_lock)
        elif args.command == "load-layer":
            from scripts.eval.checks import CheckRefused
            from scripts.eval.lock import LockMismatch
            from scripts.eval.wide_company.layer_load import load_layer

            try:
                report = load_layer(args.lock, args.base_url, args.instance_dir)
            except (CheckRefused, LockMismatch) as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 1
        elif args.command == "export-facts":
            from scripts.eval.checks import CheckRefused
            from scripts.eval.lock import LockMismatch
            from scripts.eval.wide_company.facts_export import export_facts

            try:
                report = export_facts(args.lock, args.base_url, args.instance_dir, args.out)
            except (CheckRefused, LockMismatch) as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 1
        elif args.command == "judge-controls":
            from scripts.eval.wide_company.test_a_run import write_controls

            report = write_controls(args.lock, args.out)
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

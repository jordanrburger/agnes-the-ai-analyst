from __future__ import annotations

import argparse
import os
import shlex
import sys
from pathlib import Path

PHASES = ("download", "ingest", "answer", "judge", "diagnose", "report", "all")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m scripts.bench_memory")
    parser.add_argument("phase", choices=PHASES, help="what to run; `all` runs every phase in order")
    parser.add_argument("--tier", default="regression", help="a tier from scripts/bench_memory/tiers.yaml")
    parser.add_argument(
        "--arms",
        default=None,
        help=(
            "comma-separated subset of a0,a1,a2,b1,b1i,b2,b1e2e,b2e2e (dev: a0,a1,a2,b1,b1i; otherwise all but b2 "
            "and b2e2e); b2 and b2e2e run on LoCoMo only"
        ),
    )
    parser.add_argument("--instance-dir", type=Path, default=Path(".bench-runs/instance"))
    parser.add_argument(
        "--run-dir", type=Path, default=None, help="default: .bench-runs/<tier>; dev: a new .bench-runs/dev/<UTC time>"
    )
    parser.add_argument(
        "--max-usd",
        type=float,
        default=None,
        help=(
            "stop before a call whose estimate would take spend past this (dev default: 10); calls already "
            "running can still finish above it by what they cost beyond their estimates"
        ),
    )
    parser.add_argument("--data-dir", type=Path, default=Path(".bench-data"))
    parser.add_argument("--base-url", default=f"http://127.0.0.1:{os.environ.get('BENCH_AGNES_PORT', '8765')}")
    parser.add_argument("--answerer-model", default="claude-sonnet-5-5")
    parser.add_argument("--judge-model", default="claude-opus-5-5")
    parser.add_argument("--workers", type=int, default=8, help="parallel answerer and judge calls")
    parser.add_argument("--pool-size", type=int, default=2, help="bench users, i.e. notebooks ingested in parallel")
    parser.add_argument("--relay-timeout-s", type=float, default=900.0)
    parser.add_argument(
        "--b2-capture",
        choices=("inprocess", "jobs"),
        default="inprocess",
        help=(
            "inprocess (default): backdate each relayed B2 conversation to its session date, then run capture in "
            "this process through the session-facets job's own functions, so relative dates resolve against the "
            "session; jobs: leave the conversations at today's date and capture through POST /api/jobs"
        ),
    )
    parser.add_argument(
        "--rejudge",
        action="store_true",
        help=(
            "judge every answer again; a changed --judge-model or judge prompt is re-judged without it, and a "
            "resumed run finishes an interrupted rejudge"
        ),
    )
    return parser


def main() -> None:
    if sys.argv[1:2] == ["corpus"]:
        from scripts.bench_memory.corpus_run import main as corpus_main

        corpus_main(sys.argv[2:])
        return
    if sys.argv[1:2] == ["cbb"]:
        from scripts.bench_memory.cbb_run import main as cbb_main

        cbb_main(sys.argv[2:])
        return
    args = _parser().parse_args()
    from dotenv import load_dotenv

    env_file = args.instance_dir / "agnes.env"
    if env_file.exists():
        load_dotenv(env_file, override=False)

    from scripts.bench_memory import cost, dev, report
    from scripts.bench_memory.budget import Budget, BudgetExceeded, Unlimited
    from scripts.bench_memory.refusal import ProviderRefused, missing_judge_dependencies
    from scripts.bench_memory.run import (
        ALL_ARMS,
        E2E_ARMS,
        Settings,
        answer,
        diagnose,
        ingest,
        judge,
        load_items,
        tier_config,
    )

    missing = missing_judge_dependencies() if args.phase in ("judge", "all") else []
    if missing:
        raise SystemExit(
            f"the judges need {', '.join(missing)}, which this venv lacks; install it before spending anything:\n"
            f"  VIRTUAL_ENV=$PWD/.venv uv pip install {' '.join(missing)}"
        )
    is_dev = args.tier == "dev"
    default_arms = "a0,a1,a2,b1,b1i" if is_dev else "a0,a1,a2,b1,b1i,b1e2e"
    arms = tuple(a.strip() for a in (args.arms or default_arms).split(",") if a.strip())
    unknown = set(arms) - set(ALL_ARMS)
    if unknown:
        raise SystemExit(f"unknown arms: {sorted(unknown)}")
    for e2e_arm, base in E2E_ARMS.items():
        if e2e_arm in arms and base not in arms:
            raise SystemExit(f"{e2e_arm} is asked during {base}'s ingest; include {base} as well")
    token_file = args.instance_dir / "pat"
    settings = Settings(
        tier=args.tier,
        data_dir=args.data_dir,
        run_dir=args.run_dir or (dev.new_run_dir() if is_dev else Path(".bench-runs") / args.tier),
        instance_dir=args.instance_dir,
        base_url=args.base_url,
        admin_token=token_file.read_text().strip() if token_file.exists() else "",
        answerer_model=args.answerer_model,
        judge_model=args.judge_model,
        workers=args.workers,
        pool_size=args.pool_size,
        relay_timeout_s=args.relay_timeout_s,
        arms=arms,
        rejudge=args.rejudge,
        b2_capture=args.b2_capture,
        tier_config=tier_config(args.tier),
    )
    items = load_items(settings)
    print(f"tier {settings.tier}: {len(items)} items, {sum(len(i.questions) for i in items)} questions", flush=True)
    if args.phase == "download":
        return
    ledger = cost.install()
    max_usd = args.max_usd if args.max_usd is not None else (10.0 if is_dev else None)
    settings.run_dir.mkdir(parents=True, exist_ok=True)
    if max_usd is not None:
        settings.budget = Budget(max_usd, ledger, report.measured_spend(settings, items)["total_usd"])
    else:
        settings.budget = Unlimited()
    question_ids = {q.question_id for item in items for q in item.questions}
    key = dev.baseline_key(dev.MANIFEST, settings.answerer_model, settings.judge_model) if is_dev else None
    if key:
        restored = dev.restore_baselines(settings.run_dir, key, arms, question_ids)
        if restored:
            print(f"baselines {', '.join(restored)} restored from cache {key}", flush=True)
    stopped = None
    refused = None
    try:
        _run_phases(args.phase, settings, items, arms, ledger, ingest, answer, judge, diagnose, report)
    except BudgetExceeded as exc:
        stopped = str(exc)
    except ProviderRefused as exc:
        refused = str(exc)
    if key:
        dev.store_baselines(settings.run_dir, key, arms, question_ids)
    path = report.write(settings, items, ledger)
    print(path.read_text())
    print(f"per-question results: {settings.run_dir}/<arm>/judged.jsonl")
    if stopped:
        print(
            f"\n{stopped}\nresume with a cap above ${settings.budget.spent():.2f} in place of HIGHER_CAP:\n"
            f"{resume_command(sys.argv[1:], settings.run_dir)}",
            flush=True,
        )
        raise SystemExit(3)
    if refused:
        print(
            f"\nstopped: the model provider refused a call, so this run is incomplete and its scores are not "
            f"results.\n{refused}\nfix the quota, billing or credentials, then resume:\n"
            f"{resume_command(sys.argv[1:], settings.run_dir, cap=None)}",
            flush=True,
        )
        raise SystemExit(4)


def resume_command(argv: list[str], run_dir: Path, cap: str | None = "HIGHER_CAP") -> str:
    replaced = ("--run-dir", "--max-usd") if cap else ("--run-dir",)
    kept: list[str] = []
    skip = False
    for arg in argv:
        if skip:
            skip = False
        elif arg in replaced:
            skip = True
        elif arg != "--rejudge" and not arg.startswith(tuple(f"{flag}=" for flag in replaced)):
            kept.append(arg)
    return shlex.join(
        ["python", "-m", "scripts.bench_memory", *kept, "--run-dir", str(run_dir), *(["--max-usd", cap] if cap else [])]
    )


def _run_phases(phase, settings, items, arms, ledger, ingest, answer, judge, diagnose, report) -> None:
    from scripts.bench_memory.run import CONTEXT_ARMS, NOTEBOOK_ARMS

    if phase in ("ingest", "all") and set(arms) & set(NOTEBOOK_ARMS):
        if not settings.admin_token:
            raise SystemExit("no admin token; run scripts/bench_memory/stack.sh up first")
        ingest(settings, items)
    if phase in ("answer", "all"):
        for arm in arms:
            if arm in CONTEXT_ARMS:
                answer(settings, items, arm)
                report.persist_cost(settings, ledger)
    if phase in ("judge", "all"):
        for arm in arms:
            judge(settings, arm)
            report.persist_cost(settings, ledger)
    if phase in ("diagnose", "all"):
        for arm in arms:
            if arm in NOTEBOOK_ARMS:
                diagnose(settings, items, arm)
                report.persist_cost(settings, ledger)


if __name__ == "__main__":
    main()

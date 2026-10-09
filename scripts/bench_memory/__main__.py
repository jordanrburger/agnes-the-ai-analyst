from __future__ import annotations

import argparse
from pathlib import Path

PHASES = ("download", "ingest", "answer", "judge", "diagnose", "report", "all")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m scripts.bench_memory")
    parser.add_argument("phase", choices=PHASES, help="what to run; `all` runs every phase in order")
    parser.add_argument("--tier", default="regression", help="a tier from scripts/bench_memory/tiers.yaml")
    parser.add_argument(
        "--arms",
        default="a0,a1,a2,b1,b1i,b1e2e",
        help="comma-separated subset of a0,a1,a2,b1,b1i,b1e2e",
    )
    parser.add_argument("--instance-dir", type=Path, default=Path(".bench-runs/instance"))
    parser.add_argument("--run-dir", type=Path, default=None, help="default: .bench-runs/<tier>")
    parser.add_argument("--data-dir", type=Path, default=Path(".bench-data"))
    parser.add_argument("--base-url", default="http://127.0.0.1:8765")
    parser.add_argument("--answerer-model", default="claude-sonnet-5-5")
    parser.add_argument("--judge-model", default="claude-opus-5-5")
    parser.add_argument("--workers", type=int, default=8, help="parallel answerer and judge calls")
    parser.add_argument("--pool-size", type=int, default=2, help="bench users, i.e. notebooks ingested in parallel")
    parser.add_argument("--relay-timeout-s", type=float, default=900.0)
    parser.add_argument(
        "--rejudge", action="store_true", help="judge every answer again, e.g. after changing --judge-model"
    )
    return parser


def main() -> None:
    args = _parser().parse_args()
    from dotenv import load_dotenv

    env_file = args.instance_dir / "agnes.env"
    if env_file.exists():
        load_dotenv(env_file, override=False)

    from scripts.bench_memory import cost, report
    from scripts.bench_memory.run import (
        ALL_ARMS,
        CONTEXT_ARMS,
        E2E_ARM,
        NOTEBOOK_ARMS,
        Settings,
        answer,
        diagnose,
        ingest,
        judge,
        load_items,
        tier_config,
    )

    arms = tuple(a.strip() for a in args.arms.split(",") if a.strip())
    unknown = set(arms) - set(ALL_ARMS)
    if unknown:
        raise SystemExit(f"unknown arms: {sorted(unknown)}")
    if E2E_ARM in arms and "b1" not in arms:
        raise SystemExit("b1e2e is asked during b1's ingest; include b1 as well")
    token_file = args.instance_dir / "pat"
    settings = Settings(
        tier=args.tier,
        data_dir=args.data_dir,
        run_dir=args.run_dir or Path(".bench-runs") / args.tier,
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
        tier_config=tier_config(args.tier),
    )
    items = load_items(settings)
    print(f"tier {settings.tier}: {len(items)} items, {sum(len(i.questions) for i in items)} questions", flush=True)
    if args.phase == "download":
        return
    ledger = cost.install()
    if args.phase in ("ingest", "all") and set(arms) & set(NOTEBOOK_ARMS):
        if not settings.admin_token:
            raise SystemExit(f"no admin token at {token_file}; run scripts/bench_memory/stack.sh up first")
        ingest(settings, items)
    if args.phase in ("answer", "all"):
        for arm in arms:
            if arm in CONTEXT_ARMS:
                answer(settings, items, arm)
                report.persist_cost(settings, ledger)
    if args.phase in ("judge", "all"):
        for arm in arms:
            judge(settings, arm)
            report.persist_cost(settings, ledger)
    if args.phase in ("diagnose", "all"):
        for arm in arms:
            if arm in NOTEBOOK_ARMS:
                diagnose(settings, items, arm)
                report.persist_cost(settings, ledger)
    path = report.write(settings, items, ledger)
    print(path.read_text())
    print(f"per-question results: {settings.run_dir}/<arm>/judged.jsonl")


if __name__ == "__main__":
    main()

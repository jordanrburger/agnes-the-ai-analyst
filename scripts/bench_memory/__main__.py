from __future__ import annotations

import argparse
import json
from pathlib import Path


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m scripts.bench_memory")
    parser.add_argument("phase", choices=("download", "ingest", "answer", "judge", "report", "all"), help="what to run")
    parser.add_argument("--arm", choices=("a0", "a1", "b1", "b1i", "all"), default="all")
    parser.add_argument("--conversation", default="conv-26")
    parser.add_argument("--instance-dir", type=Path, default=Path(".bench-runs/instance"))
    parser.add_argument("--run-dir", type=Path, default=None)
    parser.add_argument("--data-dir", type=Path, default=Path(".bench-data"))
    parser.add_argument("--base-url", default="http://127.0.0.1:8765")
    parser.add_argument("--answerer-model", default="claude-sonnet-5-5")
    parser.add_argument("--judge-model", default="claude-opus-5-5")
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--relay-timeout-s", type=float, default=900.0)
    parser.add_argument("--reset-notebook", action="store_true")
    return parser


def main() -> None:
    args = _parser().parse_args()
    from dotenv import load_dotenv

    env_file = args.instance_dir / "agnes.env"
    if env_file.exists():
        load_dotenv(env_file, override=False)

    from scripts.bench_memory import cost, locomo
    from scripts.bench_memory.run import Settings, answer, ingest, judge, report

    if args.phase == "download":
        print(locomo.download(args.data_dir))
        return
    token_file = args.instance_dir / "pat"
    settings = Settings(
        data_dir=args.data_dir,
        run_dir=args.run_dir or Path(".bench-runs") / f"locomo-{args.conversation}",
        base_url=args.base_url,
        token=token_file.read_text().strip() if token_file.exists() else "",
        conversation=args.conversation,
        answerer_model=args.answerer_model,
        judge_model=args.judge_model,
        workers=args.workers,
        relay_timeout_s=args.relay_timeout_s,
        reset_notebook=args.reset_notebook,
    )
    arms = ("a0", "a1", "b1", "b1i") if args.arm == "all" else (args.arm,)
    ledger = cost.install()
    if args.phase in ("ingest", "all"):
        for arm in arms:
            if arm in ("b1", "b1i"):
                print(json.dumps(ingest(settings, arm), indent=2, default=str))
    if args.phase in ("answer", "all"):
        for arm in arms:
            answer(settings, arm)
    if args.phase in ("judge", "all"):
        for arm in arms:
            judge(settings, arm)
    if args.phase in ("report", "all", "answer", "judge"):
        result = report(settings, ledger)
        print((settings.run_dir / "bench.md").read_text())
        print(f"per-question results: {settings.run_dir}/<arm>/judged.jsonl")
        print(json.dumps(result.get("harness_llm_cost", {}), indent=2))


if __name__ == "__main__":
    main()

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
    check = sub.add_parser("check", help="Check every case against the truth tables and every fact against the text.")
    check.add_argument("--lock", type=Path, default=DEFAULT_FIXTURE / "protocol.lock")
    prove = sub.add_parser("prove", help="Upload and index every document on a stack, then time search.")
    prove.add_argument("--lock", type=Path, default=DEFAULT_FIXTURE / "protocol.lock")
    prove.add_argument("--base-url", default="http://127.0.0.1:8775")
    prove.add_argument("--instance-dir", type=Path, default=Path(".bench-runs/stub/instance"))
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    from scripts.eval.wide_company.check import WideCompanyProblem, check_lock

    try:
        if args.command == "generate":
            from scripts.eval.wide_company.generate import write_fixture

            lock = write_fixture(args.out)
            print(f"wrote {lock.path} sha256={lock.sha256}", file=sys.stderr)
            report = check_lock(lock.path)
        elif args.command == "check":
            report = check_lock(args.lock)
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

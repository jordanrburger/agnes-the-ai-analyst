#!/usr/bin/env python3
"""Compare a purpose's stored verdicts with the same purpose on another model, from the host.

    python3 scripts/dev/route_shadow_compare.py --purpose session_facets --model claude-haiku-5-5 --sample 50 --dry-run
    python3 scripts/dev/route_shadow_compare.py --purpose session_facets --model claude-haiku-5-5 --sample 50 --yes

This is the same comparison `agnes admin telemetry route-compare` runs on the
instance itself (src/route_compare.py holds the one implementation); use this
script only where you hold the database. It replays the N most recent stored
chat conversation analyses on --model, pinned regardless of any route, and
prints the estimate or the result as JSON: agreement per compared field, the
cost, and the ids of the records that disagreed. The re-extracted rows are
discarded; the calls it makes are recorded in the llm_calls ledger under
workload session_analysis, purpose shadow_compare.

A real run spends money on the instance it points at (DATABASE_URL), so it
needs --yes; without it the script prints the estimate and exits 2. It needs
the Postgres backend.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _parser() -> argparse.ArgumentParser:
    from src import route_compare

    def sample(raw: str) -> int:
        value = int(raw)
        if not 1 <= value <= route_compare.MAX_SAMPLE:
            raise argparse.ArgumentTypeError(f"--sample must be between 1 and {route_compare.MAX_SAMPLE}")
        return value

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--purpose",
        required=True,
        help=f"Purpose to compare; comparable: {', '.join(route_compare.COMPARABLE_PURPOSES)}.",
    )
    parser.add_argument("--model", required=True, help="Model to re-run the purpose on, e.g. claude-haiku-5-5.")
    parser.add_argument("--sample", type=sample, default=route_compare.DEFAULT_SAMPLE, help="Most recent answers.")
    parser.add_argument("--dry-run", action="store_true", help="Print the estimated cost and make no LLM call.")
    parser.add_argument("--yes", action="store_true", help="Confirm a real run, which spends money.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    from src import route_compare
    from src.repository_errors import RequiresPostgresBackend

    try:
        route_compare.check_purpose(args.purpose)
    except route_compare.PurposeRefused as exc:
        print(exc.message, file=sys.stderr)
        return 2
    try:
        if args.dry_run or not args.yes:
            print(json.dumps(route_compare.estimate(args.purpose, args.model, args.sample), indent=2))
            if args.dry_run:
                return 0
            print("a real run spends money; re-run with --yes to make the calls", file=sys.stderr)
            return 2
        print(json.dumps(route_compare.run(args.purpose, args.model, args.sample), indent=2))
    except RequiresPostgresBackend:
        print("route_shadow_compare needs the Postgres backend", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

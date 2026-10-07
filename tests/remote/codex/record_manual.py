from __future__ import annotations

import argparse
import json
import time

from tests.remote.codex._results import results_path

STATES = ("passed", "failed", "skipped", "known_issue")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tests.remote.codex.record_manual",
        description="Record the result of a manual Codex acceptance step into the suite's results file.",
    )
    parser.add_argument("--scenario", required=True, help="Scenario id, e.g. D.2 or D.V3")
    parser.add_argument("--state", choices=STATES, required=True)
    parser.add_argument("--area", type=int, help="Spec area number the scenario belongs to")
    parser.add_argument("--matrix-row", help="client-acceptance-matrix row the step proves")
    parser.add_argument("--client", default="codex-desktop", help="codex-desktop (default) or codex-cli")
    parser.add_argument("--note", default="", help="What was seen; the reason when not passed")
    parser.add_argument("--evidence", nargs="*", default=[], help="Paths to screenshots, logs, server responses")
    return parser


def record(argv: list[str] | None = None) -> dict:
    args = build_parser().parse_args(argv)
    row = {
        "id": f"manual::{args.client}::{args.scenario}",
        "scenario": args.scenario,
        "area": args.area,
        "matrix_row": args.matrix_row,
        "client": args.client,
        "state": args.state,
        "reason": args.note or None,
        "duration_s": None,
        "evidence": {"files": list(args.evidence), "recorded": time.time()},
    }
    path = results_path()
    data = json.loads(path.read_text()) if path.exists() else {}
    data.setdefault("meta", {})
    results = [r for r in data.get("results", []) if r.get("id") != row["id"]]
    data["results"] = [*results, row]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, default=str))
    return row


def main(argv: list[str] | None = None) -> int:
    row = record(argv)
    print(f"recorded {row['id']} = {row['state']} in {results_path()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

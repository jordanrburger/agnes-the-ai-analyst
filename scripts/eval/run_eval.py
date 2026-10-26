#!/usr/bin/env python3
"""Freeze an evaluation protocol, or score one change to the company brain on the
synthetic Example Outfitters cases, baseline arm against candidate arm, on the
local bench stack.

Usage:
    .venv/bin/python -m scripts.eval.run_eval lock --spec lock_draft.yaml --out protocol.lock
    .venv/bin/python -m scripts.eval.run_eval check --tier proposal --kind prompt --candidate prompt.md \\
        --targets tests/fixtures/eval/outfitters/mini/targets.yaml \\
        --lock tests/fixtures/eval/outfitters/mini/protocol.lock --provider scripted --max-usd 0 --out <dir>
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
from pathlib import Path

import httpx
import yaml

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.bench_memory.budget import BudgetExceeded
from scripts.eval.credentials import CredentialMissing
from scripts.eval.lock import LockMismatch, write_lock
from scripts.eval.preflight import PreflightError

EXIT_BUDGET = 3


def _repo_head() -> str | None:
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=_REPO_ROOT, capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    return out.stdout.strip() or None


def _resume_hint(args: argparse.Namespace) -> str:
    return "python -m scripts.eval.run_eval " + shlex.join(list(args.argv))


def _budget_stop(exc: BudgetExceeded, args: argparse.Namespace) -> int:
    print(f"[run_eval] {exc}\nresume with:\n{_resume_hint(args)}", file=sys.stderr)
    return EXIT_BUDGET


def _cmd_lock(args: argparse.Namespace) -> int:
    spec = yaml.safe_load(args.spec.read_text()) or {}
    if not spec.get("repo_commit"):
        spec["repo_commit"] = _repo_head()
    if args.out.exists() and not args.force:
        print(
            f"error: {args.out} exists; a changed protocol is a new version, pass --force to overwrite", file=sys.stderr
        )
        return 2
    try:
        lock = write_lock(spec, args.out)
    except (LockMismatch, KeyError, TypeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"[run_eval] wrote {lock.path} sha256={lock.sha256} pinning {', '.join(sorted(lock.raw['files']))}")
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    from scripts.eval.checks import CheckRefused, CheckRequest, run_check
    from scripts.eval.kinds import KindError

    request = CheckRequest(
        kind=args.kind,
        candidate=args.candidate,
        targets=args.targets,
        lock=args.lock,
        max_usd=args.max_usd,
        provider=args.provider,
        api_key_env=args.api_key_env,
        tier=args.tier,
        base_url=args.base_url,
        instance_dir=args.instance_dir,
        cache_dir=args.cache_dir,
        out=args.out,
        vertex_project=args.vertex_project,
        vertex_region=args.vertex_region,
    )
    try:
        result = run_check(request)
    except BudgetExceeded as exc:
        return _budget_stop(exc, args)
    except (
        CheckRefused,
        KindError,
        LockMismatch,
        CredentialMissing,
        PreflightError,
        httpx.HTTPError,
        OSError,
        KeyError,
        TypeError,
        ValueError,
    ) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result.to_json(), indent=2, sort_keys=True, default=str))
    return 0 if result.status == "verified" else 1


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    lock_p = sub.add_parser("lock", help="Freeze a protocol: pin every file the spec names by sha256.")
    lock_p.add_argument("--spec", required=True, type=Path, help="Draft lock YAML; file paths relative to --out")
    lock_p.add_argument("--out", required=True, type=Path, help="Where to write protocol.lock")
    lock_p.add_argument("--force", action="store_true", help="Overwrite an existing lock")
    lock_p.set_defaults(func=_cmd_lock)

    check_p = sub.add_parser(
        "check", help="Score one change on held-out cases, baseline against candidate, on the local bench stack."
    )
    check_p.add_argument("--tier", choices=("proposal", "comparison"), default="proposal")
    check_p.add_argument("--kind", required=True, help="memory_item, skill, prompt, graph or platform")
    check_p.add_argument("--candidate", type=Path, default=None, help="The change: a prompt file, skill dir or item YAML")
    check_p.add_argument(
        "--targets",
        type=Path,
        default=None,
        help="Target cases YAML (default: the lock's targets, else the kind's own set)",
    )
    check_p.add_argument("--lock", required=True, type=Path, help="protocol.lock; the check refuses on any mismatch")
    check_p.add_argument("--max-usd", required=True, type=float, help="Stop before a call would pass this spend")
    check_p.add_argument(
        "--provider",
        required=True,
        choices=("anthropic", "vertex", "scripted"),
        help="Who serves the judge; scripted makes no model call",
    )
    check_p.add_argument("--api-key-env", default=None, help="Env var holding the Anthropic key (--provider anthropic)")
    check_p.add_argument("--vertex-project", default=None)
    check_p.add_argument("--vertex-region", default=None)
    check_p.add_argument("--base-url", default="http://127.0.0.1:8765", help="The bench stack")
    check_p.add_argument("--instance-dir", type=Path, default=Path(".bench-runs/instance"))
    check_p.add_argument("--cache-dir", type=Path, default=Path(".eval-cache"), help="Baseline answer cache root")
    check_p.add_argument("--out", type=Path, default=None, help="Write result.json, summary.md and answers.jsonl here")
    check_p.set_defaults(func=_cmd_check)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    args.argv = list(sys.argv[1:] if argv is None else argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

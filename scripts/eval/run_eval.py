#!/usr/bin/env python3
"""Freeze an evaluation protocol, or score one change to the company brain on the
synthetic Example Outfitters cases, baseline arm against candidate arm, on the
local bench stack.

Usage:
    .venv/bin/python -m scripts.eval.run_eval lock --spec lock_draft.yaml --out protocol.lock
    .venv/bin/python -m scripts.eval.run_eval check --tier proposal --kind prompt --candidate prompt.md \\
        --targets tests/fixtures/eval/outfitters/mini/targets.yaml \\
        --lock tests/fixtures/eval/outfitters/mini/protocol.lock --provider scripted --max-usd 0 --out <dir>
    .venv/bin/python -m scripts.eval.run_eval build-company --lock <lock> --provider scripted --max-usd 0 --out <dir>
    .venv/bin/python -m scripts.eval.run_eval pin-build --lock <lock> --build <dir> --version <new lock version>
    .venv/bin/python -m scripts.eval.run_eval load-build --lock <lock>
    .venv/bin/python -m scripts.eval.run_eval score-build --lock <lock> --out <dir>
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import signal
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
    print(
        f"[run_eval] {exc}\nspend so far counts toward --max-usd, so raise it, then resume with:\n{_resume_hint(args)}",
        file=sys.stderr,
    )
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
    from scripts.eval.spend import RoundBusy

    def stop(signum: int, _frame: object) -> None:
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, stop)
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
        RoundBusy,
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


def _build_errors() -> tuple[type[BaseException], ...]:
    from connectors.sharepoint.facts_extraction import (
        FactsDocumentError,
        FactsExtractionDisabled,
        FactsExtractionUnavailable,
        ProviderLimitHit,
    )
    from scripts.eval.company_build import BuildFailed, BuildRefused, ExtractionRefused

    return (
        BuildRefused,
        BuildFailed,
        ExtractionRefused,
        FactsDocumentError,
        FactsExtractionDisabled,
        FactsExtractionUnavailable,
        ProviderLimitHit,
        LockMismatch,
        CredentialMissing,
        httpx.HTTPError,
        OSError,
        KeyError,
        TypeError,
        ValueError,
    )


def _cmd_build_company(args: argparse.Namespace) -> int:
    from scripts.eval.company_build import BuildRequest, build_company

    request = BuildRequest(
        lock=args.lock,
        max_usd=args.max_usd,
        provider=args.provider,
        out=args.out,
        api_key_env=args.api_key_env,
        base_url=args.base_url,
        instance_dir=args.instance_dir,
        cache_dir=args.cache_dir,
        vertex_project=args.vertex_project,
        vertex_region=args.vertex_region,
        command=_resume_hint(args),
        plan_only=args.plan_only,
    )
    try:
        result = build_company(request)
    except BudgetExceeded as exc:
        return _budget_stop(exc, args)
    except _build_errors() as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True, default=str))
    return 0


def _cmd_sample_extraction(args: argparse.Namespace) -> int:
    from scripts.eval.extraction_sample import SampleRequest, sample_extraction

    request = SampleRequest(
        lock=args.lock,
        documents=args.documents,
        max_usd=args.max_usd,
        provider=args.provider,
        out=args.out,
        api_key_env=args.api_key_env,
        base_url=args.base_url,
        instance_dir=args.instance_dir,
        vertex_project=args.vertex_project,
        vertex_region=args.vertex_region,
        command=_resume_hint(args),
        plan_only=args.plan_only,
        table_relationships=args.table_relationships,
        table_row_edges=args.table_row_edges,
        table_reask=args.table_reask,
    )
    try:
        result = sample_extraction(request)
    except BudgetExceeded as exc:
        return _budget_stop(exc, args)
    except _build_errors() as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True, default=str))
    return 0


def _cmd_load_build(args: argparse.Namespace) -> int:
    from scripts.eval.checks import CheckRefused, connect
    from scripts.eval.company_build import load_build, parse_identity
    from scripts.eval.lock import load_lock

    try:
        driver, _ = connect(args.base_url, args.instance_dir)
        result = load_build(
            driver, load_lock(args.lock), identity=parse_identity(args.identity), source_status=args.source_status
        )
    except (CheckRefused, *_build_errors()) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True, default=str))
    return 0


def _cmd_pin_build(args: argparse.Namespace) -> int:
    from scripts.eval.company_build import pin_build

    try:
        lock = pin_build(args.lock, args.build, version=args.version)
    except _build_errors() as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"[run_eval] {lock.path} is now {args.version} sha256={lock.sha256}, pinning the build at {args.build}")
    return 0


def _cmd_score_build(args: argparse.Namespace) -> int:
    from scripts.eval.company_build import score_build, write_score
    from scripts.eval.lock import load_lock, verify_lock

    try:
        lock = load_lock(args.lock)
        verify_lock(lock)
        dsn = None
        if args.graph_dsn_env:
            dsn = os.environ.get(args.graph_dsn_env)
            if not dsn:
                print(f"error: {args.graph_dsn_env} is not set", file=sys.stderr)
                return 2
        score = score_build(lock, graph_dsn=dsn)
        if args.out is not None:
            write_score(args.out, score)
    except _build_errors() as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(score, indent=2, sort_keys=True))
    return 0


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
    check_p.add_argument(
        "--kind", required=True, help="memory_item, skill, prompt, workspace_prompt, graph or platform"
    )
    check_p.add_argument(
        "--candidate", type=Path, default=None, help="The change: a prompt file, skill dir or item YAML"
    )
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
    check_p.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Keep checkpoint.jsonl here, then write result.json, summary.md and answers.jsonl; rerun to resume",
    )
    check_p.set_defaults(func=_cmd_check)

    build_p = sub.add_parser(
        "build-company", help="Upload the documents, author the ontology, extract the graph and save the build."
    )
    build_p.add_argument("--lock", required=True, type=Path, help="protocol.lock; the build refuses on any mismatch")
    build_p.add_argument("--max-usd", required=True, type=float, help="Stop before a call would pass this spend")
    build_p.add_argument(
        "--provider",
        required=True,
        choices=("anthropic", "vertex", "scripted"),
        help="Who serves the ontology and extraction calls; scripted reads the fixture and calls no model",
    )
    build_p.add_argument("--api-key-env", default=None, help="Env var holding the Anthropic key (--provider anthropic)")
    build_p.add_argument("--vertex-project", default=None)
    build_p.add_argument("--vertex-region", default=None)
    build_p.add_argument("--base-url", default="http://127.0.0.1:8765", help="The bench stack")
    build_p.add_argument("--instance-dir", type=Path, default=Path(".bench-runs/instance"))
    build_p.add_argument("--cache-dir", type=Path, default=Path(".eval-cache"), help="Per-document checkpoints")
    build_p.add_argument(
        "--out", type=Path, default=None, help="Where to save the build (default: saved_build/ by the lock)"
    )
    build_p.add_argument(
        "--plan-only",
        action="store_true",
        help="Print the command, estimate and prompt size, then stop before any call",
    )
    build_p.set_defaults(func=_cmd_build_company)

    load_p = sub.add_parser("load-build", help="Load the lock's saved build onto a stack, with no model call.")
    load_p.add_argument("--lock", required=True, type=Path, help="A protocol.lock that pins a saved build")
    load_p.add_argument("--base-url", default="http://127.0.0.1:8765", help="The bench stack")
    load_p.add_argument("--instance-dir", type=Path, default=Path(".bench-runs/instance"))
    load_p.add_argument(
        "--identity",
        action="append",
        default=[],
        help="type.attr=true|alias|person_name, marked in the ontology before it is imported, as an admin would",
    )
    load_p.add_argument(
        "--source-status",
        action="store_true",
        help="Send each document's own status from the fixture index, as a source reporting a file's status would",
    )
    load_p.set_defaults(func=_cmd_load_build)

    pin_p = sub.add_parser("pin-build", help="Pin a saved build in the lock, as a new lock version.")
    pin_p.add_argument("--lock", required=True, type=Path)
    pin_p.add_argument("--build", required=True, type=Path, help="The saved build directory")
    pin_p.add_argument("--version", required=True, help="The new lock version")
    pin_p.set_defaults(func=_cmd_pin_build)

    score_p = sub.add_parser("score-build", help="Score the saved build against facts.jsonl, with no model call.")
    score_p.add_argument("--lock", required=True, type=Path, help="A protocol.lock that pins a saved build")
    score_p.add_argument("--out", type=Path, default=None, help="Write extraction_score.json and .md here")
    score_p.add_argument(
        "--graph-dsn-env",
        default=None,
        help="Name of a variable holding a Postgres DSN of a stack the build is loaded into; also reads that graph, read-only",
    )
    score_p.set_defaults(func=_cmd_score_build)

    sample_p = sub.add_parser(
        "sample-extraction",
        help="Extract listed documents again with the pinned build's ontology, keeping every reply and failed quote.",
    )
    sample_p.add_argument("--lock", required=True, type=Path, help="A protocol.lock that pins a saved build")
    sample_p.add_argument("--documents", required=True, type=Path, help="A file with one document id per line")
    sample_p.add_argument("--max-usd", required=True, type=float, help="Stop before a call would pass this spend")
    sample_p.add_argument("--provider", required=True, choices=("anthropic", "vertex", "scripted"))
    sample_p.add_argument(
        "--api-key-env", default=None, help="Env var holding the Anthropic key (--provider anthropic)"
    )
    sample_p.add_argument("--vertex-project", default=None)
    sample_p.add_argument("--vertex-region", default=None)
    sample_p.add_argument("--base-url", default="http://127.0.0.1:8765", help="The bench stack")
    sample_p.add_argument("--instance-dir", type=Path, default=Path(".bench-runs/instance"))
    sample_p.add_argument("--out", required=True, type=Path, help="Keeps sample.jsonl and summary.json; resumes")
    sample_p.add_argument("--plan-only", action="store_true", help="Print the command and estimate, then stop")
    sample_p.add_argument(
        "--table-relationships",
        action="store_true",
        default=None,
        help="Extract as with the extraction_facts_table_relationships switch on: a table row states relationships. "
        "Without it, the lock's extraction_table_relationships decides",
    )
    sample_p.add_argument(
        "--table-row-edges",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Extract as with the extraction_facts_table_row_edges switch on or off. "
        "Without it, the lock's extraction_table_row_edges decides",
    )
    sample_p.add_argument(
        "--table-reask",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Extract as with the extraction_facts_table_reask switch on or off. "
        "Without it, the lock's extraction_table_reask decides",
    )
    sample_p.set_defaults(func=_cmd_sample_extraction)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    args.argv = list(sys.argv[1:] if argv is None else argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

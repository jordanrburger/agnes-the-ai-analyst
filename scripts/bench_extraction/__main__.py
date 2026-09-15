"""CLI entry point for the extraction-model bench: `run`, `gold bootstrap`
and `gold verify`, all over one corpus of converted documents.

    python -m scripts.bench_extraction run \\
        --corpus PATH [--gold PATH] --models a,b,c --out PATH
    python -m scripts.bench_extraction gold bootstrap \\
        --corpus PATH --models a,b --out PATH
    python -m scripts.bench_extraction gold verify \\
        --corpus PATH --gold PATH

Real documents, their gold labels, and any per-instance ontology never live
in this repo — it is the public source-available distribution. `--corpus`
is therefore required, with no default, on every subcommand above,
including `gold verify`: its one job is checking evidence against the
production verbatim gate (`gold.accept`), which needs the documents
themselves to check against.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from scripts.bench_extraction.arms.base import Arm, ArmResult, merge
from scripts.bench_extraction.corpus import Document
from scripts.bench_extraction.documents import load_document_corpus
from scripts.bench_extraction.gold import GoldEvidenceRejected, accept, bootstrap, finalize, merge_gold
from scripts.bench_extraction.ontology import (
    GlinerSchema,
    OntologyMismatch,
    assert_renderings_agree,
    load_model,
    render_for_gliner,
    render_for_llm,
)
from scripts.bench_extraction.registry import build_arm, load_registry
from scripts.bench_extraction.report import score_per_document, write_report
from scripts.bench_extraction.score import score

_HERE = Path(__file__).resolve().parent
_DEFAULT_REGISTRY = _HERE / "models.yaml"
# The eval fixture ontology and a real deployment's ontology.yaml declare the
# same node/edge types (design doc: "the ontology is not a variable"), and
# unlike the corpus and gold file it is not customer document content, so it
# is safe to ship as the CLI's default rather than force every invocation to
# repeat --ontology.
_DEFAULT_ONTOLOGY = _HERE.parents[1] / "tests/fixtures/eval/ontology.yaml"


class BenchError(RuntimeError):
    """An expected, user-facing CLI failure. Printed cleanly, no traceback."""


class ModelFailedEverywhere(BenchError):
    """A model raised on every single document in the run.

    A silent zero is indistinguishable from "this model extracted nothing",
    which is the failure mode this whole project keeps meeting -- so this
    must abort the run rather than be folded into a quiet skip count.
    """


# --------------------------------------------------------------------------
# Shared plumbing: ontology gate, model resolution, per-document execution.
# --------------------------------------------------------------------------


def _load_schema(ontology_yaml: Path) -> GlinerSchema:
    """Load the ontology and enforce the hard cross-rendering gate.

    `assert_renderings_agree` raises `OntologyMismatch` -- deliberately not a
    warning -- when the LLM prompt and the GLiNER schema disagree, because
    the arms would then not be answering the same question.
    """
    model = load_model(ontology_yaml)
    llm_text = render_for_llm(model)
    schema = render_for_gliner(model)
    assert_renderings_agree(model, llm_text, schema)
    return schema


def _resolve_arms(models_arg: str, registry_path: Path, ontology_yaml: Path, schema: GlinerSchema) -> dict[str, Arm]:
    keys = [k.strip() for k in models_arg.split(",") if k.strip()]
    if not keys:
        raise BenchError("--models must name at least one declared model")
    registry = load_registry(registry_path)
    unknown = [k for k in keys if k not in registry]
    if unknown:
        raise BenchError(f"unknown model(s) {unknown}; declared models: {sorted(registry)}")
    return {key: build_arm(registry[key], schema=schema, ontology_yaml=ontology_yaml) for key in keys}


def _run_over_corpus(arm: Arm, docs: list[Document]) -> list[ArmResult]:
    """Run one arm over every document, in corpus order.

    A document that raises is logged and counted as skipped rather than
    aborting the run -- matching production's posture that one bad document
    must not cost a corpus its pass. But a model that raised on EVERY
    document never actually ran; reporting that as a clean pass with zero
    results would be the silent-zero failure this project keeps meeting, so
    that case raises instead of returning.
    """
    results: list[ArmResult] = []
    failures = 0
    for doc in docs:
        try:
            results.append(arm.run(doc))
        except Exception as exc:  # noqa: BLE001 - deliberately broad: any arm failure is a per-doc skip
            print(f"[bench] {arm.name} failed on {doc.doc_id}: {exc}", file=sys.stderr)
            results.append(ArmResult(skipped=True))
            failures += 1
    if docs and failures == len(docs):
        raise ModelFailedEverywhere(
            f"model {arm.name!r} failed on all {len(docs)} document(s) in this run; "
            "refusing to report that as a clean zero-result pass"
        )
    return results


# --------------------------------------------------------------------------
# `run`
# --------------------------------------------------------------------------


def cmd_run(args: argparse.Namespace) -> int:
    docs, truth = load_document_corpus(args.corpus, gold=args.gold)
    if not docs:
        raise BenchError(f"no documents found under {args.corpus}")
    schema = _load_schema(args.ontology)
    arms = _resolve_arms(args.models, args.registry, args.ontology, schema)

    per_doc_results: dict[str, list[ArmResult]] = {}
    merged: dict[str, ArmResult] = {}
    for name, arm in arms.items():
        per_doc_results[name] = _run_over_corpus(arm, docs)
        merged[name] = merge(per_doc_results[name])

    truth = truth or {"nodes": [], "edges": []}
    boards = {name: score(merged[name], truth, docs) for name in arms}
    per_document = score_per_document(per_doc_results, truth, docs)

    meta = {
        "tier": args.tier,
        "corpus": str(args.corpus),
        "gold": str(args.gold) if args.gold else None,
        "models": sorted(arms),
        "docs": len(docs),
    }
    report_path = write_report(boards, meta, args.out, per_document=per_document)
    print(f"wrote {report_path}")
    return 0


# --------------------------------------------------------------------------
# `gold bootstrap`
# --------------------------------------------------------------------------


def cmd_gold_bootstrap(args: argparse.Namespace) -> int:
    docs, _ = load_document_corpus(args.corpus)
    if not docs:
        raise BenchError(f"no documents found under {args.corpus}")
    schema = _load_schema(args.ontology)
    arms = _resolve_arms(args.models, args.registry, args.ontology, schema)

    # One list per model -- its nodes plus its edges, combined. `bootstrap`
    # routes them by shape internally (an edge fact carries both src/dst).
    per_model: dict[str, list[dict]] = {}
    for name, arm in arms.items():
        merged = merge(_run_over_corpus(arm, docs))
        per_model[name] = [*merged.nodes, *merged.edges]

    candidates = bootstrap(per_model, docs=docs)
    existing = json.loads(args.out.read_text(encoding="utf-8")) if args.out.exists() else {"nodes": [], "edges": []}
    combined = merge_gold(existing, candidates)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(combined, indent=2), encoding="utf-8")

    all_models = set(arms)
    full_agreement = sum(
        1
        for bucket in ("nodes", "edges")
        for fact in combined[bucket]
        if set(fact.get("_agreement") or []) == all_models
    )
    print("proposed: " + ", ".join(f"{name}={len(per_model[name])}" for name in sorted(per_model)))
    print(
        f"merged into {args.out}: {len(combined['nodes'])} node candidate(s), "
        f"{len(combined['edges'])} edge candidate(s), {full_agreement} agreed on by all "
        f"{len(all_models)} model(s)"
    )
    return 0


# --------------------------------------------------------------------------
# `gold verify`
# --------------------------------------------------------------------------


def _fact_label(fact: dict[str, Any]) -> str:
    if "src" in fact and "dst" in fact:
        return f"edge {fact.get('src')} --{fact.get('type')}--> {fact.get('dst')}"
    return f"node {fact.get('id')} ({fact.get('type')})"


def _print_fact(fact: dict[str, Any]) -> None:
    agreement = fact.get("_agreement") or []
    print(f"\n{_fact_label(fact)} -- proposed by {agreement or 'nobody (manually added)'}")
    for attr, value in (fact.get("attrs") or {}).items():
        print(f"  {attr} = {value!r}")
    for ev in fact.get("evidence") or []:
        print(f"  evidence [{ev.get('doc_id')}]: {ev.get('quote')!r}")


def _edit_fact(fact: dict[str, Any]) -> dict[str, Any] | None:
    """Open the fact as JSON in $EDITOR; return the edited fact, or None on
    a cancelled/unparsable edit (never silently discarding the original)."""
    editor = os.environ.get("EDITOR", "vi")
    fd, raw_path = tempfile.mkstemp(suffix=".json")
    os.close(fd)  # only the path is wanted; write_text below opens its own handle
    tmp_path = Path(raw_path)
    try:
        tmp_path.write_text(json.dumps(fact, indent=2), encoding="utf-8")
        subprocess.run([editor, str(tmp_path)], check=True)
        return json.loads(tmp_path.read_text(encoding="utf-8"))
    except (subprocess.CalledProcessError, json.JSONDecodeError, OSError):
        return None
    finally:
        tmp_path.unlink(missing_ok=True)


def _review_one(fact: dict[str, Any], docs: list[Document], input_fn: Any = input) -> tuple[str, dict[str, Any] | None]:
    """Decide the fate of one candidate fact.

    Returns (outcome, fact) where outcome is one of "accepted", "edited",
    "rejected", "gate_refused", "skipped", "quit". `fact` is the (possibly
    updated) record to keep for "accepted"/"edited", and None otherwise.
    """
    _print_fact(fact)
    while True:
        try:
            choice = input_fn("[a]ccept / [r]eject / [e]dit / [s]kip / [q]uit: ").strip().lower()
        except EOFError:
            return "quit", None
        if choice in ("a", "accept"):
            try:
                return "accepted", accept(fact, docs=docs)
            except GoldEvidenceRejected as exc:
                print(f"  refused by the production gate: {exc}")
                return "gate_refused", None
        if choice in ("e", "edit"):
            edited = _edit_fact(fact)
            if edited is None:
                print("  edit cancelled or unparsable; leaving unreviewed")
                return "skipped", None
            try:
                return "edited", accept(edited, docs=docs)
            except GoldEvidenceRejected as exc:
                print(f"  refused by the production gate: {exc}")
                return "gate_refused", None
        if choice in ("r", "reject"):
            return "rejected", None
        if choice in ("s", "skip"):
            return "skipped", None
        if choice in ("q", "quit"):
            return "quit", None
        print("  please answer a/r/e/s/q")


def _verify_interactive(
    gold: dict[str, Any], docs: list[Document], input_fn: Any = input
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, int]]:
    """Walk every unreviewed fact disagreement-first (fewest proposers
    first), then rejoin the results with already-reviewed facts untouched.
    """
    stats = {"accepted": 0, "edited": 0, "rejected": 0, "gate_refused": 0, "skipped": 0}
    kept: dict[str, list[dict[str, Any]]] = {"nodes": [], "edges": []}
    queue: list[tuple[str, dict[str, Any]]] = []
    for bucket in ("nodes", "edges"):
        for fact in gold.get(bucket) or []:
            if fact.get("_reviewed"):
                kept[bucket].append(fact)
            else:
                queue.append((bucket, fact))
    # Fewest proposers first: unanimous facts are usually right and can be
    # skimmed, so review attention goes where models actually disagreed.
    queue.sort(key=lambda item: len(item[1].get("_agreement") or []))

    quitting = False
    for bucket, fact in queue:
        if quitting:
            kept[bucket].append(fact)
            continue
        outcome, updated = _review_one(fact, docs, input_fn)
        if outcome == "quit":
            quitting = True
            kept[bucket].append(fact)
        elif outcome == "skipped":
            stats["skipped"] += 1
            kept[bucket].append(fact)
        elif outcome == "rejected":
            stats["rejected"] += 1
        elif outcome == "gate_refused":
            stats["gate_refused"] += 1
        elif outcome in ("accepted", "edited") and updated is not None:
            stats[outcome] += 1
            kept[bucket].append(updated)
    return kept, stats


def cmd_gold_verify(args: argparse.Namespace) -> int:
    docs, _ = load_document_corpus(args.corpus)
    if not docs:
        raise BenchError(f"no documents found under {args.corpus}")
    if not args.gold.exists():
        raise BenchError(f"gold file not found: {args.gold}")
    gold = json.loads(args.gold.read_text(encoding="utf-8"))
    gold.setdefault("nodes", [])
    gold.setdefault("edges", [])

    result, stats = _verify_interactive(gold, docs)

    remaining_unreviewed = sum(1 for bucket in ("nodes", "edges") for f in result[bucket] if not f.get("_reviewed"))
    final = finalize(result) if remaining_unreviewed == 0 else result
    args.gold.write_text(json.dumps(final, indent=2), encoding="utf-8")

    print(
        f"accepted={stats['accepted']} edited={stats['edited']} rejected={stats['rejected']} "
        f"gate_refused={stats['gate_refused']} skipped={stats['skipped']} "
        f"remaining_unreviewed={remaining_unreviewed}"
    )
    return 0


# --------------------------------------------------------------------------
# argparse wiring
# --------------------------------------------------------------------------


def _add_corpus_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--corpus",
        required=True,
        type=Path,
        help="Directory of converted documents. Never committed to this repo.",
    )


def _add_registry_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--registry", type=Path, default=_DEFAULT_REGISTRY, help="Model registry YAML")


def _add_ontology_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--ontology", type=Path, default=_DEFAULT_ONTOLOGY, help="ontology.yaml this bench measures against"
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m scripts.bench_extraction", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="Run one or more models over a corpus and score them against gold.")
    _add_corpus_arg(run_p)
    run_p.add_argument("--gold", type=Path, default=None, help="Ground-truth file; F1 is degenerate without it")
    run_p.add_argument("--models", required=True, help="Comma-separated model keys declared in --registry")
    run_p.add_argument("--out", required=True, type=Path, help="Directory to write bench.json/bench.md into")
    run_p.add_argument("--tier", default="run", help="Label shown in the report header")
    _add_registry_arg(run_p)
    _add_ontology_arg(run_p)
    run_p.set_defaults(func=cmd_run)

    gold_p = sub.add_parser("gold", help="Build or review a gold set.")
    gold_sub = gold_p.add_subparsers(dest="gold_command", required=True)

    boot_p = gold_sub.add_parser("bootstrap", help="Run models and merge their output into gold candidates.")
    _add_corpus_arg(boot_p)
    boot_p.add_argument("--models", required=True, help="Comma-separated model keys declared in --registry")
    boot_p.add_argument("--out", required=True, type=Path, help="Gold file to write/merge candidates into")
    _add_registry_arg(boot_p)
    _add_ontology_arg(boot_p)
    boot_p.set_defaults(func=cmd_gold_bootstrap)

    verify_p = gold_sub.add_parser("verify", help="Review candidates disagreement-first, against the corpus.")
    _add_corpus_arg(verify_p)
    verify_p.add_argument("--gold", required=True, type=Path, help="Gold file to review in place")
    verify_p.set_defaults(func=cmd_gold_verify)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (BenchError, OntologyMismatch) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

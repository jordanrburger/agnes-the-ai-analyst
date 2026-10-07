"""One JSON record and one Markdown report per bench run.

`write_report`'s base (aggregate-only) shape and signature come first;
`per_document` is a later, defaulted keyword addition (spec: an aggregate
over a corpus this small -- 8 documents spanning roughly 4k-71k characters,
~17x apart -- hides everything, since one hard document can dominate a
mean). Existing callers that never pass `per_document` are unaffected.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

from scripts.bench_extraction.arms.base import ArmResult
from scripts.bench_extraction.corpus import Document
from scripts.bench_extraction.score import Scoreboard, score


def score_per_document(
    results: dict[str, list[ArmResult]], truth: dict[str, Any], docs: list[Document]
) -> dict[str, dict[str, Scoreboard]]:
    """One board per (model, document).

    `results[model]` is the same per-document `ArmResult` list `merge()`
    (arms/base.py) folds into a corpus-level result -- one entry per
    document, in corpus order -- so it is zipped against `docs` directly
    rather than re-run.

    Ground truth is filtered PER DOCUMENT before scoring: a fact belongs to
    a document when any of its evidence entries cites that document's
    `doc_id`. Scoring every document against the whole corpus's truth would
    make each one look like it missed almost everything it was never asked
    to find.

    `prepared_false_claims` is carried over the same way, filtered on its
    own `doc_id` field (these rows are claim-rows, not evidence-bearing
    facts -- `doc_id` sits directly on the row, not nested under an
    `evidence` list). Dropping this bucket here -- as opposed to just
    `nodes`/`edges` -- would starve `score()`'s `_fabrication_trap_passed`
    of the one document it's supposed to trap on, making
    `fabrication_trap_passed` silently and unconditionally `True` for every
    per-document board even when that document's model result actually
    emitted the fabricated quote.
    """
    out: dict[str, dict[str, Scoreboard]] = {}
    for model, per_doc_results in results.items():
        out[model] = {}
        for doc, result in zip(docs, per_doc_results, strict=True):
            doc_truth: dict[str, Any] = {
                bucket: [
                    fact
                    for fact in truth.get(bucket) or []
                    if any(e.get("doc_id") == doc.doc_id for e in (fact.get("evidence") or []))
                ]
                for bucket in ("nodes", "edges")
            }
            doc_truth["planted_elements"] = truth.get("planted_elements") or {}
            doc_truth["prepared_false_claims"] = [
                claim for claim in truth.get("prepared_false_claims") or [] if claim.get("doc_id") == doc.doc_id
            ]
            out[model][doc.doc_id] = score(result, doc_truth, [doc])
    return out


def _evidence_cell(board: Scoreboard) -> str:
    # evidence_validity is 1.0 both when every citation checked out AND when
    # there were none to check -- always render the count alongside the
    # ratio so silence never reads as a perfect score.
    if not board.evidence_count:
        return "no citations"
    return f"{board.evidence_validity:.3f} ({board.evidence_count} cited)"


def _optional_cell(value: float | None, digits: int = 3) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}"


def _trap_cell(board: Scoreboard) -> str:
    # fabrication_trap_passed is True both when the arm avoided every
    # fabricated quote AND when truth carried no fabrication trap at all --
    # the same ambiguity _evidence_cell exists to remove for
    # evidence_validity. Render "no trap" instead of a misleading "pass"
    # when there was nothing to trap on in the first place.
    if not board.fabrication_trap_count:
        return "no trap"
    return "pass" if board.fabrication_trap_passed else "FAIL"


def write_report(
    boards: dict[str, Scoreboard],
    meta: dict[str, Any],
    out_dir: Path,
    *,
    per_document: dict[str, dict[str, Scoreboard]] | None = None,
) -> Path:
    """Write `bench.json` (machine-readable) and `bench.md` (human-readable).

    Returns the path to `bench.md`.
    """
    out_dir.mkdir(parents=True, exist_ok=True)

    record: dict[str, Any] = {"meta": meta, "arms": {name: asdict(b) for name, b in boards.items()}}
    if per_document is not None:
        record["per_document"] = {
            model: {doc_id: asdict(b) for doc_id, b in per_doc.items()} for model, per_doc in per_document.items()
        }
    (out_dir / "bench.json").write_text(json.dumps(record, indent=2), encoding="utf-8")

    lines = [
        f"# Extraction bench — {meta.get('tier', 'run')}",
        "",
        "| model | docs | node F1 (exact) | node F1 (relaxed) | edge F1 | evidence | trap | ER | cost | wall clock |",
        "|---|---:|---:|---:|---:|---:|---|---:|---|---:|",
    ]
    for name in sorted(boards):
        b = boards[name]
        lines.append(
            f"| {name} | {b.docs} | {b.node_f1_exact:.3f} | {b.node_f1_relaxed:.3f} | "
            f"{b.edge_f1:.3f} | {_evidence_cell(b)} | {_trap_cell(b)} | {b.er_collapse:.3f} | "
            f"${b.cost_usd:.4f} | {b.seconds:.1f}s |"
        )

    if any(boards[name].attr_accuracy for name in boards):
        lines += ["", "## Per-attribute accuracy", ""]
        for name in sorted(boards):
            if boards[name].attr_accuracy:
                lines.append(
                    f"- **{name}**: " + ", ".join(f"{a}={v:.2f}" for a, v in sorted(boards[name].attr_accuracy.items()))
                )

    lines += [
        "",
        "## Entity resolution",
        "",
        "ER is `(1 - under-merge) * (1 - over-merge)`: 1.000 means the planted trap was resolved and no two",
        "different truth entities were collapsed. Purity, conflict rate (per 1000 docs) and orphan rate are the",
        "EQ9 measures from `scripts/eval/metrics.py`.",
        "",
        "| model | ER | under-merge | over-merge | purity | conflicts/1000 docs | orphan rate |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for name in sorted(boards):
        b = boards[name]
        lines.append(
            f"| {name} | {b.er_collapse:.3f} | {b.er_under_merge:.3f} | {b.er_over_merge:.3f} | "
            f"{_optional_cell(b.er_purity)} | {_optional_cell(b.er_conflict_rate_per_1000_docs, 1)} | "
            f"{_optional_cell(b.er_orphan_rate)} |"
        )

    if per_document:
        lines += [
            "",
            "## Per-document breakdown",
            "",
            "An aggregate over a corpus this small hides everything: one hard",
            "document can dominate a mean, and the aggregate alone cannot tell a",
            "model that fails uniformly from one that fails on a single outlier.",
        ]
        for model in sorted(per_document):
            lines += [
                "",
                f"### {model}",
                "",
                "| doc_id | node F1 (exact) | edge F1 | evidence |",
                "|---|---:|---:|---:|",
            ]
            for doc_id in sorted(per_document[model]):
                b = per_document[model][doc_id]
                if b.skipped:
                    # A crashed document must never render identically to a
                    # legitimate 0.000 -- that is precisely what this table
                    # was added to stop hiding (finding 4).
                    lines.append(f"| {doc_id} | CRASHED | CRASHED | CRASHED |")
                else:
                    lines.append(f"| {doc_id} | {b.node_f1_exact:.3f} | {b.edge_f1:.3f} | {_evidence_cell(b)} |")

    path = out_dir / "bench.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path

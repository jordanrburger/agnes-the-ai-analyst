from __future__ import annotations

import json
import random
import shutil
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from statistics import median
from typing import Any

import yaml

from scripts.eval.cases_gen import LOCK_SETTINGS
from scripts.eval.checks import judge_prompt_sha256
from scripts.eval.corpus_helpers.vocab import slugify
from scripts.eval.lock import Lock, write_lock
from scripts.eval.wide_company.cases import TIERS, select_cases
from scripts.eval.wide_company.collisions import plant_collisions, write_collisions
from scripts.eval.wide_company.documents import Rendered, entity_terms, render_documents, value_forms
from scripts.eval.wide_company.shapes import LIST_CAP, SHAPES
from scripts.eval.wide_company.world import SEED, Fact, World, build_world, write_truth

GENERATED = "generated"
DOCUMENTS_DIR = f"{GENERATED}/documents"
LOCK_NAME = "protocol.lock"
VERSION = "outfitters-wide-2"
ADVERSARIAL_VERSION = f"{VERSION}-adversarial"
EXTRACTION_TABLE_PARTS = {"max_rows": 50, "max_chars": 10000}
ANSWER_TIME_LIMIT_S = 900
TEST_B_THRESHOLDS = {"yes_gap": 0.15, "no_below": 0.20, "room_check": 0.70, "narrow_guard": 0.10}
SCORE_ESTIMATE = {"score_input_tokens": 2000, "score_output_tokens": 600}
ONTOLOGY_SAMPLE_SIZE = 200
LOCK_FILES = {
    "documents": DOCUMENTS_DIR,
    "document_index": f"{GENERATED}/documents.jsonl",
    "facts": f"{GENERATED}/facts.jsonl",
    "split": f"{GENERATED}/split.json",
    "truth": f"{GENERATED}/truth",
    "evidence": f"{GENERATED}/case_evidence.jsonl",
    "cases": "cases.yaml",
    "shapes": "shapes.yaml",
}


def _write_jsonl(path: Path, rows: Iterable[Mapping[str, Any]]) -> None:
    lines = "".join(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n" for row in rows)
    path.write_text(lines, encoding="utf-8")


def fact_fields(world: World, fact: Fact) -> dict[str, Any]:
    return {
        "id": fact.id,
        "relation": fact.relation,
        "subject": fact.subject,
        "subject_name": world.name(fact.subject),
        "object": fact.object or f"value:{slugify(str(fact.value))}",
        "audience": fact.audience,
        "period": fact.period,
        "valid_from": fact.valid_from,
        "qualifier": fact.qualifier,
        "value": fact.value,
        "value_forms": [] if fact.object else value_forms(fact),
        "subject_aliases": entity_terms(world, fact.subject),
        "object_aliases": entity_terms(world, fact.object) if fact.object else [],
        "qualifier_aliases": entity_terms(world, fact.qualifier) if fact.qualifier else [],
    }


def _fact_rows(world: World, documents: Sequence[Rendered]) -> list[dict[str, Any]]:
    stated: dict[str, dict[str, str]] = defaultdict(dict)
    for document in documents:
        for fact_id, surface in document.states.items():
            stated[fact_id][document.id] = surface
    rows = []
    for fact in sorted(world.facts.values(), key=lambda f: f.id):
        docs = sorted(stated[fact.id])
        if not docs:
            raise ValueError(f"fact {fact.id} is stated in no document")
        primary = docs[0]
        rows.append(fact_fields(world, fact) | {"object_name": stated[fact.id][primary], "doc": primary, "docs": docs})
    return rows


def build_split(documents: Sequence[Rendered], facts: Sequence[Mapping[str, Any]], seed: int) -> dict[str, Any]:
    ids = sorted(d.id for d in documents)
    rng = random.Random(f"wide-split:{seed}")
    rng.shuffle(ids)
    held = set(ids[len(ids) // 2 :])
    train_docs = [d for d in documents if d.id not in held]
    by_type: dict[str, list[str]] = defaultdict(list)
    for document in train_docs:
        by_type[document.doc_type].append(document.id)
    sample: list[str] = []
    for doc_type in sorted(by_type):
        share = max(1, round(ONTOLOGY_SAMPLE_SIZE * len(by_type[doc_type]) / len(train_docs)))
        sample += rng.sample(sorted(by_type[doc_type]), min(share, len(by_type[doc_type])))
    return {
        "seed": seed,
        "train": {
            "documents": sorted(d.id for d in train_docs),
            "facts": sorted(str(f["id"]) for f in facts if f["doc"] not in held),
        },
        "heldout": {"documents": sorted(held), "facts": sorted(str(f["id"]) for f in facts if f["doc"] in held)},
        "ontology_sample": sorted(sample),
    }


def _write_documents(out: Path, documents: Sequence[Rendered]) -> None:
    target = out / DOCUMENTS_DIR
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    for document in documents:
        (target / f"{document.id}.md").write_text(document.text, encoding="utf-8")
    _write_jsonl(out / LOCK_FILES["document_index"], (d.index_row(DOCUMENTS_DIR) for d in documents))


def _shapes_rows() -> list[dict[str, Any]]:
    return [{"shape": s.number, "name": s.name, "question_shape": s.description} for s in SHAPES.values()]


def _lock_settings(version: str) -> dict[str, Any]:
    thresholds = {k: v for k, v in LOCK_SETTINGS["thresholds"].items() if k != "test_bars"}
    return {
        **LOCK_SETTINGS,
        "version": version,
        "answer_time_limit_s": ANSWER_TIME_LIMIT_S,
        "thresholds": {**thresholds, "test_b": TEST_B_THRESHOLDS},
        "estimate": {**LOCK_SETTINGS["estimate"], **SCORE_ESTIMATE},
        "extraction_table_parts": EXTRACTION_TABLE_PARTS,
    }


def write_fixture(out: Path, seed: int = SEED, *, adversarial: bool = False) -> Lock:
    world = build_world(seed)
    collisions = plant_collisions(world, seed) if adversarial else []
    documents = render_documents(world)
    cases, evidence = select_cases(world, documents, seed)
    out.mkdir(parents=True, exist_ok=True)
    _write_documents(out, documents)
    if (out / LOCK_FILES["truth"]).exists():
        shutil.rmtree(out / LOCK_FILES["truth"])
    write_truth(world, out / LOCK_FILES["truth"])
    if adversarial:
        write_collisions(collisions, out / LOCK_FILES["truth"])
    facts = _fact_rows(world, documents)
    _write_jsonl(out / LOCK_FILES["facts"], facts)
    (out / LOCK_FILES["split"]).write_text(
        json.dumps(build_split(documents, facts, seed), indent=2) + "\n", encoding="utf-8"
    )
    _write_jsonl(out / LOCK_FILES["evidence"], (e.to_row() for e in evidence))
    (out / LOCK_FILES["cases"]).write_text(
        yaml.safe_dump(cases, sort_keys=False, allow_unicode=True, width=120), encoding="utf-8"
    )
    (out / LOCK_FILES["shapes"]).write_text(
        yaml.safe_dump(_shapes_rows(), sort_keys=False, width=120), encoding="utf-8"
    )
    spec: dict[str, Any] = {"protocol": "company-brain-change-check", "seed": seed, "repo_commit": None}
    base = ADVERSARIAL_VERSION if adversarial else VERSION
    version = base if seed == SEED else f"{base}-seed{seed}"
    spec |= _lock_settings(version) | {"judge_prompt_sha256": judge_prompt_sha256()}
    spec["tiers"] = {name: list(bounds) for name, bounds in TIERS.items()}
    spec["list_cap"] = LIST_CAP
    spec["files"] = {name: {"path": path} for name, path in LOCK_FILES.items()}
    return write_lock(spec, out / LOCK_NAME)


def summarize(
    documents: Sequence[Mapping[str, Any]], lengths: Sequence[int], cases: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    return {
        "documents": len(documents),
        "median_chars": median(lengths),
        "by_type": dict(sorted(Counter(str(d["doc_type"]) for d in documents).items())),
        "by_audience": dict(sorted(Counter(str(d["audience"]) for d in documents).items())),
        "drafts": sum(d["status"] == "draft" for d in documents),
        "cases": len(cases),
        "cases_by_tier": dict(Counter(str(c["tier"]) for c in cases)),
        "cases_covered_by_slice_1": sum(bool(c["covered_by_slice_1"]) for c in cases),
        "cases_where_asker_sees_less": sum("company_answer" in c for c in cases),
    }

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

ONTOLOGY_FILE = Path(__file__).with_suffix(".ontology.yaml")
SWITCH = "ontology_query_map"
ENTITIES_EN = ["payments", "checkout", "search", "billing", "inventory", "shipping", "catalog", "reporting"]
ENTITIES_CS = ["platby", "objednávky", "sklad", "fakturace", "katalog", "reporty"]
CZECH_TYPES = ("service", "runbook", "incident")
CZECH_NAMES = frozenset(
    {
        "služba",
        "komponenta",
        "aplikace",
        "systém",
        "postup",
        "příručka",
        "výpadek",
        "porucha",
        "rozhodnutí",
        "usnesení",
        "tým",
        "skupina",
    }
)
INFLECTED = {
    "služba": "službě",
    "komponenta": "komponentě",
    "aplikace": "aplikaci",
    "systém": "systému",
    "postup": "postupu",
    "příručka": "příručce",
    "výpadek": "výpadku",
    "porucha": "poruše",
}
EN_TEXT = "# {entity} {name}\n\nThis page covers the {entity} {name}. It was last reviewed by the owners in the second quarter.\n"
CS_TEXT = "# {entity} {name}\n\nTato stránka popisuje {name} {entity}. Naposledy ji zkontrolovali vlastníci ve druhém čtvrtletí.\n"
ENUMERATE_K = 20


@dataclass(frozen=True)
class Doc:
    filename: str
    type: str
    entity: str
    name: str
    language: str
    text: str


@dataclass(frozen=True)
class Question:
    category: str
    text: str
    gold: frozenset[str]
    k: int = 10


def load_names() -> dict[str, dict[str, list[str]]]:
    document = yaml.safe_load(ONTOLOGY_FILE.read_text())
    names: dict[str, dict[str, list[str]]] = {}
    for type_name, spec in document["node_types"].items():
        synonyms = spec.get("synonyms") or []
        english = [type_name] + [s for s in synonyms if s not in CZECH_NAMES]
        czech = [s for s in synonyms if s in CZECH_NAMES]
        names[type_name] = {"en": english, "cs": czech}
    return names


def build_docs(names: dict[str, dict[str, list[str]]]) -> list[Doc]:
    docs: list[Doc] = []
    for type_index, (type_name, by_language) in enumerate(names.items()):
        for entity_index, entity in enumerate(ENTITIES_EN):
            name = by_language["en"][entity_index % len(by_language["en"])]
            docs.append(
                Doc(
                    f"d{len(docs):03d}.md",
                    type_name,
                    entity,
                    name,
                    "en",
                    EN_TEXT.format(entity=entity.capitalize(), name=name),
                )
            )
        if type_name in CZECH_TYPES:
            for entity_index, entity in enumerate(ENTITIES_CS):
                name = by_language["cs"][(entity_index + type_index) % len(by_language["cs"])]
                docs.append(
                    Doc(
                        f"d{len(docs):03d}.md",
                        type_name,
                        entity,
                        name,
                        "cs",
                        CS_TEXT.format(entity=entity.capitalize(), name=name),
                    )
                )
    return docs


def build_questions(docs: list[Doc], names: dict[str, dict[str, list[str]]]) -> list[Question]:
    questions: list[Question] = []
    for position, doc in enumerate(docs):
        pool = names[doc.type][doc.language]
        other = next(n for n in pool[position % len(pool) :] + pool if n != doc.name)
        gold = frozenset({doc.filename})
        prefix = "" if doc.language == "en" else "cs-"
        questions.append(Question(f"{prefix}exact", f"{doc.name} {doc.entity}", gold))
        questions.append(Question(f"{prefix}synonym", f"{other} {doc.entity}", gold))
        if doc.language == "en" and doc.name != doc.type:
            questions.append(Question("canonical", f"{doc.type} {doc.entity}", gold))
        if doc.language == "cs" and doc.name in INFLECTED:
            questions.append(Question("cs-inflected", f"{INFLECTED[doc.name]} {doc.entity}", gold))
    for type_name in names:
        gold = frozenset(d.filename for d in docs if d.type == type_name and d.language == "en")
        questions.append(Question("enumerate", f"every {type_name}", gold, ENUMERATE_K))
    return questions


def reciprocal_rank(found: list[str], gold: frozenset[str], k: int) -> float:
    for rank, name in enumerate(found[:k], start=1):
        if name in gold:
            return 1.0 / rank
    return 0.0


def score(question: Question, found: list[str]) -> dict[str, float]:
    window = found[: question.k]
    hits = len(question.gold & set(window))
    return {
        "hit@1": float(bool(found[:1]) and found[0] in question.gold),
        "hit@10": float(bool(question.gold & set(found[:10]))),
        "mrr": reciprocal_rank(found, question.gold, question.k),
        "recall": hits / len(question.gold),
    }


def summarize(rows: list[tuple[Question, dict[str, float]]]) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    for category in sorted({q.category for q, _ in rows}):
        scored = [s for q, s in rows if q.category == category]
        out[category] = {key: sum(s[key] for s in scored) / len(scored) for key in scored[0]}
        out[category]["n"] = float(len(scored))
    return out


def agnes(*args: str) -> str:
    result = subprocess.run(["agnes", *args], capture_output=True, text=True)
    if result.returncode != 0:
        raise SystemExit(f"agnes {' '.join(args)} failed: {result.stderr.strip() or result.stdout.strip()}")
    return result.stdout


def set_switch(enabled: bool) -> None:
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as handle:
        handle.write(f"features:\n  {SWITCH}: {'true' if enabled else 'false'}\n")
    agnes("admin", "config", "apply", handle.name)
    os.unlink(handle.name)


def import_ontology() -> None:
    from cli.client import api_post

    created = api_post("/api/admin/ontology/drafts", json={"name": "ontology_map_eval"})
    created.raise_for_status()
    draft_id = created.json()["id"]
    imported = api_post(
        f"/api/admin/ontology/drafts/{draft_id}/import", json={"text": ONTOLOGY_FILE.read_text()}, timeout=60
    )
    imported.raise_for_status()
    saved = api_post(f"/api/admin/ontology/drafts/{draft_id}/save", json={}, timeout=60)
    saved.raise_for_status()


def upload_corpus(docs: list[Doc], directory: Path) -> str:
    from cli.client import api_get_json

    created = json.loads(agnes("collections", "create", "--name", f"ontology-map-eval-{int(time.time())}", "--json"))
    collection_id = created["id"]
    for doc in docs:
        (directory / doc.filename).write_text(doc.text)
    paths = [str(directory / doc.filename) for doc in docs]
    for start in range(0, len(paths), 20):
        agnes("collections", "upload", collection_id, *paths[start : start + 20])
    deadline = time.monotonic() + 3600
    while time.monotonic() < deadline:
        files = api_get_json(f"/api/collections/{collection_id}/files", limit=500).get("files", [])
        statuses = {f["processing_status"] for f in files}
        if statuses & {"failed", "rejected"}:
            raise SystemExit(f"ingest failed for part of the corpus: {sorted(statuses)}")
        if len(files) >= len(docs) and statuses <= {"indexed"}:
            return collection_id
        time.sleep(15)
    raise SystemExit("the corpus was not indexed within an hour")


def search(collection_id: str, question: Question) -> tuple[list[str], list[str]]:
    from cli.client import api_get_json

    body = api_get_json("/api/collections/search", q=question.text, k=question.k, corpus_id=collection_id)
    return [r["filename"] for r in body.get("results", [])], list(body.get("ontology_terms") or [])


def run_arm(
    collection_id: str, questions: list[Question]
) -> tuple[list[tuple[Question, dict[str, float]]], float, list[str]]:
    rows: list[tuple[Question, dict[str, float]]] = []
    expanded = 0
    misses: list[str] = []
    for question in questions:
        found, terms = search(collection_id, question)
        expanded += bool(terms)
        metrics = score(question, found)
        rows.append((question, metrics))
        if question.category == "synonym" and not metrics["hit@10"]:
            misses.append(question.text)
    return rows, expanded / len(questions), misses


def render(results: dict[str, Any], docs: int, questions: int) -> str:
    arms = list(results)
    categories = sorted({c for arm in arms for c in results[arm]["summary"]})
    lines = [
        "# Ontology query map: measurement",
        "",
        f"Documents: {docs}. Questions: {questions}. Search: Collections, one collection, `k` 10 (enumerate: {ENUMERATE_K}).",
        "",
        "| Category | n | " + " | ".join(f"{a} hit@1 | {a} hit@10 | {a} MRR | {a} recall" for a in arms) + " |",
        "|---|---|" + "|".join("---|---|---|---|" for _ in arms),
    ]
    for category in categories:
        first = results[arms[0]]["summary"][category]
        cells = []
        for arm in arms:
            s = results[arm]["summary"][category]
            cells += [f"{s['hit@1']:.2f}", f"{s['hit@10']:.2f}", f"{s['mrr']:.2f}", f"{s['recall']:.2f}"]
        lines.append(f"| {category} | {int(first['n'])} | " + " | ".join(cells) + " |")
    lines.append("")
    for arm in arms:
        lines.append(f"* `{arm}`: searches with ontology terms in the answer: {results[arm]['expanded']:.0%}.")
        if results[arm]["misses"]:
            lines.append(
                f"* `{arm}`: synonym questions without the gold document in the top 10: {', '.join(results[arm]['misses'][:12])}."
            )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Measure the ontology query map against plain search on one instance.")
    parser.add_argument("--profile", help="agnes CLI profile of the instance (default: the active profile)")
    parser.add_argument("--import-ontology", action="store_true", help="save the measurement ontology first (run once)")
    parser.add_argument("--collection", help="reuse an indexed collection created by an earlier run")
    parser.add_argument("--out", default="ontology_map_eval.md")
    parser.add_argument("--dry-run", action="store_true", help="print the corpus and question counts and exit")
    args = parser.parse_args()

    names = load_names()
    docs = build_docs(names)
    questions = build_questions(docs, names)
    if args.dry_run:
        for category in sorted({q.category for q in questions}):
            print(category, sum(q.category == category for q in questions))
        print("documents", len(docs))
        return
    if args.profile:
        os.environ["AGNES_PROFILE"] = args.profile
    if args.import_ontology:
        import_ontology()
    with tempfile.TemporaryDirectory() as directory:
        collection_id = args.collection or upload_corpus(docs, Path(directory))
    results: dict[str, Any] = {}
    for arm, enabled in (("off", False), ("on", True)):
        set_switch(enabled)
        time.sleep(2)
        rows, expanded, misses = run_arm(collection_id, questions)
        results[arm] = {"summary": summarize(rows), "expanded": expanded, "misses": misses}
    Path(args.out).write_text(render(results, len(docs), len(questions)))
    print(f"collection {collection_id}; report {args.out}")
    sys.stdout.write(Path(args.out).read_text())


if __name__ == "__main__":
    main()

from __future__ import annotations

import argparse
import json
import os
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import yaml

ONTOLOGY_FILE = Path(__file__).with_suffix(".ontology.yaml")
SWITCH = "ontology_query_map"
ENTITIES = {
    "en": ["payments", "checkout", "search", "billing", "inventory", "shipping", "catalog", "reporting"],
    "cs": ["platby", "objednávky", "sklad", "fakturace", "katalog", "reporty"],
}
CZECH_TYPES = ("service", "runbook", "incident")
CZECH_NAMES = frozenset({"služba", "komponenta", "aplikace", "systém", "postup", "příručka", "výpadek", "porucha"})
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
TEXT = {
    "en": "# {entity} {name}\n\nThis page covers the {entity} {name}. It was last reviewed by the owners in the second quarter.\n",
    "cs": "# {entity} {name}\n\nTato stránka popisuje {name} {entity}. Naposledy ji zkontrolovali vlastníci ve druhém čtvrtletí.\n",
}
PLACES = ["frankfurt", "dublin", "oregon", "tokyo", "sydney"]
TEXT |= {
    "specific": "# {name} in {entity}\n\nOne {name} concerned the {entity} region.\n",
    "digest": "# {name} digest\n\nThe digest counts each {name}.\n",
}
METRICS = ("hit@1", "mrr", "recall")
SEARCH_K = 10
ENUMERATE_K = 20
CACHE_SECONDS = 11
FILE_PAGE = 200
INDEX_TIMEOUT_S = 3600


@dataclass(frozen=True)
class Doc:
    filename: str
    type: str
    entity: str
    name: str
    language: str


@dataclass(frozen=True)
class Question:
    category: str
    text: str
    gold: frozenset[str]
    k: int = SEARCH_K


def load_names() -> dict[str, dict[str, list[str]]]:
    document = yaml.safe_load(ONTOLOGY_FILE.read_text())
    names: dict[str, dict[str, list[str]]] = {}
    for type_name, spec in document["node_types"].items():
        synonyms = spec.get("synonyms") or []
        names[type_name] = {
            "en": [type_name] + [s for s in synonyms if s not in CZECH_NAMES],
            "cs": [s for s in synonyms if s in CZECH_NAMES],
        }
    return names


def build_docs(names: dict[str, dict[str, list[str]]]) -> list[Doc]:
    docs: list[Doc] = []
    for type_index, (type_name, by_language) in enumerate(names.items()):
        for language, entities in ENTITIES.items():
            if language == "cs" and type_name not in CZECH_TYPES:
                continue
            pool = by_language[language]
            for entity_index, entity in enumerate(entities):
                name = pool[(entity_index + type_index) % len(pool)]
                docs.append(Doc(f"d{len(docs):03d}.md", type_name, entity, name, language))
    for place, (type_name, by_language) in zip(PLACES, names.items()):
        own, *others = by_language["en"]
        docs.append(Doc(f"d{len(docs):03d}.md", type_name, place, own, "specific"))
        docs.append(Doc(f"d{len(docs):03d}.md", type_name, "", ", ".join(others), "digest"))
    return docs


def render_doc(doc: Doc) -> str:
    return TEXT[doc.language].format(entity=doc.entity.capitalize(), name=doc.name)


def build_questions(docs: list[Doc], names: dict[str, dict[str, list[str]]]) -> list[Question]:
    questions: list[Question] = []
    for position, doc in enumerate(docs):
        if doc.language == "specific":
            questions.append(
                Question("specific", f"{names[doc.type]['en'][1]} {doc.entity}", frozenset({doc.filename}))
            )
        if doc.language not in ENTITIES:
            continue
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
    for type_name, by_language in names.items():
        gold = frozenset(d.filename for d in docs if d.type == type_name and d.language == "en")
        for category, text in (
            ("enumerate", f"every {type_name}"),
            ("enumerate-all", f"all {type_name}"),
            ("how-many", f"how many {type_name}"),
            ("plural", f"all {type_name}s"),
        ):
            questions.append(Question(category, text, gold, ENUMERATE_K))
        if type_name in CZECH_TYPES:
            czech = frozenset(d.filename for d in docs if d.type == type_name and d.language == "cs")
            for text in (f"všechny {by_language['cs'][0]}", f"kolik {by_language['cs'][0]}"):
                questions.append(Question("cs-enumerate", text, czech, ENUMERATE_K))
    return questions


def score(question: Question, found: list[str]) -> dict[str, float]:
    window = found[: question.k]
    return {
        "hit@1": float(bool(window) and window[0] in question.gold),
        "mrr": next((1.0 / rank for rank, name in enumerate(window, 1) if name in question.gold), 0.0),
        "recall": len(question.gold & set(window)) / len(question.gold),
    }


def summarize(rows: list[tuple[Question, dict[str, float]]]) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    for category in sorted({q.category for q, _ in rows}):
        scored = [s for q, s in rows if q.category == category]
        out[category] = {metric: sum(s[metric] for s in scored) / len(scored) for metric in METRICS}
        out[category]["n"] = float(len(scored))
    return out


def agnes(*args: str) -> str:
    result = subprocess.run(["agnes", *args], capture_output=True, text=True)
    if result.returncode != 0:
        raise SystemExit(f"agnes {' '.join(args)} failed: {result.stderr.strip() or result.stdout.strip()}")
    return result.stdout


def set_switch(enabled: bool) -> None:
    with tempfile.NamedTemporaryFile("w", suffix=".yaml") as handle:
        handle.write(f"features:\n  {SWITCH}: {'true' if enabled else 'false'}\n")
        handle.flush()
        agnes("admin", "config", "apply", handle.name)


def import_ontology() -> None:
    from cli.client import api_delete, api_post

    created = api_post("/api/admin/ontology/drafts", json={"name": "ontology_map_eval"})
    created.raise_for_status()
    draft = f"/api/admin/ontology/drafts/{created.json()['id']}"
    try:
        api_post(f"{draft}/import", json={"text": ONTOLOGY_FILE.read_text()}, timeout=60).raise_for_status()
        api_post(f"{draft}/save", json={}, timeout=60).raise_for_status()
    finally:
        api_delete(draft)
    time.sleep(CACHE_SECONDS)


def collection_files(collection_id: str) -> list[dict]:
    from cli.v2_client import api_get_json

    rows: list[dict] = []
    while True:
        page = api_get_json(f"/api/collections/{collection_id}/files", limit=FILE_PAGE, offset=len(rows))
        rows += page["files"]
        if not page["files"] or len(rows) >= int(page.get("total") or 0):
            return rows


def upload_corpus(docs: list[Doc]) -> str:
    created = json.loads(agnes("collections", "create", "--name", f"ontology-map-eval-{int(time.time())}", "--json"))
    collection_id = created["id"]
    with tempfile.TemporaryDirectory() as directory:
        paths = []
        for doc in docs:
            path = Path(directory) / doc.filename
            path.write_text(render_doc(doc))
            paths.append(str(path))
        for start in range(0, len(paths), 20):
            agnes("collections", "upload", collection_id, *paths[start : start + 20])
    deadline = time.monotonic() + INDEX_TIMEOUT_S
    while time.monotonic() < deadline:
        statuses = [f["processing_status"] for f in collection_files(collection_id)]
        if {"failed", "rejected"} & set(statuses):
            raise SystemExit(f"ingest failed for part of the corpus: {sorted(set(statuses))}")
        if len(statuses) >= len(docs) and set(statuses) == {"indexed"}:
            return collection_id
        time.sleep(5)
    raise SystemExit("the corpus was not indexed within an hour")


def run_arm(collection_id: str, questions: list[Question]) -> tuple[list[tuple[Question, dict[str, float]]], float]:
    from cli.v2_client import api_get_json

    rows: list[tuple[Question, dict[str, float]]] = []
    expanded = 0
    for question in questions:
        body = api_get_json("/api/collections/search", q=question.text, k=question.k, corpus_id=collection_id)
        expanded += bool(body.get("ontology_terms"))
        rows.append((question, score(question, [r["filename"] for r in body.get("results", [])])))
    return rows, expanded / len(questions)


def render(results: dict[str, dict], docs: int, questions: int) -> str:
    arms = list(results)
    header = " | ".join(f"{arm} {metric}" for arm in arms for metric in METRICS)
    lines = [
        "# Ontology query map: measurement",
        "",
        f"Documents: {docs}. Questions: {questions}. One collection. `k` {SEARCH_K}, enumerate {ENUMERATE_K}.",
        "Every English entity word appears in five documents, so a question finds its document in the top 10 "
        "through the entity word alone; the signal is the rank (hit@1, mrr), and the enumerate recall.",
        "",
        f"| Category | n | {header} |",
        "|---|---|" + "---|" * (len(arms) * len(METRICS)),
    ]
    for category, first in results[arms[0]]["summary"].items():
        cells = [f"{results[arm]['summary'][category][metric]:.2f}" for arm in arms for metric in METRICS]
        lines.append(f"| {category} | {int(first['n'])} | " + " | ".join(cells) + " |")
    lines.append("")
    for arm in arms:
        lines.append(f"* `{arm}`: searches that listed ontology terms: {results[arm]['expanded']:.0%}.")
    expected = results.get("off", {}).get("expanded", 0) == 0 and results.get("on", {}).get("expanded", 1) > 0
    if not expected:
        lines.append("* WARNING: expected no ontology terms with the switch off and some with it on.")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Measure Collections search with the ontology query map off and on over a synthetic corpus. "
            f"Leaves the {SWITCH} switch ON when it ends."
        )
    )
    parser.add_argument("--profile", help="agnes CLI profile of the instance (default: the active profile)")
    parser.add_argument(
        "--import-ontology",
        action="store_true",
        help=f"save the measurement ontology first, then wait {CACHE_SECONDS} s",
    )
    parser.add_argument("--collection", help="reuse an indexed collection created by an earlier run")
    parser.add_argument("--out", default="ontology_map_eval.md")
    parser.add_argument("--dry-run", action="store_true", help="print the document and question counts and exit")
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
    collection_id = args.collection or upload_corpus(docs)
    results: dict[str, dict] = {}
    for arm, enabled in (("off", False), ("on", True)):
        set_switch(enabled)
        rows, expanded = run_arm(collection_id, questions)
        results[arm] = {"summary": summarize(rows), "expanded": expanded}
    report = render(results, len(docs), len(questions))
    Path(args.out).write_text(report)
    print(f"collection {collection_id}; report {args.out}\n{report}")


if __name__ == "__main__":
    main()

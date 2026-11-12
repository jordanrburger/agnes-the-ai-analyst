from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from collections.abc import Mapping
from pathlib import Path
from statistics import median
from typing import Any

import yaml

from scripts.eval.corpus_gen import load_company, load_jsonl
from scripts.eval.lock import Lock, LockMismatch, load_lock, verify_lock
from scripts.eval.wide_company.cases import QUOTA, TIERS, all_audiences, readable_by
from scripts.eval.wide_company.documents import MONEY_RELATIONS, entity_terms, period_forms, term_pattern, value_forms
from scripts.eval.wide_company.generate import fact_fields, summarize
from scripts.eval.wide_company.shapes import LIST_CAP, SHAPES, SLICE_1_SHAPES
from scripts.eval.wide_company.world import EVERYONE, Fact, View, World, load_truth

EXPECTED_DOCUMENTS = 5000
MEDIAN_RANGE = (1700, 2300)
EXPECTED_CASES = {tier: len(shapes) for tier, shapes in QUOTA.items()}
ONTOLOGY_SAMPLE_RANGE = (180, 220)


class WideCompanyProblem(RuntimeError):
    pass


def _patterns(world: World, fact: Fact) -> list[re.Pattern[str]]:
    groups = [entity_terms(world, fact.subject)]
    if fact.qualifier:
        groups.append(entity_terms(world, fact.qualifier))
    groups.append(entity_terms(world, fact.object) if fact.object else value_forms(fact))
    return [term_pattern(group) for group in groups]


def stated_in(world: World, fact: Fact, text: str) -> bool:
    patterns = _patterns(world, fact)
    if fact.period and not term_pattern(period_forms(fact.period)).search(text):
        return False
    return any(all(p.search(line) for p in patterns) for line in text.splitlines())


def _row_problems(world: World, fact: Fact, row: Mapping[str, Any], texts: Mapping[str, str]) -> list[str]:
    problems = [
        f"facts.jsonl has {key}={row.get(key)!r} for {fact.id}, the truth tables say {expected!r}"
        for key, expected in fact_fields(world, fact).items()
        if row.get(key) != expected
    ]
    docs = list(row["docs"])
    if docs != sorted(set(docs)) or not docs or row["doc"] != docs[0]:
        problems.append(f"facts.jsonl has the wrong document list for {fact.id}")
    surfaces = entity_terms(world, fact.object) if fact.object else value_forms(fact)
    if row["object_name"] not in surfaces:
        problems.append(f"facts.jsonl names {row['object_name']!r} for {fact.id}, which isn't one of its written forms")
    elif str(row["object_name"]).casefold() not in texts.get(str(row["doc"]), "").casefold():
        problems.append(f"{row['doc']} does not contain {row['object_name']!r} for {fact.id}")
    return problems


def _statements(
    world: World, fact_rows: list[dict[str, Any]], texts: Mapping[str, str], audiences: Mapping[str, str]
) -> tuple[dict[str, set[str]], list[str]]:
    verified: dict[str, set[str]] = defaultdict(set)
    problems: list[str] = []
    repeated = [fact_id for fact_id, count in Counter(str(row["id"]) for row in fact_rows).items() if count > 1]
    problems += [f"facts.jsonl repeats {fact_id}" for fact_id in repeated]
    for row in fact_rows:
        fact = world.facts.get(str(row["id"]))
        if fact is None:
            problems.append(f"facts.jsonl names {row['id']}, which the truth tables lack")
            continue
        problems += _row_problems(world, fact, row, texts)
        for doc_id in row["docs"]:
            if doc_id not in texts:
                problems.append(f"{fact.id} names the missing document {doc_id}")
            elif fact.audience not in (audiences[doc_id], EVERYONE):
                problems.append(
                    f"{doc_id} is for {audiences[doc_id]} but states {fact.id}, which is for {fact.audience}"
                )
            elif stated_in(world, fact, texts[doc_id]):
                verified[fact.id].add(doc_id)
            else:
                problems.append(f"{doc_id} does not state {fact.id}")
    for fact_id in world.facts:
        if fact_id not in verified:
            problems.append(f"no document states {fact_id}")
    return verified, problems


def _case_problems(
    case: Mapping[str, Any],
    evidence: Mapping[str, Any],
    world: World,
    verified: Mapping[str, set[str]],
    statuses: Mapping[str, str],
    audiences: Mapping[str, str],
) -> list[str]:
    case_id = str(case["id"])
    problems: list[str] = []
    users = {u["email"]: u for u in load_company()["users"]}
    readable = readable_by(users[case["asker"]])
    shape = SHAPES[int(case["shape"])]
    result = shape.compute(View(world, readable), list(case["params"]))
    if result is None:
        return [f"{case_id}: the truth tables cannot answer it"]
    if result.answer != case["answer"]:
        problems.append(f"{case_id}: the truth tables say {result.answer}, the case says {case['answer']}")
    if result.question != case["question"]:
        problems.append(f"{case_id}: its parameters ask {result.question!r}, the case asks {case['question']!r}")
    company = shape.compute(View(world, all_audiences()), list(case["params"]))
    expected_company = company.answer if company and company.answer != result.answer else None
    if case.get("company_answer") != expected_company:
        problems.append(
            f"{case_id}: company_answer is {case.get('company_answer')}, the truth tables say {expected_company}"
        )
    required = sorted(f.id for f in result.facts)
    if required != sorted(evidence["required_facts"]):
        problems.append(f"{case_id}: its evidence lists different facts from the truth tables")
    sources = set(evidence["source_docs"])
    if len(sources) != case["documents_needed"]:
        problems.append(f"{case_id}: documents_needed is {case['documents_needed']} with {len(sources)} sources")
    low, high = TIERS[str(case["tier"])]
    if not low <= len(sources) <= high:
        problems.append(f"{case_id}: {len(sources)} documents is outside the {case['tier']} tier")
    for doc_id in sorted(sources):
        if statuses.get(doc_id) != "final":
            problems.append(f"{case_id}: source {doc_id} is not a final document")
        elif audiences[doc_id] not in readable:
            problems.append(f"{case_id}: {case['asker']} cannot read source {doc_id}")
    unstated = [fact_id for fact_id in required if not verified.get(fact_id, set()) & sources]
    if unstated:
        problems.append(f"{case_id}: {len(unstated)} facts are not stated in its sources, such as {unstated[0]}")
    named = case["answer"].get("fields", {}).get("document")
    if named and str(named).removesuffix(".md") not in statuses:
        problems.append(f"{case_id}: the answer names the missing document {named}")
    items = case["answer"].get("items")
    if items is not None and len(items) > LIST_CAP:
        problems.append(f"{case_id}: a list of {len(items)} is over the cap of {LIST_CAP}")
    if bool(case["covered_by_slice_1"]) != (int(case["shape"]) in SLICE_1_SHAPES):
        problems.append(f"{case_id}: its slice 1 label is wrong")
    return problems


def _mess_counts(world: World, documents: list[dict[str, Any]], fact_rows: list[dict[str, Any]]) -> dict[str, int]:
    money: Counter[str] = Counter()
    for row in fact_rows:
        if row["relation"] in MONEY_RELATIONS:
            name = str(row["object_name"])
            money[
                "k"
                if name.endswith("k")
                else "M"
                if name.endswith("M")
                else "million"
                if "million" in name
                else "plain"
            ] += 1
    return {
        "renamed_suppliers": sum(bool(e.former) for e in world.entities.values()),
        "drafts": sum(d["status"] == "draft" for d in documents),
        "amendments": sum(d["doc_type"] == "contract_amendment" for d in documents),
        "price_lists_with_tables": sum(d["doc_type"] == "price_list" for d in documents),
        "facts_in_more_than_one_document": sum(len(row["docs"]) > 1 for row in fact_rows),
        "superseded_values": sum(
            count - 1
            for count in Counter(
                (f.relation, f.subject, f.qualifier, f.period)
                for f in world.facts.values()
                if f.relation in ("tier", "yearly_cost")
            ).values()
        ),
        "money_formats": len(money),
        "facts_needing_a_period": sum(f.period is not None for f in world.facts.values()),
    }


def run_checks(lock: Lock) -> dict[str, Any]:
    problems: list[str] = []
    try:
        verify_lock(lock)
    except LockMismatch as exc:
        raise WideCompanyProblem(f"{exc}; rebuild with `python -m scripts.eval.wide_company generate`") from exc
    root = lock.path.parent
    documents = load_jsonl(lock.file("document_index"))
    texts = {str(d["id"]): (root / str(d["path"])).read_text(encoding="utf-8") for d in documents}
    fact_rows = load_jsonl(lock.file("facts"))
    cases = yaml.safe_load(lock.file("cases").read_text(encoding="utf-8"))
    evidence = {str(row["case_id"]): row for row in load_jsonl(lock.file("evidence"))}
    split = json.loads(lock.file("split").read_text(encoding="utf-8"))
    world = load_truth(lock.file("truth"), int(lock.raw["seed"]))
    audiences = {str(d["id"]): str(d["audience"]) for d in documents}
    statuses = {str(d["id"]): str(d["status"]) for d in documents}

    if len(documents) != EXPECTED_DOCUMENTS:
        problems.append(f"{len(documents)} documents, expected {EXPECTED_DOCUMENTS}")
    lengths = [len(t) for t in texts.values()]
    if not MEDIAN_RANGE[0] <= median(lengths) <= MEDIAN_RANGE[1]:
        problems.append(f"the median document is {median(lengths)} characters, outside {MEDIAN_RANGE}")
    tiers = Counter(str(c["tier"]) for c in cases)
    if dict(tiers) != EXPECTED_CASES:
        problems.append(f"the tiers hold {dict(tiers)}, expected {EXPECTED_CASES}")
    shapes = {int(c["shape"]) for c in cases}
    if shapes != set(SHAPES):
        problems.append(f"shapes {sorted(set(SHAPES) - shapes)} have no case")
    if len({str(c["id"]) for c in cases}) != len(cases):
        problems.append("case ids repeat")
    sample = set(split["ontology_sample"])
    if sample - set(split["train"]["documents"]):
        problems.append("the ontology sample holds held-out documents")
    if not ONTOLOGY_SAMPLE_RANGE[0] <= len(sample) <= ONTOLOGY_SAMPLE_RANGE[1]:
        problems.append(f"the ontology sample has {len(sample)} documents")

    verified, statement_problems = _statements(world, fact_rows, texts, audiences)
    problems += statement_problems
    for case in cases:
        proof = evidence.get(str(case["id"]))
        if proof is None:
            problems.append(f"{case['id']}: no evidence row")
            continue
        problems += _case_problems(case, proof, world, verified, statuses, audiences)
    mess = _mess_counts(world, documents, fact_rows)
    empty = sorted(name for name, count in mess.items() if not count)
    if empty:
        problems.append(f"the company is missing this mess: {', '.join(empty)}")
    if problems:
        raise WideCompanyProblem(f"{len(problems)} problems, first ones:\n" + "\n".join(problems[:20]))
    return {"facts_checked": len(fact_rows), "mess": mess, **summarize(documents, lengths, cases)}


def check_lock(path: Path) -> dict[str, Any]:
    return run_checks(load_lock(path))

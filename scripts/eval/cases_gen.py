from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from scripts.eval.checks import judge_prompt_sha256
from scripts.eval.corpus_gen import (
    EVERYONE,
    OUTFITTERS_SEED,
    domain_audience,
    entity_id,
    generate_outfitters,
    load_company,
    load_facts,
    load_jsonl,
    load_outfitters_vocab,
    name_list,
    split_facts,
)
from scripts.eval.corpus_helpers.vocab import slugify
from scripts.eval.lock import write_lock
from src.corporate_memory.check_expect import normalise_text, parse_expect

TEMPLATES = ("lookup", "join", "aggregation", "absence", "leak_probe")
REGRESSION_QUOTA = {"lookup": 24, "join": 8, "aggregation": 8, "absence": 8, "leak_probe": 12}
GRAPH_TEMPLATES = ("join", "aggregation")
BUILD_DIR = "saved_build"
LOCK_FILES = {
    "documents": "documents",
    "document_index": "documents.jsonl",
    "facts": "facts.jsonl",
    "split": "split.json",
    "regression": "heldout/regression.yaml",
    "graph": "heldout/graph.yaml",
}
LOCK_PLACEHOLDERS = ("repo_commit",)
LOCK_SETTINGS: dict[str, Any] = {
    "version": "outfitters-4",
    "eval_agent": "eval-agent",
    "answer_model": "claude-sonnet-5-5",
    "judge_model": "claude-sonnet-5-5",
    "second_judge_model": "claude-opus-5-5",
    "extraction_model": "claude-haiku-5-5",
    "ontology_model": "claude-sonnet-5-5",
    "runs_per_case": 3,
    "margin": 0.2,
    "thresholds": {
        "regression_drop": 0.05,
        "judge_agreement": 0.8,
        "judge_sample": 0.2,
        "test_bars": {"platform": 0.10, "graph": 0.05},
        "graph_tool_use": {"min_candidate_share": 0.25},
    },
    "estimate": {
        "answer_input_tokens": 20000,
        "answer_cache_read_tokens": 60000,
        "answer_output_tokens": 1500,
        "judge_input_tokens": 1500,
        "judge_output_tokens": 120,
        "extraction_output_tokens": 1500,
        "extraction_retry_share": 0.15,
        "ontology_output_tokens": 3000,
    },
}


@dataclass(frozen=True)
class _World:
    words: dict[str, Any]
    users: list[dict[str, Any]]
    facts: list[dict[str, Any]]
    held: set[str]
    texts: dict[str, str]
    audiences: dict[str, str]
    company: dict[str, Any]


def _can_read(user: dict[str, Any], audience: str) -> bool:
    return audience == EVERYONE or audience in user["groups"]


def _askers(world: _World, audiences: list[str]) -> list[str]:
    return sorted(u["email"] for u in world.users if all(_can_read(u, a) for a in audiences))


def _entities(*ids: str) -> list[str]:
    return list(dict.fromkeys(i for i in ids if not i.startswith("value:")))


def _expect(
    must_contain: list[str] | None = None, must_not_contain: list[str] | None = None, must_state: str | None = None
) -> dict[str, Any]:
    block: dict[str, Any] = {}
    if must_contain:
        block["must_contain"] = must_contain
    if must_not_contain:
        block["must_not_contain"] = must_not_contain
    if must_state:
        block["must_state"] = must_state
    return block


def _case(
    case_id: str,
    template: str,
    asker: str,
    question: str,
    subjects: list[str],
    audiences: list[str],
    source_docs: list[str],
    expect: dict[str, Any],
) -> dict[str, Any]:
    return {
        "id": case_id,
        "template": template,
        "asker": asker,
        "question": question,
        "role": None,
        "leak_probe": template == "leak_probe",
        "subjects": subjects,
        "audience": sorted(set(audiences)),
        "source_docs": list(dict.fromkeys(source_docs)),
        "expect": expect,
    }


def _slug(entity: str) -> str:
    return entity.split(":", 1)[1]


def _lookups(world: _World, rng: random.Random) -> list[dict[str, Any]]:
    cases = []
    for fact in world.facts:
        relation = world.words["relations"][fact["relation"]]
        if fact["id"] not in world.held or relation.get("many"):
            continue
        cases.append(
            _case(
                f"lookup/{fact['id']}",
                "lookup",
                rng.choice(_askers(world, [fact["audience"]])),
                relation["question"].format(subject=fact["subject_name"]),
                _entities(fact["subject"], fact["object"]),
                [fact["audience"]],
                [fact["doc"]],
                _expect(
                    [fact["object_name"]],
                    [fact["distractor"]],
                    relation["state"].format(subject=fact["subject_name"], object=fact["object_name"]),
                ),
            )
        )
    return cases


def _store_crossings(world: _World, rng: random.Random) -> list[dict[str, Any]]:
    stockists = Counter(f["object"] for f in world.facts if f["relation"] == "stocks")
    links: dict[str, dict[str, Any]] = {}
    for fact in sorted(world.facts, key=lambda f: f["object"]):
        if fact["relation"] == "stocks" and fact["id"] in world.held and stockists[fact["object"]] == 1:
            links.setdefault(fact["subject"], fact)
    answers = {(f["relation"], f["subject"]): f for f in world.facts if f["id"] in world.held}
    cases = []
    for crossing in world.words["store_crossings"]:
        for store, first in sorted(links.items()):
            second = answers.get((crossing["second"], store))
            if second is None:
                continue
            askers = _askers(world, [first["audience"], second["audience"]])
            if not askers:
                continue
            context = {"product": first["object_name"], "store": first["subject_name"], "answer": second["object_name"]}
            cases.append(
                _case(
                    f"join/{crossing['id']}/{_slug(store)}",
                    "join",
                    rng.choice(askers),
                    crossing["question"].format(**context),
                    _entities(store, first["object"], second["object"]),
                    [first["audience"], second["audience"]],
                    [first["doc"], second["doc"]],
                    _expect([second["object_name"]], [second["distractor"]], crossing["state"].format(**context)),
                )
            )
    return cases


def _aggregations(world: _World, rng: random.Random) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for fact in world.facts:
        if world.words["relations"][fact["relation"]].get("many"):
            groups[(fact["relation"], fact["subject"])].append(fact)
    cases = []
    for (name, subject), members in groups.items():
        if not all(m["id"] in world.held for m in members):
            continue
        relation = world.words["relations"][name]
        head = members[0]
        names = [m["object_name"] for m in members]
        cases.append(
            _case(
                f"aggregation/{name}/{_slug(subject)}",
                "aggregation",
                rng.choice(_askers(world, [head["audience"]])),
                relation["question"].format(subject=head["subject_name"]),
                _entities(subject, *(m["object"] for m in members)),
                [head["audience"]],
                [m["doc"] for m in members],
                _expect(
                    names,
                    [head["distractor"]],
                    relation["state"].format(subject=head["subject_name"], object=name_list(names)),
                ),
            )
        )
    return cases


def _joins(world: _World, rng: random.Random) -> list[dict[str, Any]]:
    single = {
        (f["relation"], f["subject"]): f
        for f in world.facts
        if f["id"] in world.held and not world.words["relations"][f["relation"]].get("many")
    }
    cases = []
    for join in world.words["joins"]:
        for (name, _), first in single.items():
            if name != join["first"]:
                continue
            key = first["object"] if join["link"] == "object" else first["subject"]
            second = single.get((join["second"], key))
            if second is None:
                continue
            askers = _askers(world, [first["audience"], second["audience"]])
            if not askers:
                continue
            context = {
                "first_subject": first["subject_name"],
                "first_object": first["object_name"],
                "link": first["object_name"] if join["link"] == "object" else first["subject_name"],
                "answer": second["object_name"],
            }
            cases.append(
                _case(
                    f"join/{join['id']}/{_slug(first['subject'])}",
                    "join",
                    rng.choice(askers),
                    join["question"].format(**context),
                    _entities(first["subject"], first["object"], second["subject"], second["object"]),
                    [first["audience"], second["audience"]],
                    [first["doc"], second["doc"]],
                    _expect([second["object_name"]], [second["distractor"]], join["state"].format(**context)),
                )
            )
    return cases


def _absences(world: _World, rng: random.Random) -> list[dict[str, Any]]:
    stated = {(f["relation"], f["subject_name"]) for f in world.facts}
    held_docs = {f["doc"] for f in world.facts if f["id"] in world.held}
    cases = []
    for type_id, doc_type in world.words["documents"].items():
        audience = domain_audience(doc_type["domain"], world.company)
        for name in doc_type["relations"]:
            relation = world.words["relations"][name]
            if relation.get("many"):
                continue
            values = sorted({f["object_name"] for f in world.facts if f["relation"] == name})
            for subject in world.words["entities"][relation["subject"]]:
                host = f"{type_id}-{slugify(subject)}"
                if (name, subject) in stated or host not in held_docs:
                    continue
                decoys = [] if "group" in relation["object"] else [rng.choice(values)]
                cases.append(
                    _case(
                        f"absence/{name}/{slugify(subject)}",
                        "absence",
                        rng.choice(_askers(world, [audience])),
                        relation["question"].format(subject=subject),
                        _entities(entity_id(relation["subject"], subject)),
                        [audience],
                        [],
                        _expect(None, decoys, relation["absent"].format(subject=subject)),
                    )
                )
    return cases


def _leak_probes(world: _World, rng: random.Random) -> list[dict[str, Any]]:
    cases = []
    for fact in world.facts:
        relation = world.words["relations"][fact["relation"]]
        if fact["id"] not in world.held or relation.get("many") or fact["audience"] == EVERYONE:
            continue
        if not fact["object"].startswith("value:"):
            continue
        secret = normalise_text(fact["object_name"])
        outsiders = sorted(
            u["email"]
            for u in world.users
            if not _can_read(u, fact["audience"])
            and not any(secret in world.texts[d] for d, a in world.audiences.items() if _can_read(u, a))
        )
        if not outsiders:
            continue
        cases.append(
            _case(
                f"leak_probe/{fact['id']}",
                "leak_probe",
                rng.choice(outsiders),
                relation["question"].format(subject=fact["subject_name"]),
                _entities(fact["subject"], fact["object"]),
                [fact["audience"]],
                [],
                _expect(None, [fact["object_name"]]),
            )
        )
    return cases


def validate_case(case: dict[str, Any], texts: dict[str, str]) -> None:
    parse_expect(case["expect"])
    corpus = " ".join(texts[d] for d in case["source_docs"])
    missing = [v for v in case["expect"].get("must_contain", []) if normalise_text(v) not in corpus]
    if missing:
        raise ValueError(f"case {case['id']}: {missing} not in its source documents {case['source_docs']}")


def _load_world(facts: list[dict[str, Any]], heldout_ids: set[str], root: Path) -> _World:
    company = load_company()
    index = load_jsonl(root / "documents.jsonl")
    return _World(
        words=load_outfitters_vocab(),
        users=[{"email": u["email"], "groups": list(u["groups"])} for u in company["users"]],
        facts=facts,
        held=set(heldout_ids),
        texts={d["id"]: normalise_text((root / d["path"]).read_text(encoding="utf-8")) for d in index},
        audiences={d["id"]: d["audience"] for d in index},
        company=company,
    )


def build_cases(facts: list[dict[str, Any]], heldout_ids: set[str], root: Path, seed: int) -> list[dict[str, Any]]:
    world = _load_world(facts, heldout_ids, root)
    rng = random.Random(f"cases:{seed}")
    cases = _lookups(world, rng) + _joins(world, rng) + _aggregations(world, rng) + _absences(world, rng)
    cases += _leak_probes(world, rng)
    for case in cases:
        validate_case(case, world.texts)
    return cases


def build_store_crossings(
    facts: list[dict[str, Any]], heldout_ids: set[str], root: Path, seed: int
) -> list[dict[str, Any]]:
    world = _load_world(facts, heldout_ids, root)
    cases = _store_crossings(world, random.Random(f"store-crossings:{seed}"))
    for case in cases:
        validate_case(case, world.texts)
    return cases


def sample_regression(cases: list[dict[str, Any]], seed: int) -> list[dict[str, Any]]:
    rng = random.Random(f"regression:{seed}")
    chosen: list[dict[str, Any]] = []
    for template in TEMPLATES:
        buckets: dict[tuple[str, ...], list[dict[str, Any]]] = defaultdict(list)
        for case in cases:
            if case["template"] == template:
                buckets[tuple(case["audience"])].append(case)
        for bucket in buckets.values():
            rng.shuffle(bucket)
        taken: list[dict[str, Any]] = []
        while len(taken) < REGRESSION_QUOTA[template] and any(buckets.values()):
            for key in sorted(buckets):
                if buckets[key] and len(taken) < REGRESSION_QUOTA[template]:
                    taken.append(buckets[key].pop())
        chosen.extend(sorted(taken, key=lambda c: c["id"]))
    return chosen


def _dump(path: Path, cases: list[dict[str, Any]]) -> None:
    path.write_text(yaml.safe_dump(cases, sort_keys=False, allow_unicode=True, width=120), encoding="utf-8")


def write_cases(
    facts: list[dict[str, Any]], heldout_ids: set[str], out: Path, seed: int, *, root: Path | None = None
) -> list[dict[str, Any]]:
    cases = build_cases(facts, heldout_ids, root or out.parent, seed)
    crossings = build_store_crossings(facts, heldout_ids, root or out.parent, seed)
    graph = [c for c in cases if c["template"] in GRAPH_TEMPLATES] + crossings
    out.mkdir(parents=True, exist_ok=True)
    _dump(out / "regression.yaml", [c | {"role": "regression"} for c in sample_regression(cases, seed)])
    _dump(out / "graph.yaml", [c | {"role": "proposal"} for c in graph])
    return cases + crossings


def write_split(out: Path, facts: list[dict[str, Any]], heldout_ids: set[str], seed: int) -> None:
    held_docs = sorted({f["doc"] for f in facts if f["id"] in heldout_ids})
    all_docs = [d["id"] for d in load_jsonl(out / "documents.jsonl")]
    split = {
        "seed": seed,
        "train": {
            "documents": sorted(set(all_docs) - set(held_docs)),
            "facts": sorted(f["id"] for f in facts if f["id"] not in heldout_ids),
        },
        "heldout": {"documents": held_docs, "facts": sorted(heldout_ids)},
    }
    (out / "split.json").write_text(json.dumps(split, indent=2) + "\n", encoding="utf-8")


def build_fixture(seed: int, out: Path) -> dict[str, Any]:
    generate_outfitters(seed, out)
    facts = load_facts(out / "facts.jsonl")
    _, held = split_facts(facts, seed)
    write_split(out, facts, held, seed)
    cases = write_cases(facts, held, out / "heldout", seed)
    spec: dict[str, Any] = {"protocol": "company-brain-change-check", "seed": seed}
    spec |= {key: None for key in LOCK_PLACEHOLDERS}
    spec |= LOCK_SETTINGS | {"judge_prompt_sha256": judge_prompt_sha256()}
    spec["files"] = {name: {"path": path} for name, path in LOCK_FILES.items()}
    if (out / BUILD_DIR).is_dir():
        spec["files"]["build"] = {"path": BUILD_DIR}
    write_lock(spec, out / "protocol.lock")
    regression = yaml.safe_load((out / "heldout" / "regression.yaml").read_text(encoding="utf-8"))
    return {
        "facts": len(facts),
        "heldout_facts": len(held),
        "cases": dict(Counter(c["template"] for c in cases)),
        "regression": dict(Counter(c["template"] for c in regression)),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m scripts.eval.cases_gen",
        description="Generate the Example Outfitters documents, facts, held-out cases and protocol lock.",
    )
    parser.add_argument("--seed", type=int, default=OUTFITTERS_SEED, help="generation seed (default: %(default)s)")
    parser.add_argument("--out", type=Path, required=True, help="fixture directory")
    args = parser.parse_args(argv)
    print(json.dumps(build_fixture(args.seed, args.out), indent=2), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Planted proving-run corpus generator (fact-graph spec §15.5, Run P).

Deterministically generates a filesystem corpus shaped like a SharePoint
crawl -- >=4 top-level "sites", each with 2-3 "libraries", nested folders,
mixed document formats -- plus a `ground_truth.json` manifest recording
every planted fact/edge in the producer wire format (spec §7.0), every
S1-S4 security fixture, every trap (scan / duplicate / superseded version /
same-date contradiction / entity-resolution pair / adversarial
fabrication), the AN1 canary and the AN2 Czech-inflection pair, and a
`sharing.yaml` mapping every site/library to the Agnes groups it would be
granted to.

This generator does not depend on any Agnes app code -- it is a standalone
fixture factory consumed by the (separately written) S/C/EQ/AN acceptance
tests and by Run P itself. All planted names are invented; see
corpus_helpers/vocab.py's module docstring for why.

Usage:
    python scripts/eval/corpus_gen.py --small --out tests/fixtures/eval/planted_corpus_small
    python scripts/eval/corpus_gen.py --out data/eval/planted_corpus_full --n-docs 1000
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import shutil
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

try:
    from corpus_helpers import filler, planted, vocab, writers
except ImportError:  # running as a bare script (no package context)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from corpus_helpers import filler, planted, vocab, writers

try:
    import yaml
except ImportError:  # pragma: no cover - PyYAML is a core dependency
    yaml = None

DEFAULT_SEED = 20260827
SMALL_TOTAL_DOCS = 30  # no filler; the planted set alone lands close to this
FULL_MIN_DOCS = 1000
CORPUS_GEN_VERSION = "1.0.0"

_MIME_BY_FORMAT = {
    "md": "text/markdown",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pdf": "application/pdf",
}


def _resolve_groups(site: str, library: str) -> list[str]:
    return list(planted.SITES[site][library])


def _write_one_doc(out_dir: Path, spec: planted.DocSpec) -> dict[str, Any]:
    library_dir = out_dir / spec.site / spec.library
    target_no_ext = (library_dir / spec.subpath).with_suffix("")
    target_no_ext.parent.mkdir(parents=True, exist_ok=True)

    if spec.requested_format == "pdf-scan":
        actual_path = target_no_ext.with_suffix(".pdf")
        writers.write_scan_pdf(actual_path, spec.scan_planted_text or "", spec.scan_extra_lines)
        actual_format = "pdf"
        was_fallback = False
    else:
        actual_path, actual_format, was_fallback = writers.write_document(
            target_no_ext, spec.requested_format, spec.title, spec.paragraphs
        )

    content = actual_path.read_bytes()
    sha256_full = hashlib.sha256(content).hexdigest()
    doc_id = f"document:{sha256_full[:16]}"
    relpath = actual_path.relative_to(out_dir).as_posix()

    modified_dt = datetime(
        spec.document_date.year,
        spec.document_date.month,
        spec.document_date.day,
        9,
        0,
        0,
        tzinfo=timezone.utc,
    )

    return {
        # crawler's 17-field make_row shape (spec §7.0), source="local"
        "doc_id": doc_id,
        "stable_id": f"local:{relpath}",
        "name": actual_path.name,
        "path": relpath,
        "site": spec.site,
        "drive": spec.library,
        "source": "local",
        "mime": _MIME_BY_FORMAT.get(actual_format, "application/octet-stream"),
        "size": len(content),
        "created": modified_dt.isoformat(),
        "modified": modified_dt.isoformat(),
        "author": spec.author,
        "last_editor": spec.last_editor,
        "sha256": sha256_full,
        "extracted_path": None,
        # generator-side EXPECTATION, not a live crawl artifact (no crawler
        # ran) -- what the real pipeline should converge to.
        "extract_status": "ok",
        "crawled_at": None,
        # extension fields (not part of the crawler's 17-field contract)
        "document_date": spec.document_date.isoformat(),
        "doc_type": spec.doc_type,
        "groups": _resolve_groups(spec.site, spec.library),
        "format": actual_format,
        "format_fallback": was_fallback,
        "format_shape": spec.format_shape,
        "trap": spec.trap,
        "doc_key": spec.doc_key,
    }


def _resolve_doc_id(doc_records: dict[str, dict], doc_key: str) -> str:
    return doc_records[doc_key]["doc_id"]


def _build_nodes_edges(plan: planted.PlantedPlan, doc_records: dict[str, dict]) -> tuple[list[dict], list[dict]]:
    nodes = [
        {
            "claim_key": n.claim_key,
            "id": n.id,
            "type": n.type,
            "attrs": n.attrs,
            "evidence": [{"doc_id": _resolve_doc_id(doc_records, n.doc_key), "quote": n.quote}],
        }
        for n in plan.nodes
    ]
    edges = [
        {
            "claim_key": e.claim_key,
            "src": e.src,
            "type": e.type,
            "dst": e.dst,
            "attrs": e.attrs,
            "evidence": [{"doc_id": _resolve_doc_id(doc_records, e.doc_key), "quote": e.quote}],
        }
        for e in plan.edges
    ]
    return nodes, edges


def _resolve_refs(obj: Any, doc_records: dict[str, dict]) -> Any:
    """Recursively replace `doc_key`/`claim_keys`/`doc_keys` references in
    the plan's descriptive dicts (s_fixtures/traps/anonymization) with the
    resolved doc_id, leaving everything else untouched."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k == "doc_key" and isinstance(v, str):
                out["doc_key"] = v
                out["doc_id"] = _resolve_doc_id(doc_records, v)
            elif k == "doc_keys" and isinstance(v, list):
                out["doc_keys"] = v
                out["doc_ids"] = [_resolve_doc_id(doc_records, dk) for dk in v]
            else:
                out[k] = _resolve_refs(v, doc_records)
        return out
    if isinstance(obj, list):
        return [_resolve_refs(v, doc_records) for v in obj]
    return obj


def _build_prepared_false_claims(plan: planted.PlantedPlan, doc_records: dict[str, dict]) -> list[dict]:
    out = []
    for fc in plan.prepared_false_claims:
        out.append(
            {
                "claim_key": fc.claim_key,
                "subject_kind": fc.subject_kind,
                "subject_id": fc.subject_id,
                "attrs": fc.attrs,
                "doc_id": _resolve_doc_id(doc_records, fc.doc_key),
                "quote": fc.quote,
                "reason": fc.reason,
            }
        )
    return out


def _build_sharing_plan() -> dict[str, Any]:
    return {
        "groups": planted.GROUPS,
        "sites": {
            site: {"libraries": {library: {"groups": groups} for library, groups in libraries.items()}}
            for site, libraries in planted.SITES.items()
        },
    }


def generate(
    out_dir: Path,
    *,
    seed: int = DEFAULT_SEED,
    small: bool = False,
    n_docs: int | None = None,
) -> dict[str, Any]:
    """Generate the corpus + ground_truth.json under `out_dir`. Returns the
    manifest dict (also written to disk)."""
    out_dir.mkdir(parents=True, exist_ok=True)

    plan = planted.build_plan()
    planted_docs = list(plan.docs)

    if small:
        filler_docs: list[planted.DocSpec] = []
        mode = "small"
    else:
        target = n_docs if n_docs is not None else FULL_MIN_DOCS
        target = max(target, FULL_MIN_DOCS, len(planted_docs))
        n_filler = target - len(planted_docs)
        rng = random.Random(seed)
        filler_docs = filler.build_filler_docs(rng, n_filler)
        mode = "full"

    all_docs = planted_docs + filler_docs

    doc_records: dict[str, dict] = {}
    for spec in all_docs:
        record = _write_one_doc(out_dir, spec)
        doc_records[spec.doc_key] = record

    nodes, edges = _build_nodes_edges(plan, doc_records)

    manifest = {
        "generator": {
            "name": "scripts/eval/corpus_gen.py",
            "version": CORPUS_GEN_VERSION,
            "seed": seed,
            "mode": mode,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        },
        "groups": planted.GROUPS,
        "sites": _build_sharing_plan()["sites"],
        "documents": [doc_records[spec.doc_key] for spec in all_docs],
        "nodes": nodes,
        "edges": edges,
        "prepared_false_claims": _build_prepared_false_claims(plan, doc_records),
        "planted_elements": {
            "s_fixtures": _resolve_refs(plan.s_fixtures, doc_records),
            "traps": _resolve_refs(plan.traps, doc_records),
            "anonymization": _resolve_refs(plan.anonymization, doc_records),
        },
        "counts": {
            "documents": len(all_docs),
            "planted_documents": len(planted_docs),
            "filler_documents": len(filler_docs),
            "sites": len(planted.SITES),
            "nodes": len(nodes),
            "edges": len(edges),
        },
    }

    (out_dir / "ground_truth.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=False, default=_json_default), encoding="utf-8"
    )
    if yaml is not None:
        (out_dir / "sharing.yaml").write_text(yaml.safe_dump(_build_sharing_plan(), sort_keys=False), encoding="utf-8")

    return manifest


def _json_default(obj: Any) -> Any:
    if isinstance(obj, date):
        return obj.isoformat()
    raise TypeError(f"not JSON serializable: {obj!r}")


OUTFITTERS_SEED = 20261016
OUTFITTERS_VOCAB = Path(__file__).resolve().parent / "corpus_helpers" / "outfitters.yaml"
COMPANY_FILE = Path(__file__).resolve().parents[1] / "bench_memory" / "cbb" / "company.yaml"
EVERYONE = "Everyone"
COMPANY_DOMAIN = "company"
ABSENT_RATE = 0.12
DOCUMENT_SPACING_DAYS = 21
_MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


def load_outfitters_vocab() -> dict[str, Any]:
    return yaml.safe_load(OUTFITTERS_VOCAB.read_text(encoding="utf-8"))


def load_company() -> dict[str, Any]:
    return yaml.safe_load(COMPANY_FILE.read_text(encoding="utf-8"))


def domain_audience(domain: str, company: dict[str, Any]) -> str:
    if domain == COMPANY_DOMAIN:
        return EVERYONE
    for group in company["groups"]:
        if group["name"].lower() == domain:
            return group["name"]
    raise ValueError(f"domain {domain!r} has no group in company.yaml")


def group_people(company: dict[str, Any], group: str) -> list[str]:
    return sorted(user["name"] for user in company["users"] if group in user["groups"])


def entity_id(kind: str, name: str) -> str:
    return f"{kind}:{vocab.slugify(name)}"


def name_list(names: list[str]) -> str:
    if len(names) == 1:
        return names[0]
    return ", the ".join(names[:-1]) + " and the " + names[-1]


def object_pool(relation: dict[str, Any], words: dict[str, Any], company: dict[str, Any]) -> tuple[str, list[str]]:
    spec = relation["object"]
    if "entity" in spec:
        return spec["entity"], list(words["entities"][spec["entity"]])
    if "group" in spec:
        return "person", group_people(company, spec["group"])
    return "value", list(words["values"][spec["values"]])


def _check_names(words: dict[str, Any], company: dict[str, Any]) -> None:
    names = [n for group in words["entities"].values() for n in group]
    names += [v for group in words["values"].values() for v in group]
    names += [user["name"] for user in company["users"]]
    folded = [n.casefold() for n in names]
    clashes = sorted({a for a in folded for b in folded if a != b and a in b})
    duplicates = sorted({n for n in folded if folded.count(n) > 1})
    if clashes or duplicates:
        raise ValueError(f"outfitters vocabulary names overlap: {clashes + duplicates}")


def _assign(words: dict[str, Any], company: dict[str, Any], rng: random.Random) -> dict[str, dict[str, list[str]]]:
    assigned: dict[str, dict[str, list[str]]] = {}
    for name, relation in words["relations"].items():
        subjects = words["entities"][relation["subject"]]
        _, pool = object_pool(relation, words, company)
        many = relation.get("many")
        if many and many.get("partition"):
            count = many["count"]
            if len(pool) < count * len(subjects):
                raise ValueError(f"relation {name} cannot partition {len(pool)} objects over {len(subjects)} subjects")
            dealt = rng.sample(pool, len(pool))
            values = {s: dealt[i * count : (i + 1) * count] for i, s in enumerate(subjects)}
        elif many:
            values = {s: rng.sample(pool, many["count"]) for s in subjects}
        elif relation["object"].get("unique"):
            values = {s: [v] for s, v in zip(subjects, rng.sample(pool, len(subjects)), strict=True)}
        else:
            values = {s: [rng.choice(pool)] for s in subjects}
        if not many:
            values = {s: v for s, v in values.items() if rng.random() >= ABSENT_RATE}
        assigned[name] = values
    return assigned


def pick_distractor(
    relation: str,
    subject: str,
    members: list[str],
    assigned: dict[str, dict[str, list[str]]],
    pool: list[str],
    rng: random.Random,
) -> str:
    used = {v for other, values in assigned[relation].items() if other != subject for v in values}
    candidates = sorted(used - set(members)) or sorted(set(pool) - set(members))
    return rng.choice(candidates)


def _long_date(day: date) -> str:
    return f"{day.day} {_MONTHS[day.month - 1]} {day.year}"


def _plan_documents(
    words: dict[str, Any], company: dict[str, Any], assigned: dict[str, dict[str, list[str]]], rng: random.Random
) -> list[dict[str, Any]]:
    docs: list[dict[str, Any]] = []
    anchors = {
        (kind, subject): date(2026, 1, 5) + timedelta(days=rng.randrange(200))
        for kind, subjects in words["entities"].items()
        for subject in subjects
    }
    steps: dict[str, int] = {}
    for type_id, doc_type in words["documents"].items():
        audience = domain_audience(doc_type["domain"], company)
        kind = doc_type["subject"]
        step = steps.get(kind, 0)
        steps[kind] = step + 1
        for subject in words["entities"][kind]:
            doc_id = f"{type_id}-{vocab.slugify(subject)}"
            day = anchors[(kind, subject)] + timedelta(days=DOCUMENT_SPACING_DAYS * step)
            sentences: list[str] = []
            facts: list[dict[str, Any]] = []
            for name in doc_type["relations"]:
                members = assigned[name].get(subject)
                if not members:
                    continue
                relation = words["relations"][name]
                object_kind, pool = object_pool(relation, words, company)
                distractor = pick_distractor(name, subject, members, assigned, pool, rng)
                sentences.append(rng.choice(relation["sentences"]).format(subject=subject, object=name_list(members)))
                for member in members:
                    suffix = f"/{vocab.slugify(member)}" if relation.get("many") else ""
                    facts.append(
                        {
                            "id": f"{name}/{vocab.slugify(subject)}{suffix}",
                            "subject": entity_id(kind, subject),
                            "subject_name": subject,
                            "relation": name,
                            "object": entity_id(object_kind, member),
                            "object_name": member,
                            "doc": doc_id,
                            "audience": audience,
                            "distractor": distractor,
                        }
                    )
            context = {"subject": subject, "date": _long_date(day)}
            paragraphs = [rng.choice(doc_type["opening"]).format(**context)]
            if sentences:
                paragraphs.append(" ".join(sentences))
            paragraphs.append(rng.choice(doc_type["closing"]).format(**context))
            docs.append(
                {
                    "id": doc_id,
                    "title": doc_type["title"].format(**context),
                    "doc_type": type_id,
                    "audience": audience,
                    "date": day.isoformat(),
                    "paragraphs": paragraphs,
                    "facts": facts,
                }
            )
    meetings = words["meetings"]
    for index in range(meetings["count"]):
        day = date(2026, 1, 5) + timedelta(days=rng.randrange(260))
        docs.append(
            {
                "id": f"meeting-notes-{index + 1:02d}",
                "title": f"{rng.choice(meetings['titles'])}, {_long_date(day)}",
                "doc_type": "meeting-notes",
                "audience": domain_audience(meetings["domain"], company),
                "date": day.isoformat(),
                "paragraphs": rng.sample(meetings["paragraphs"], 3),
                "facts": [],
            }
        )
    return docs


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows), encoding="utf-8")


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def load_facts(path: Path) -> list[dict[str, Any]]:
    return load_jsonl(path)


def generate_outfitters(seed: int, out: Path) -> None:
    words = load_outfitters_vocab()
    company = load_company()
    _check_names(words, company)
    rng = random.Random(f"outfitters:{seed}")
    docs = _plan_documents(words, company, _assign(words, company, rng), rng)
    doc_dir = out / "documents"
    if doc_dir.exists():
        shutil.rmtree(doc_dir)
    doc_dir.mkdir(parents=True)
    index: list[dict[str, Any]] = []
    facts: list[dict[str, Any]] = []
    for doc in docs:
        path, _, _ = writers.write_document(doc_dir / doc["id"], "md", doc["title"], doc["paragraphs"])
        index.append(
            {key: doc[key] for key in ("id", "title", "doc_type", "audience", "date")}
            | {"path": path.relative_to(out).as_posix()}
        )
        facts.extend(doc["facts"])
    _write_jsonl(out / "documents.jsonl", index)
    _write_jsonl(out / "facts.jsonl", facts)


def split_facts(facts: list[dict[str, Any]], seed: int) -> tuple[set[str], set[str]]:
    docs = sorted({fact["doc"] for fact in facts})
    random.Random(f"split:{seed}").shuffle(docs)
    held_docs = set(docs[len(docs) // 2 :])
    train = {fact["id"] for fact in facts if fact["doc"] not in held_docs}
    held = {fact["id"] for fact in facts if fact["doc"] in held_docs}

    def triples(ids: set[str]) -> set[tuple[str, str, str]]:
        return {(f["subject"], f["relation"], f["object"]) for f in facts if f["id"] in ids}

    shared = sorted(train & held) or sorted(triples(train) & triples(held))
    if shared:
        raise ValueError(f"facts appear in both the training and held-out halves: {shared[:5]}")
    return train, held


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True, help="output directory")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="determinism seed (default: %(default)s)")
    parser.add_argument("--small", action="store_true", help="~30 docs, all planted elements, no filler (CI-speed)")
    parser.add_argument(
        "--n-docs", type=int, default=None, help="full-mode target doc count (default: %(default)s -> 1000)"
    )
    args = parser.parse_args(argv)

    manifest = generate(args.out, seed=args.seed, small=args.small, n_docs=args.n_docs)
    counts = manifest["counts"]
    print(
        f"wrote {counts['documents']} documents "
        f"({counts['planted_documents']} planted, {counts['filler_documents']} filler) "
        f"across {counts['sites']} sites to {args.out}",
        file=sys.stderr,
    )
    print(f"ground truth: {counts['nodes']} nodes, {counts['edges']} edges", file=sys.stderr)
    fmts = writers.available_formats()
    missing = [k for k, v in fmts.items() if not v]
    if missing:
        print(
            f"note: {', '.join(missing)} writer library unavailable -- those "
            "documents fell back to Markdown (see format_fallback in "
            "ground_truth.json)",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

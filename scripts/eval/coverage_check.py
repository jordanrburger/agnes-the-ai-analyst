from __future__ import annotations

import argparse
import contextlib
import copy
import hashlib
import json
import re
import sys
import threading
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from scripts.eval.checks import PROVIDER_SCRIPTED

SUMMARY_FILE = "second_pass.json"
REQUESTS_FILE = "requests.jsonl"
CHECKPOINTS_DIR = "checkpoints"
BUILD_DIR = "build"


class SecondPassRefused(RuntimeError):
    pass


@dataclass(frozen=True)
class Inputs:
    lock: Any
    fixture: Any
    build: Any
    models: list[dict[str, Any]]
    system_prompt: str
    model: str
    limits: tuple[int, int] | None


def jsonb_order(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: jsonb_order(value[key]) for key in sorted(value, key=lambda k: (len(k.encode()), k.encode()))}
    if isinstance(value, list):
        return [jsonb_order(item) for item in value]
    return value


def ontology_models(ontology_text: str) -> list[dict[str, Any]]:
    from app.api.ontology import _draft_to_ontology_dict
    from scripts.eval.company_build import _ontology_row
    from scripts.ontology.import_ontology import translate_ontology
    from src.semantic.document_validation import validate_document

    from src.facts.ontology_attrs import resolve_vocabulary_refs

    ontology, _, _ = resolve_vocabulary_refs(yaml.safe_load(ontology_text))
    draft = {
        "name": ontology.get("name") or "ontology",
        "node_types": jsonb_order(ontology.get("node_types") or {}),
        "edge_types": jsonb_order(ontology.get("edge_types") or {}),
    }
    document, _ = translate_ontology(_draft_to_ontology_dict(draft))
    validation = validate_document(document)
    if validation.errors:
        raise SecondPassRefused(f"the build's ontology does not translate: {validation.errors[0]}")
    row = _ontology_row({"slug": "build", "name": ontology.get("name"), "document_json": validation.parsed})
    if row is None:
        raise SecondPassRefused("the build's ontology has no entity types")
    return [row]


def load_inputs(lock_path: Path, *, table_relationships: bool) -> Inputs:
    from connectors.sharepoint.facts_extraction import build_system_prompt
    from connectors.sharepoint.facts_ontology import render_ontology
    from connectors.sharepoint.facts_prompt import resolve_extraction_prompt
    from scripts.eval.company_build import build_settings, load_fixture, pinned_build, table_part_limits
    from scripts.eval.lock import load_lock, verify_lock

    lock = load_lock(lock_path)
    verify_lock(lock)
    fixture = load_fixture(lock)
    build = pinned_build(lock)
    model, _, _ = build_settings(lock)
    prompt, origin = resolve_extraction_prompt()
    if origin != "builtin":
        raise SecondPassRefused(f"the extraction prompt in force is the {origin} one; a second pass uses the default")
    table_relationships = table_relationships or bool(lock.raw.get("extraction_table_relationships"))
    row_edges = bool(lock.raw.get("extraction_table_row_edges"))
    models = ontology_models(build.ontology_text)
    system = (
        build_system_prompt(
            prompt, render_ontology(models), table_relationships=table_relationships, table_row_edges=True
        )
        if row_edges
        else build_system_prompt(prompt, render_ontology(models), table_relationships=table_relationships)
    )
    return Inputs(lock, fixture, build, models, system, model, table_part_limits(lock))


def first_pass_results(inputs: Inputs) -> list[Any]:
    from connectors.sharepoint.facts_extraction import _DocResult
    from scripts.eval.company_build import document_work

    rows = {str(row["doc_id"]): row for row in inputs.build.extracted}
    results = []
    for document in inputs.fixture.documents:
        row = rows.get(document.id) or {}
        results.append(
            _DocResult(
                work=document_work(document, inputs.limits),
                nodes=copy.deepcopy(list(row.get("nodes") or [])),
                edges=copy.deepcopy(list(row.get("edges") or [])),
                dropped=0,
                retried=False,
                repaired=0,
                parse_errors=0,
                seconds=0.0,
            )
        )
    return results


def second_pass_of(inputs: Inputs, max_usd: float) -> Any:
    from connectors.sharepoint.facts_second_pass import SecondPass, SpendCap, attribute_holders

    return SecondPass(
        model=inputs.model,
        system_prompt=inputs.system_prompt,
        holders=attribute_holders(inputs.models),
        cap=SpendCap(max_usd),
    )


def plan(inputs: Inputs, results: Sequence[Any], second: Any) -> dict[str, Any]:
    from connectors.sharepoint import facts_coverage as coverage
    from connectors.sharepoint.facts_prompt import prompt_fingerprint
    from src.llm_pricing import call_cost_usd

    requests = []
    flagged = 0
    gaps = 0
    split = 0
    over_limit = 0
    for result in results:
        manifest = coverage.coverage_manifest(coverage.document_text(result.work), result.nodes, result.edges)
        flagged += int(bool(manifest["flags"]))
        prepared = second.prepare(result)
        gaps += len(prepared.state["gap_candidates"])
        for part, call in enumerate(prepared.calls):
            requests.append(
                {
                    "doc_id": result.work.doc_id,
                    "part": part,
                    "units": len(call.units),
                    "message_chars": len(call.message),
                    "input_tokens": call.input_tokens,
                    "output_tokens": call.output_tokens,
                    "usd": call_cost_usd(
                        model=inputs.model, input_tokens=call.input_tokens, output_tokens=call.output_tokens
                    ),
                    "usd_batch": call_cost_usd(
                        model=inputs.model, input_tokens=call.input_tokens, output_tokens=call.output_tokens, batch=True
                    ),
                }
            )
        split += int(len(prepared.calls) > 1)
        over_limit += len(prepared.state["unsent"])
    return {
        "lock_version": inputs.lock.raw.get("version"),
        "model": inputs.model,
        "system_prompt_chars": len(inputs.system_prompt),
        "system_prompt_fingerprint": prompt_fingerprint(inputs.system_prompt),
        "first_pass_prompt_fingerprint": inputs.build.manifest.get("extraction_prompt_fingerprint"),
        "documents": len(results),
        "documents_flagged": flagged,
        "calls": len(requests),
        "documents_split": split,
        "documents_called": len({r["doc_id"] for r in requests}),
        "units_over_call_limit": over_limit,
        "units": sum(r["units"] for r in requests),
        "ontology_gap_candidates": gaps,
        "input_tokens": sum(r["input_tokens"] for r in requests),
        "output_tokens_estimate": sum(r["output_tokens"] for r in requests),
        "largest_call_input_tokens": max((r["input_tokens"] for r in requests), default=0),
        "estimate_usd": round(sum(r["usd"] for r in requests), 4),
        "estimate_usd_batch": round(sum(r["usd_batch"] for r in requests), 4),
        "requests": requests,
    }


class Checkpoints:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.calls = 0
        self.replayed = 0

    def send(self, extractor: Any, message: str, *, subject_id: str) -> tuple[str, Any, bool]:
        from connectors.sharepoint.facts_second_pass import send
        from src.anonymization_ner import _usage_value

        digest = hashlib.sha256(message.encode("utf-8")).hexdigest()[:12]
        path = self.directory / f"{subject_id}-{digest}.json"
        if path.exists():
            saved = json.loads(path.read_text(encoding="utf-8"))
            with self.lock:
                self.replayed += 1
            return str(saved["reply"]), saved["usage"], bool(saved.get("truncated"))
        reply, response_usage, truncated = send(extractor, message, subject_id=subject_id)
        fields = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
        usage = {name: _usage_value(response_usage, name) for name in fields}
        record = {"reply": reply, "usage": usage, "truncated": truncated}
        path.write_text(json.dumps(record, sort_keys=True), encoding="utf-8")
        with self.lock:
            self.calls += 1
        return reply, usage, truncated


class OntologyHeldClient:
    def __init__(self, client: Any, models: Sequence[Mapping[str, Any]]) -> None:
        from connectors.sharepoint.facts_second_pass import attribute_holders

        self.client = client
        self.messages = self
        self.holders = attribute_holders(models)
        self.relationships: dict[tuple[str, str], str] = {}
        for entry in models:
            for relationship in (entry.get("model") or {}).get("relationships") or []:
                ends = (str(relationship.get("from") or ""), str(relationship.get("to") or ""))
                self.relationships.setdefault(ends, str(relationship.get("name") or ""))

    def _held(self, node: dict[str, Any]) -> list[dict[str, Any]]:
        kind = str(node.get("type") or "")
        texts = " ".join(self.holders.get(kind, ())).casefold()
        attrs = dict(node.get("attrs") or {})
        values = {key: value for key, value in attrs.items() if key != "name"}
        held = {key: value for key, value in values.items() if any(w in texts for w in key.casefold().split("_"))}
        out: list[dict[str, Any]] = []
        for key, value in values.items():
            target = next((d for (f, d), _ in self.relationships.items() if f == kind and key in d), None)
            if key not in held and target:
                slug = re.sub(r"[^a-z0-9]+", "-", str(value).casefold()).strip("-")
                out.append(
                    {
                        "edge": {
                            "src": node["id"],
                            "type": self.relationships[(kind, target)],
                            "dst": f"{target}:{slug}",
                            "evidence": node.get("evidence"),
                        }
                    }
                )
        if values and not held and not out:
            return []
        return [{**node, "attrs": {**({"name": attrs["name"]} if "name" in attrs else {}), **held}}, *out]

    def _edge(self, edge: dict[str, Any]) -> dict[str, Any] | None:
        name = self.relationships.get((str(edge["src"]).split(":", 1)[0], str(edge["dst"]).split(":", 1)[0]))
        return {**edge, "type": name} if name else None

    def create(self, **request: Any) -> Any:
        from types import SimpleNamespace

        from scripts.eval.company_build import reply_text

        response = self.client.messages.create(**request)
        lines: list[str] = []
        edges: list[dict[str, Any]] = []
        stream = None
        for line in reply_text(response).splitlines():
            if line in ("NODES", "EDGES"):
                stream = line
                lines.append(line)
                continue
            fact = json.loads(line)
            if stream == "EDGES":
                kept = self._edge(fact)
                if kept is not None:
                    lines.append(json.dumps(kept))
                continue
            for held in self._held(fact):
                if "edge" in held:
                    edges.append(held["edge"])
                else:
                    lines.append(json.dumps(held))
        lines.extend(json.dumps(edge) for edge in edges)
        return SimpleNamespace(
            **{**vars(response), "content": [SimpleNamespace(type="text", text="\n".join(lines) + "\n")]}
        )


def make_extractor(inputs: Inputs, args: argparse.Namespace) -> Any:
    from connectors.sharepoint.facts_extraction import _Extractor
    from scripts.eval.company_build import GuardedClient, ScriptedClient

    if args.provider == PROVIDER_SCRIPTED:
        client, model = OntologyHeldClient(ScriptedClient(inputs.fixture), inputs.models), inputs.model
    else:
        from scripts.eval.credentials import resolve_provider

        provider = resolve_provider(
            args.provider,
            model=inputs.model,
            api_key_env=args.api_key_env or "",
            vertex_project=args.vertex_project,
            vertex_region=args.vertex_region,
        )
        client, model = provider.client(inputs.model)
    return _Extractor(
        system_prompt=inputs.system_prompt, model=model, client=GuardedClient(client, require_streams=True)
    )


def _score(fixture: Any, extracted: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    from scripts.eval.extraction_score import score_extraction

    return score_extraction(fixture.facts, extracted, fixture.heldout_facts)


def compare(fixture: Any, before: Sequence[Mapping[str, Any]], after: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    first = _score(fixture, before)
    second = _score(fixture, after)
    missed_before = set(first["missed"])
    missed_after = set(second["missed"])
    wrong_before = first["emitted"] - first["emitted_correct"]
    wrong_after = second["emitted"] - second["emitted_correct"]
    return {
        "recall_before": first["recall"],
        "recall_after": second["recall"],
        "precision_before": first["precision"],
        "precision_after": second["precision"],
        "facts_found_before": first["facts_found"],
        "facts_found_after": second["facts_found"],
        "facts_recovered": len(missed_before - missed_after),
        "facts_lost": len(missed_after - missed_before),
        "emitted_added": second["emitted"] - first["emitted"],
        "emitted_correct_added": second["emitted_correct"] - first["emitted_correct"],
        "emitted_wrong_added": wrong_after - wrong_before,
        "recovered_fact_ids": sorted(missed_before - missed_after),
    }


def _row(result: Any) -> dict[str, Any]:
    return {"doc_id": result.work.doc_id, "nodes": result.nodes, "edges": result.edges}


def run_paid(inputs: Inputs, results: list[Any], second: Any, args: argparse.Namespace) -> dict[str, Any]:
    from connectors.sharepoint.facts_ontology import ontology_vocabulary
    from scripts.eval.company_build import CANONICAL_ID_PREFIX_KEY, ontology_gate
    from scripts.eval.company_build import write_build

    before = [_row(result) for result in results]
    extractor = make_extractor(inputs, args)
    checkpoints = Checkpoints(args.out / CHECKPOINTS_DIR)
    with ThreadPoolExecutor(max_workers=max(1, args.concurrency)) as pool:
        states = list(pool.map(lambda result: second.run(extractor, result, sender=checkpoints.send), results))
    vocabulary = ontology_vocabulary(inputs.models)
    canonical_ids = bool(inputs.build.manifest.get(CANONICAL_ID_PREFIX_KEY, False))
    gated = [ontology_gate(result, vocabulary, canonical_ids) for result in results]
    off_ontology = sum(dropped for _, dropped in gated)
    after = [_row(result) for result in results]
    write_build(
        args.out / BUILD_DIR,
        inputs.build.ontology_text,
        after,
        {**inputs.build.manifest, "second_pass": {"provider": args.provider, "max_usd": args.max_usd}},
    )
    by_status = Counter(str(state["status"]) for state in states)
    totals = {
        name: sum(int(state.get(name) or 0) for state in states)
        for name in ("units_sent", "nodes_added", "edges_added", "facts_enriched", "quotes_dropped", "quotes_repaired")
    }
    usage: Counter[str] = Counter()
    for state in states:
        usage.update({k: int(v) for k, v in (state.get("usage") or {}).items()})
    return {
        "provider": args.provider,
        "max_usd": args.max_usd,
        "spent_usd": round(second.cap.spent_usd, 4),
        "calls_made": checkpoints.calls,
        "calls_replayed": checkpoints.replayed,
        "documents_by_status": dict(sorted(by_status.items())),
        "units_unsent": sum(len(s.get("unsent") or ()) for s in states),
        "off_ontology_dropped": off_ontology,
        **({"ids_canonicalised": sum(count for count, _ in gated)} if canonical_ids else {}),
        "usage": dict(usage),
        **totals,
        "score": compare(inputs.fixture, before, after),
    }


def second_pass_command(args: argparse.Namespace) -> int:
    inputs = load_inputs(args.lock, table_relationships=args.table_relationships)
    results = first_pass_results(inputs)
    if args.doc:
        unknown = set(args.doc) - {result.work.doc_id for result in results}
        if unknown:
            raise SecondPassRefused(f"the lock has no document {sorted(unknown)[0]!r}")
        results = [result for result in results if result.work.doc_id in set(args.doc)]
    if args.limit:
        results = results[: args.limit]
    cap = float("inf") if args.provider == PROVIDER_SCRIPTED else args.max_usd
    planned = plan(inputs, results, second_pass_of(inputs, cap))
    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / REQUESTS_FILE).open("w", encoding="utf-8") as handle:
        for request in planned["requests"]:
            handle.write(json.dumps(request, sort_keys=True) + "\n")
    summary: dict[str, Any] = {k: v for k, v in planned.items() if k != "requests"}
    if args.dry_run:
        summary["dry_run"] = True
    else:
        drift = planned["system_prompt_fingerprint"] != planned["first_pass_prompt_fingerprint"]
        if drift and not args.allow_prompt_drift:
            raise SecondPassRefused(
                f"the second pass's prompt {planned['system_prompt_fingerprint']} is not the first pass's "
                f"{planned['first_pass_prompt_fingerprint']}; pass --allow-prompt-drift to run it anyway"
            )
        if args.provider != PROVIDER_SCRIPTED and planned["estimate_usd"] > args.max_usd:
            raise SecondPassRefused(
                f"the estimate ${planned['estimate_usd']:.2f} is over --max-usd ${args.max_usd:.2f}; "
                "raise the cap or narrow the run"
            )
        summary["run"] = run_paid(inputs, results, second_pass_of(inputs, cap), args)
    (args.out / SUMMARY_FILE).write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    shown = {k: v for k, v in summary.items() if k != "run"}
    if "run" in summary:
        shown["run"] = {k: v for k, v in summary["run"].items() if k != "score"}
        shown["score"] = {k: v for k, v in summary["run"]["score"].items() if k != "recovered_fact_ids"}
    print(json.dumps(shown, indent=2, sort_keys=True))
    return 0


REPLAY_SUMMARY_FILE = "replay.json"
REPLAY_DOCUMENTS_FILE = "replay_documents.jsonl"
REPLAY_MODEL = "claude-haiku-5-5"
REASK_OUTPUT_TOKENS_PER_ROW = 80
TOP_LAYOUTS = 10
PER_DOCUMENTS = 100_000


class ReplayRefused(RuntimeError):
    pass


@dataclass(frozen=True)
class StoredDocument:
    file_id: str
    doc_id: str
    collection_id: str
    chunks: list[str]
    claims: list[dict[str, Any]]


def _attrs_of(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        value = json.loads(value or "{}")
    return dict(value) if isinstance(value, Mapping) else {}


def rebuild_facts(
    claims: Sequence[Mapping[str, Any]], aliases: Mapping[str, str]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    nodes: dict[str, dict[str, Any]] = {}
    edges: dict[str, dict[str, Any]] = {}
    missing: set[str] = set()

    def name(fact_id: str) -> str:
        if fact_id not in aliases:
            missing.add(fact_id)
        return aliases.get(fact_id, fact_id)

    for claim in claims:
        attrs = _attrs_of(claim.get("attrs"))
        evidence = {"quote": str(claim.get("quote") or "")}
        held = json.dumps(attrs, sort_keys=True, default=str)
        if claim.get("fact_id"):
            node = nodes.setdefault(
                f"{claim['fact_id']}|{held}",
                {"id": name(str(claim["fact_id"])), "type": claim.get("node_type"), "attrs": attrs, "evidence": []},
            )
            node["evidence"].append(evidence)
        elif claim.get("edge_id"):
            edge = edges.setdefault(
                f"{claim['edge_id']}|{held}",
                {
                    "src": name(str(claim["src"])),
                    "type": claim.get("edge_type"),
                    "dst": name(str(claim["dst"])),
                    "attrs": attrs,
                    "evidence": [],
                },
            )
            edge["evidence"].append(evidence)
    return list(nodes.values()), list(edges.values()), len(missing)


def replay_text(
    chunks: Sequence[str], *, max_doc_chars: int, system_prompt_tokens: int, max_prompt_tokens: int
) -> tuple[str, bool]:
    from connectors.sharepoint.facts_extraction import _is_tabular_text, _token_char_budget
    from src.repositories.graph_pg import CHUNK_JOIN_SEPARATOR

    text = CHUNK_JOIN_SEPARATOR.join(chunks)
    full = len(text)
    text = text[:max_doc_chars]
    budget = _token_char_budget(system_prompt_tokens, max_prompt_tokens, tabular=_is_tabular_text(text))
    text = text[:budget]
    return text, len(text) < full


def quoted_headers(text: str, facts: Sequence[Mapping[str, Any]]) -> dict[int, bool]:
    from connectors.sharepoint.facts_coverage import _quote_spans, segment

    headers = [(int(unit.table or 0), unit.start, unit.end) for unit in segment(text) if unit.kind == "header"]
    if not headers:
        return {}
    spans = [
        span
        for fact in facts
        for evidence in fact.get("evidence") or []
        for span in _quote_spans(text, str(evidence.get("quote") or ""))
    ]
    return {table: any(a < end and start < b for a, b in spans) for table, start, end in headers}


def document_record(
    stored: StoredDocument,
    manifest: Mapping[str, Any],
    *,
    truncated: bool,
    aliases_missing: int,
    offsets: bool,
    headers: Mapping[int, bool] | None = None,
) -> dict[str, Any]:
    headers = headers or {}
    record: dict[str, Any] = {
        "file_id": stored.file_id,
        "doc_id": stored.doc_id,
        "collection_id": stored.collection_id,
        "possibly_truncated": truncated,
        "aliases_missing": aliases_missing,
        **{
            key: manifest[key]
            for key in (
                "chars",
                "units",
                "claims",
                "facts",
                "quotes",
                "quotes_unlocated",
                "units_quoted",
                "rows",
                "rows_quoted",
                "rows_tied",
                "rows_untied",
                "flag_counts",
                "flagged_units",
                "flagged_chars",
            )
        },
        "tables": [
            {
                **{key: table.get(key) for key in ("layout", "columns", "rows", "rows_quoted", "rows_tied")},
                "header_quoted": headers.get(int(table["table"]), False),
            }
            for table in manifest["tables"]
        ],
    }
    if offsets:
        record["flags"] = sorted([str(f["kind"]), int(f["start"]), int(f["end"])] for f in manifest["flags"])
    return record


def _rates(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    from connectors.sharepoint.facts_coverage import FLAG_KINDS

    documents = len(records)
    flags = Counter[str]()
    with_kind = Counter[str]()
    for record in records:
        flags.update(record["flag_counts"])
        with_kind.update(kind for kind, n in record["flag_counts"].items() if n)
    chars = sum(int(r["chars"]) for r in records)
    rows = sum(int(r["rows"]) for r in records)

    def share(part: float, whole: float) -> float | None:
        return round(part / whole, 4) if whole else None

    return {
        "documents": documents,
        "documents_flagged": sum(1 for r in records if r["flagged_units"]),
        "documents_flagged_share": share(sum(1 for r in records if r["flagged_units"]), documents),
        "flags": sum(flags.values()),
        "flags_per_document": share(sum(flags.values()), documents),
        "flags_by_kind": {kind: flags.get(kind, 0) for kind in FLAG_KINDS},
        "flags_per_document_by_kind": {kind: share(flags.get(kind, 0), documents) for kind in FLAG_KINDS},
        "documents_with_kind_share": {kind: share(with_kind.get(kind, 0), documents) for kind in FLAG_KINDS},
        "chars": chars,
        "flagged_chars": sum(int(r["flagged_chars"]) for r in records),
        "flagged_chars_share": share(sum(int(r["flagged_chars"]) for r in records), chars),
        "rows": rows,
        "rows_untied": sum(int(r["rows_untied"]) for r in records),
        "rows_untied_share": share(sum(int(r["rows_untied"]) for r in records), rows),
        "quotes": sum(int(r["quotes"]) for r in records),
        "quotes_unlocated": sum(int(r["quotes_unlocated"]) for r in records),
    }


def summarize(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    tables = [table for record in records for table in record["tables"] if table["rows"]]
    rows_by_layout = Counter[str]()
    tables_by_layout = Counter[str]()
    for table in tables:
        rows_by_layout[str(table["layout"])] += int(table["rows"])
        tables_by_layout[str(table["layout"])] += 1
    rows = sum(rows_by_layout.values())
    top = rows_by_layout.most_common(TOP_LAYOUTS)
    empty = [t for t in tables if not t["rows_quoted"]]
    untied = [t for t in tables if not t["rows_tied"]]
    collections = sorted({str(r["collection_id"]) for r in records})
    return {
        "overall": _rates(records),
        "overall_untruncated": _rates([r for r in records if not r["possibly_truncated"]]),
        "possibly_truncated": sum(1 for r in records if r["possibly_truncated"]),
        "aliases_missing": sum(int(r["aliases_missing"]) for r in records),
        "by_collection": {c: _rates([r for r in records if str(r["collection_id"]) == c]) for c in collections},
        "layouts": {
            "tables": len(tables),
            "documents_with_tables": sum(1 for r in records if any(t["rows"] for t in r["tables"])),
            "rows": rows,
            "distinct": len(rows_by_layout),
            "seen_once": sum(1 for n in tables_by_layout.values() if n == 1),
            "top_rows_share": round(sum(n for _, n in top) / rows, 4) if rows else None,
            "top": [{"layout": layout, "tables": tables_by_layout[layout], "rows": n} for layout, n in top],
        },
        "tables_by_header": {
            name: {
                "tables": len(group),
                "rows": sum(int(t["rows"]) for t in group),
                "rows_untied_share": round(sum(int(t["rows"]) - int(t["rows_tied"]) for t in group) / grouped, 4)
                if (grouped := sum(int(t["rows"]) for t in group))
                else None,
                "tables_kept_nothing": sum(1 for t in group if not t["rows_quoted"]),
                "tables_untied": sum(1 for t in group if not t["rows_tied"]),
            }
            for name, group in (
                ("header_quoted", [t for t in tables if t.get("header_quoted")]),
                ("header_not_quoted", [t for t in tables if not t.get("header_quoted")]),
                ("quoted_anywhere", [t for t in tables if t.get("header_quoted") or t["rows_quoted"]]),
                ("quoted_nowhere", [t for t in tables if not (t.get("header_quoted") or t["rows_quoted"])]),
            )
        },
        "tables_kept_nothing": {
            "tables": len(empty),
            "tables_share": round(len(empty) / len(tables), 4) if tables else None,
            "rows": sum(int(t["rows"]) for t in empty),
            "rows_share": round(sum(int(t["rows"]) for t in empty) / rows, 4) if rows else None,
            "tables_untied": len(untied),
            "tables_untied_share": round(len(untied) / len(tables), 4) if tables else None,
        },
    }


class StoredReader:
    def __init__(self, dsn: str, *, timeout_ms: int, max_scan_rows: int) -> None:
        import sqlalchemy as sa

        self.sa = sa
        if dsn == "app":
            from src.db_pg import _resolve_url

            dsn = _resolve_url()
        options = f"-c default_transaction_read_only=on -c statement_timeout={int(timeout_ms)}"
        self.engine = sa.create_engine(dsn, connect_args={"options": options})
        self.max_scan_rows = max_scan_rows
        self.largest_scan = 0
        self.statements = 0

    def _plan_nodes(self, plan: Mapping[str, Any]) -> list[Mapping[str, Any]]:
        out = [plan]
        for child in plan.get("Plans") or []:
            out.extend(self._plan_nodes(child))
        return out

    def rows(self, sql: str, params: Mapping[str, Any]) -> list[dict[str, Any]]:
        with self.engine.connect() as conn:
            if conn.execute(self.sa.text("SHOW transaction_read_only")).scalar_one() != "on":
                raise ReplayRefused("the connection is not read-only")
            explained = conn.execute(self.sa.text("EXPLAIN (FORMAT JSON) " + sql), dict(params)).scalar_one()
            plan = (json.loads(explained) if isinstance(explained, str) else explained)[0]["Plan"]
            for node in self._plan_nodes(plan):
                if node.get("Node Type") != "Seq Scan":
                    continue
                relation = str(node.get("Relation Name") or "")
                size = (
                    conn.execute(
                        self.sa.text("SELECT GREATEST(reltuples, 0)::bigint FROM pg_class WHERE relname = :r"),
                        {"r": relation},
                    ).scalar_one_or_none()
                    or 0
                )
                self.largest_scan = max(self.largest_scan, int(size))
                if size > self.max_scan_rows:
                    raise ReplayRefused(
                        f"the plan scans {relation} in full (~{size} rows, over --max-scan-rows {self.max_scan_rows}); "
                        "ask the operator before running it"
                    )
            self.statements += 1
            return [dict(row) for row in conn.execute(self.sa.text(sql), dict(params)).mappings().all()]

    def documents(self, collections: Sequence[str]) -> list[dict[str, Any]]:
        where = "WHERE cf.corpus_id = ANY(:collections)" if collections else ""
        return self.rows(
            "SELECT cf.id AS file_id, cf.corpus_id AS collection_id, cfs.source_doc_id AS doc_id, "
            "cf.path, cf.sha256 "
            "FROM corpus_files cf LEFT JOIN corpus_file_sources cfs ON cfs.corpus_file_id = cf.id "
            f"{where} ORDER BY cf.id",
            {"collections": list(collections)},
        )

    def chunks_for(self, file_ids: Sequence[str]) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {str(i): [] for i in file_ids}
        for row in self.rows(
            "SELECT file_id, text FROM corpus_chunks WHERE file_id = ANY(:ids) ORDER BY file_id, ordinal",
            {"ids": list(file_ids)},
        ):
            if str(row["text"] or "").strip():
                out[str(row["file_id"])].append(str(row["text"]))
        return out

    def documents_by_id(self, file_ids: Sequence[str]) -> list[dict[str, Any]]:
        return self.rows(
            "SELECT cf.id AS file_id, cf.corpus_id AS collection_id, cfs.source_doc_id AS doc_id "
            "FROM corpus_files cf LEFT JOIN corpus_file_sources cfs ON cfs.corpus_file_id = cf.id "
            "WHERE cf.id = ANY(:ids)",
            {"ids": list(file_ids)},
        )

    def batch(self, documents: Sequence[Mapping[str, Any]]) -> list[StoredDocument]:
        ids = [str(d["file_id"]) for d in documents]
        claims = self.rows(
            "SELECT c.corpus_file_id, c.fact_id, c.edge_id, c.quote, c.attrs, n.type AS node_type, "
            "e.src, e.type AS edge_type, e.dst FROM claims c "
            "LEFT JOIN nodes n ON n.id = c.fact_id LEFT JOIN edges e ON e.id = c.edge_id "
            "WHERE c.corpus_file_id = ANY(:ids) ORDER BY c.corpus_file_id, c.id",
            {"ids": ids},
        )
        claimed = sorted({str(c["corpus_file_id"]) for c in claims})
        chunks = (
            self.rows(
                "SELECT file_id, text FROM corpus_chunks WHERE file_id = ANY(:ids) ORDER BY file_id, ordinal",
                {"ids": claimed},
            )
            if claimed
            else []
        )
        fact_ids = sorted(
            {str(c["fact_id"]) for c in claims if c["fact_id"]}
            | {str(c[end]) for c in claims if c["edge_id"] for end in ("src", "dst") if c[end]}
        )
        aliases = (
            self.rows(
                "SELECT a.fact_id, a.natural_key, s.corpus_file_id FROM node_aliases a "
                "LEFT JOIN node_alias_file_sources s ON s.type = a.type AND s.natural_key = a.natural_key "
                "AND s.corpus_file_id = ANY(:ids) WHERE a.fact_id = ANY(:facts)",
                {"ids": ids, "facts": fact_ids},
            )
            if fact_ids
            else []
        )
        claims_of: dict[str, list[dict[str, Any]]] = {i: [] for i in ids}
        for claim in claims:
            claims_of[str(claim["corpus_file_id"])].append(claim)
        chunks_of: dict[str, list[str]] = {i: [] for i in ids}
        for chunk in chunks:
            if str(chunk["text"] or "").strip():
                chunks_of[str(chunk["file_id"])].append(str(chunk["text"]))
        self.aliases = aliases
        return [
            StoredDocument(
                file_id=str(d["file_id"]),
                doc_id=str(d.get("doc_id") or d["file_id"]),
                collection_id=str(d["collection_id"]),
                chunks=chunks_of[str(d["file_id"])],
                claims=claims_of[str(d["file_id"])],
            )
            for d in documents
        ]

    def aliases_for(self, file_id: str) -> dict[str, str]:
        chosen: dict[str, tuple[bool, str]] = {}
        for row in self.aliases:
            key = (row["corpus_file_id"] != file_id, str(row["natural_key"]))
            fact = str(row["fact_id"])
            if fact not in chosen or key < chosen[fact]:
                chosen[fact] = key
        return {fact: key[1] for fact, key in chosen.items()}

    def ledger(self) -> dict[str, dict[str, str]]:
        rows = self.rows(
            "SELECT e.key AS file_id, s.connection_id, e.value ->> 'status' AS status, "
            "e.value ->> 'extracted_sha' AS extracted_sha, e.value ->> 'at' AS at "
            "FROM sharepoint_connection_state s, jsonb_each(s.payload -> 'docs') e "
            "WHERE s.kind LIKE 'facts%' AND jsonb_typeof(s.payload -> 'docs') = 'object' "
            "UNION ALL SELECT d.doc_key, d.connection_id, d.entry ->> 'status', d.entry ->> 'extracted_sha', "
            "d.entry ->> 'at' FROM sharepoint_facts_docs d",
            {},
        )
        return {
            str(row["file_id"]): {
                key: str(row[key] or "") for key in ("connection_id", "status", "extracted_sha", "at")
            }
            for row in rows
        }

    def exclude_paths(self) -> dict[str, list[str]]:
        rows = self.rows(
            "SELECT id, CAST(config AS jsonb) -> 'extraction' -> 'facts' -> 'exclude_paths' AS patterns "
            "FROM source_connections WHERE config IS NOT NULL AND config <> ''",
            {},
        )
        out: dict[str, list[str]] = {}
        for row in rows:
            patterns = row["patterns"]
            if isinstance(patterns, str):
                patterns = json.loads(patterns)
            if isinstance(patterns, list):
                out[str(row["id"])] = [p.strip() for p in patterns if isinstance(p, str) and p.strip()]
        return out

    def ontology_models(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for row in self.rows("SELECT slug, name, document_json FROM semantic_models ORDER BY name", {}):
            document = row.get("document_json")
            if isinstance(document, str):
                document = json.loads(document)
            for model in (document or {}).get("semantic_model") or []:
                datasets = (model or {}).get("datasets") or []
                if any(str((d or {}).get("source") or "").startswith("ontology_node_type:") for d in datasets):
                    out.append({"slug": row.get("slug"), "name": row.get("name"), "model": model})
        return out


def guard_app_engine(timeout_ms: int) -> None:
    import sqlalchemy as sa

    from src.db_pg import get_engine

    engine = get_engine()

    def read_only(conn: Any) -> None:
        conn.exec_driver_sql("SET TRANSACTION READ ONLY")
        conn.exec_driver_sql(f"SET LOCAL statement_timeout = {int(timeout_ms)}")

    if not sa.event.contains(engine, "begin", read_only):
        sa.event.listen(engine, "begin", read_only)


@dataclass(frozen=True)
class ReplaySetup:
    model: str
    system_prompt: str
    models: list[dict[str, Any]]
    max_doc_chars: int
    max_prompt_tokens: int


def replay_setup(reader: Any, args: argparse.Namespace) -> ReplaySetup:
    from connectors.sharepoint import facts_prompt
    from connectors.sharepoint.facts_extraction import build_system_prompt
    from connectors.sharepoint.facts_ontology import render_ontology

    if args.lock:
        inputs = load_inputs(args.lock, table_relationships=args.table_relationships)
        models, system, model = inputs.models, inputs.system_prompt, inputs.model
    else:
        if args.dsn == "app":
            from connectors.sharepoint.facts_extraction import _ontology_models

            guard_app_engine(args.statement_timeout_ms)
            models = _ontology_models()
        else:
            models = reader.ontology_models()
        prompt, relationships = facts_prompt.DEFAULT_EXTRACTION_PROMPT, bool(args.table_relationships)
        attribute_detail = False
        if args.dsn == "app":
            enabled = getattr(facts_prompt, "table_relationships_enabled", None)
            prompt, relationships = (
                facts_prompt.resolve_extraction_prompt()[0],
                relationships or bool(enabled and enabled()),
            )
            attribute_detail = facts_prompt.attribute_detail_enabled()
        ontology = render_ontology(models, attribute_detail=attribute_detail)
        system = (
            build_system_prompt(prompt, ontology, table_relationships=True)
            if relationships
            else build_system_prompt(prompt, ontology)
        )
        model = args.model
    max_doc_chars, max_prompt_tokens = args.max_doc_chars, args.max_prompt_tokens
    if args.dsn == "app":
        from connectors.sharepoint.facts_extraction import _max_doc_chars, _max_prompt_tokens

        max_doc_chars = max_doc_chars or _max_doc_chars()
        max_prompt_tokens = max_prompt_tokens or _max_prompt_tokens()
    return ReplaySetup(model, system, models, max_doc_chars or 120_000, max_prompt_tokens or 150_000)


def profile_documents(chunks_of: Mapping[str, Sequence[str]], setup: ReplaySetup) -> Counter[str]:
    from connectors.sharepoint.facts_coverage import segment
    from connectors.sharepoint.facts_extraction import _approx_tokens, _is_tabular_text, _looks_garbled

    out: Counter[str] = Counter()
    for chunks in chunks_of.values():
        out["documents"] += 1
        if not chunks:
            out["no_text"] += 1
            continue
        text, truncated = replay_text(
            chunks,
            max_doc_chars=setup.max_doc_chars,
            system_prompt_tokens=_approx_tokens(setup.system_prompt),
            max_prompt_tokens=setup.max_prompt_tokens,
        )
        chars = len(text.strip())
        table_chars = sum(u.end - u.start for u in segment(text) if u.kind in ("header", "row"))
        share = table_chars / len(text) if text else 0.0
        out["table_heavy"] += int(share > 0.5)
        out[f"table_share_{min(4, int(share * 4)) * 25}"] += 1
        out["tabular_text"] += int(_is_tabular_text(text))
        out["garbled"] += int(_looks_garbled(text))
        out["near_empty_lt_200_chars"] += int(chars < 200)
        out["possibly_truncated"] += int(truncated)
    return out


def reask_decision(
    text: str,
    nodes: Sequence[Mapping[str, Any]],
    edges: Sequence[Mapping[str, Any]],
    shape: Any,
    *,
    limits: tuple[int, int],
    max_per_document: int,
) -> dict[str, Any]:
    from connectors.sharepoint.facts_extraction import _approx_tokens
    from connectors.sharepoint.facts_table_parts import split_table_parts
    from connectors.sharepoint.facts_table_reask import eligible_tables, shortfall

    texts = split_table_parts(text, max_rows=limits[0], max_chars=limits[1])
    candidates = [part for part in texts if eligible_tables(part, shape)]
    gaps = [(part, shortfall(part, nodes, edges, shape)) for part in candidates]
    short = [(part, gap) for part, gap in gaps if gap is not None]
    asked = short[:max_per_document]
    return {
        "reask_parts": len(texts),
        "reask_eligible_parts": len(candidates),
        "reask_short_parts": len(short),
        "reask_calls": len(asked),
        "reask_capped": len(short) - len(asked),
        "reask_rows": sum(gap.rows for _, gap in asked),
        "reask_rows_tied": sum(gap.tied for _, gap in asked),
        "reask_sent_tokens": sum(_approx_tokens(part, tabular=True) for part, _ in asked),
    }


def reask_summary(records: Sequence[Mapping[str, Any]], model: str, system_prompt_tokens: int) -> dict[str, Any]:
    from src.llm_pricing import call_cost_usd

    measured = [r["reask"] for r in records if "reask" in r]
    calls = sum(int(r["reask_calls"]) for r in measured)
    first_calls = sum(int(r["reask_parts"]) for r in measured)
    input_tokens = calls * system_prompt_tokens + sum(int(r["reask_sent_tokens"]) for r in measured)
    output_tokens = sum(
        REASK_OUTPUT_TOKENS_PER_ROW * (int(r["reask_rows"]) - int(r["reask_rows_tied"])) for r in measured
    )
    return {
        "documents": len(measured),
        "documents_with_eligible_table": sum(1 for r in measured if r["reask_eligible_parts"]),
        "documents_reasked": sum(1 for r in measured if r["reask_calls"]),
        "first_calls": first_calls,
        "reask_calls": calls,
        "reask_calls_per_first_call": round(calls / first_calls, 4) if first_calls else None,
        "reask_capped_per_document": sum(int(r["reask_capped"]) for r in measured),
        "eligible_parts": sum(int(r["reask_eligible_parts"]) for r in measured),
        "short_parts": sum(int(r["reask_short_parts"]) for r in measured),
        "input_tokens": input_tokens,
        "output_tokens_assumed": output_tokens,
        "output_tokens_per_untied_row_assumed": REASK_OUTPUT_TOKENS_PER_ROW,
        "usd": round(call_cost_usd(model=model, input_tokens=input_tokens, output_tokens=output_tokens), 4),
        "usd_batch": round(
            call_cost_usd(model=model, input_tokens=input_tokens, output_tokens=output_tokens, batch=True), 4
        ),
    }


def replay_document(
    stored: StoredDocument,
    aliases: Mapping[str, str],
    setup: ReplaySetup,
    second: Any,
    *,
    offsets: bool,
    reask: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    from connectors.sharepoint import facts_coverage as coverage
    from connectors.sharepoint.facts_extraction import _approx_tokens, _DocResult, _Work
    from src.llm_pricing import call_cost_usd

    nodes, edges, missing = rebuild_facts(stored.claims, aliases)
    text, truncated = replay_text(
        stored.chunks,
        max_doc_chars=setup.max_doc_chars,
        system_prompt_tokens=_approx_tokens(setup.system_prompt),
        max_prompt_tokens=setup.max_prompt_tokens,
    )
    manifest = coverage.coverage_manifest(text, nodes, edges)
    record = document_record(
        stored,
        manifest,
        truncated=truncated,
        aliases_missing=missing,
        offsets=offsets,
        headers=quoted_headers(text, [*nodes, *edges]),
    )
    if reask is not None:
        record["reask"] = reask_decision(
            text,
            nodes,
            edges,
            reask["shape"],
            limits=reask["limits"],
            max_per_document=reask["max_per_document"],
        )
    if second is None or not manifest["flags"]:
        return record, None
    work = _Work(
        file_id=stored.file_id,
        doc_id=stored.doc_id,
        collection_id=stored.collection_id,
        filename=None,
        path=None,
        sha256="",
        mapping={},
        chunk_texts=list(stored.chunks),
        user_message="",
        sent_chars=len(text),
    )
    result = _DocResult(
        work=work, nodes=nodes, edges=edges, dropped=0, retried=False, repaired=0, parse_errors=0, seconds=0.0
    )
    prepared = second.prepare(result)
    calls = prepared.calls
    usage = {
        "calls": len(calls),
        "units": sum(len(call.units) for call in calls),
        "units_over_call_limit": len(prepared.state["unsent"]),
        "input_tokens": sum(call.input_tokens for call in calls),
        "output_tokens": sum(call.output_tokens for call in calls),
        "usd": sum(
            call_cost_usd(model=setup.model, input_tokens=c.input_tokens, output_tokens=c.output_tokens) for c in calls
        ),
        "usd_batch": sum(
            call_cost_usd(model=setup.model, input_tokens=c.input_tokens, output_tokens=c.output_tokens, batch=True)
            for c in calls
        ),
    }
    record["second_pass_calls"] = usage["calls"]
    return record, usage


def second_pass_estimate(usages: Sequence[Mapping[str, Any]], documents: int, model: str) -> dict[str, Any]:
    total = {
        key: sum(u[key] for u in usages)
        for key in ("calls", "units", "units_over_call_limit", "input_tokens", "output_tokens", "usd", "usd_batch")
    }
    scale = PER_DOCUMENTS / documents if documents else 0.0
    return {
        "model": model,
        "documents": documents,
        "documents_called": sum(1 for u in usages if u["calls"]),
        "documents_flagged": len(usages),
        **{key: (round(value, 4) if isinstance(value, float) else value) for key, value in total.items()},
        "usd_per_100k_documents": round(total["usd"] * scale, 2),
        "usd_batch_per_100k_documents": round(total["usd_batch"] * scale, 2),
    }


def extraction_time_manifests(lock: Path, doc_ids: set[str]) -> dict[str, dict[str, Any]]:
    from connectors.sharepoint import facts_coverage as coverage

    inputs = load_inputs(lock, table_relationships=False)
    out = {}
    for result in first_pass_results(inputs):
        if result.work.doc_id in doc_ids:
            out[result.work.doc_id] = coverage.coverage_manifest(
                coverage.document_text(result.work), result.nodes, result.edges
            )
    return out


def compare_replay(records: Sequence[Mapping[str, Any]], reference: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    keys = ("units", "rows", "rows_quoted", "rows_tied", "flag_counts", "flagged_units", "flagged_chars")
    differs: Counter[str] = Counter()
    chars_delta: Counter[int] = Counter()
    mismatched: list[dict[str, Any]] = []
    matched = 0
    for record in records:
        expected = reference.get(str(record["doc_id"]))
        if expected is None:
            differs["no_reference"] += 1
            continue
        chars_delta[int(record["chars"]) - int(expected["chars"])] += 1
        fields = [key for key in keys if record[key] != expected[key]]
        flags = sorted([str(f["kind"]), int(f["start"]), int(f["end"])] for f in expected["flags"])
        if record.get("flags") != flags:
            fields.append("flag_offsets")
        for key in ("claims", "quotes", "quotes_unlocated"):
            if record[key] != expected[key]:
                differs[f"{key}_only"] += 1
        if fields:
            differs.update(fields)
            mismatched.append({"doc_id": record["doc_id"], "fields": fields})
        else:
            matched += 1
    return {
        "documents": len(records),
        "matched": matched,
        "mismatched": len(mismatched),
        "fields": dict(sorted(differs.items())),
        "chars_delta": {str(delta): n for delta, n in sorted(chars_delta.items())},
        "examples": mismatched[:20],
    }


def replay_command(args: argparse.Namespace) -> int:
    from connectors.sharepoint.facts_exclusions import path_is_excluded
    from connectors.sharepoint.facts_second_pass import SecondPass, SpendCap, attribute_holders

    reader = StoredReader(args.dsn, timeout_ms=args.statement_timeout_ms, max_scan_rows=args.max_scan_rows)
    setup = replay_setup(reader, args)
    reask = None
    if args.table_reask:
        from connectors.sharepoint.facts_table_reask import table_shape

        reask = {
            "shape": table_shape(setup.models),
            "limits": (args.table_part_rows, args.table_part_chars),
            "max_per_document": args.reask_max_per_document,
        }
    second = (
        None
        if args.no_second_pass
        else SecondPass(
            model=setup.model,
            system_prompt=setup.system_prompt,
            holders=attribute_holders(setup.models),
            cap=SpendCap(0.0),
        )
    )
    documents = reader.documents(args.collection)
    if args.sample > 1:
        documents = [
            d for d in documents if int(hashlib.sha256(str(d["file_id"]).encode()).hexdigest(), 16) % args.sample == 0
        ]
    if args.limit:
        documents = documents[: args.limit]
    ledger = reader.ledger()
    excludes = reader.exclude_paths()
    rows_by_id = {str(d["file_id"]): d for d in documents}
    done_without_claims: Counter[str] = Counter()
    kept_nothing: list[str] = []
    profile: Counter[str] = Counter()
    to_stdout = str(args.out) == "-"
    if not to_stdout:
        args.out.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, Any]] = []
    usages: list[dict[str, Any]] = []
    without_claims: Counter[str] = Counter()
    without_text = 0
    offsets = args.offsets or bool(args.compare_lock)
    with contextlib.ExitStack() as stack:
        handle = (
            None if to_stdout else stack.enter_context((args.out / REPLAY_DOCUMENTS_FILE).open("w", encoding="utf-8"))
        )
        for number, start in enumerate(range(0, len(documents), args.batch)):
            if start and args.pause_ms:
                time.sleep(args.pause_ms / 1000)
            if args.progress and number % args.progress == 0:
                print(f"replay: {start}/{len(documents)} files, {len(records)} replayed", file=sys.stderr, flush=True)
            if args.profile_kept_nothing and kept_nothing:
                profile.update(profile_documents(reader.chunks_for(kept_nothing), setup))
                kept_nothing = []
            for stored in reader.batch(documents[start : start + args.batch]):
                if not stored.claims:
                    entry = ledger.get(stored.file_id, {})
                    status = entry.get("status") or "not_in_ledger"
                    without_claims[status] += 1
                    if status == "done":
                        row = rows_by_id[stored.file_id]
                        patterns = excludes.get(entry.get("connection_id", ""), [])
                        if path_is_excluded(row.get("path"), patterns):
                            done_without_claims["excluded_path"] += 1
                        elif entry.get("extracted_sha") and entry["extracted_sha"] != str(row.get("sha256") or ""):
                            done_without_claims["changed_since_extraction"] += 1
                        else:
                            done_without_claims["kept_nothing"] += 1
                            kept_nothing.append(stored.file_id)
                    continue
                if args.only_kept_nothing:
                    continue
                if not stored.chunks:
                    without_text += 1
                    continue
                record, usage = replay_document(
                    stored, reader.aliases_for(stored.file_id), setup, second, offsets=offsets, reask=reask
                )
                records.append(record)
                if usage is not None:
                    usages.append(usage)
                if handle is not None:
                    handle.write(json.dumps(record, sort_keys=True) + "\n")
    if args.profile_kept_nothing and kept_nothing:
        profile.update(profile_documents(reader.chunks_for(kept_nothing), setup))
    replayed = {str(r["file_id"]) for r in records}
    summary: dict[str, Any] = {
        "files": len(documents),
        "sample_one_in": max(1, args.sample),
        "files_without_claims": sum(without_claims.values()),
        "files_without_claims_by_ledger_status": dict(sorted(without_claims.items())),
        "files_without_text": without_text,
        "ledger_by_status": dict(sorted(Counter(entry["status"] for entry in ledger.values()).items())),
        "replayed_by_ledger_status": dict(
            sorted(Counter(ledger.get(file_id, {}).get("status") or "not_in_ledger" for file_id in replayed).items())
        ),
        "done_without_claims": dict(sorted(done_without_claims.items())),
        "kept_nothing_profile": dict(sorted(profile.items())),
        "connections_with_exclude_paths": sum(1 for patterns in excludes.values() if patterns),
        "replayed_extracted_on": dict(
            sorted(Counter((ledger.get(file_id, {}).get("at") or "unknown")[:10] for file_id in replayed).items())
        ),
        "limits": {"max_doc_chars": setup.max_doc_chars, "max_prompt_tokens": setup.max_prompt_tokens},
        "system_prompt_fingerprint": hashlib.sha256(setup.system_prompt.encode()).hexdigest()[:16],
        "ontology_models": len(setup.models),
        "statements": reader.statements,
        "largest_full_scan_rows": reader.largest_scan,
        **summarize(records),
    }
    if second is not None:
        summary["second_pass_dry_run"] = second_pass_estimate(usages, len(records), setup.model)
    if reask is not None:
        from connectors.sharepoint.facts_extraction import _approx_tokens

        summary["table_reask_dry_run"] = reask_summary(records, setup.model, _approx_tokens(setup.system_prompt))
    if args.compare_lock:
        reference = extraction_time_manifests(args.compare_lock, {str(r["doc_id"]) for r in records})
        summary["compare"] = compare_replay(records, reference)
    if to_stdout:
        print(json.dumps(summary, indent=2, sort_keys=True))
        return 0
    (args.out / REPLAY_SUMMARY_FILE).write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    shown = {k: v for k, v in summary.items() if k != "by_collection"}
    print(json.dumps(shown, indent=2, sort_keys=True))
    return 0


FLAG_QUOTA = {"amount": 35, "table_row": 35, "person": 20, "id": 10}


def _document_view(stored: StoredDocument, reader: Any, setup: ReplaySetup) -> tuple[str, bool, list, list, dict]:
    from connectors.sharepoint import facts_coverage as coverage
    from connectors.sharepoint.facts_extraction import _approx_tokens

    nodes, edges, _ = rebuild_facts(stored.claims, reader.aliases_for(stored.file_id))
    text, truncated = replay_text(
        stored.chunks,
        max_doc_chars=setup.max_doc_chars,
        system_prompt_tokens=_approx_tokens(setup.system_prompt),
        max_prompt_tokens=setup.max_prompt_tokens,
    )
    return text, truncated, nodes, edges, coverage.coverage_manifest(text, nodes, edges)


def proportional_quota(total: int, pool: Mapping[str, int]) -> dict[str, int]:
    size = sum(pool.values())
    if not size:
        return {kind: 0 for kind in pool}
    exact = {kind: total * n / size for kind, n in pool.items()}
    quota = {kind: int(share) for kind, share in exact.items()}
    for kind in sorted(exact, key=lambda k: exact[k] - quota[k], reverse=True)[: total - sum(quota.values())]:
        quota[kind] += 1
    return quota


def flags_draw(args: argparse.Namespace) -> int:
    import random

    from connectors.sharepoint.facts_exclusions import path_is_excluded

    reader = StoredReader(args.dsn, timeout_ms=args.statement_timeout_ms, max_scan_rows=args.max_scan_rows)
    setup = replay_setup(reader, args)
    documents = reader.documents(args.collection)
    if args.sample > 1:
        documents = [
            d for d in documents if int(hashlib.sha256(str(d["file_id"]).encode()).hexdigest(), 16) % args.sample == 0
        ]
    ledger = reader.ledger()
    excludes = reader.exclude_paths()
    excluded_files = {f for f in args.exclude_files.split(",") if f}
    eligible = [
        d
        for d in documents
        if str(d["file_id"]) not in excluded_files
        and ledger.get(str(d["file_id"]), {}).get("status", "done" if not ledger else "") == "done"
        and not path_is_excluded(
            d.get("path"), excludes.get(ledger.get(str(d["file_id"]), {}).get("connection_id", ""), [])
        )
    ]
    quota = (
        {kind: int(n) for kind, n in (item.split("=") for item in args.quota.split(","))} if args.quota else FLAG_QUOTA
    )
    pool: dict[str, list[str]] = {kind: [] for kind in quota}
    documents_used = 0
    skipped_truncated = 0
    for number, start in enumerate(range(0, len(eligible), args.batch)):
        if start and args.pause_ms:
            time.sleep(args.pause_ms / 1000)
        if args.progress and number % args.progress == 0:
            print(f"flags: {start}/{len(eligible)} files", file=sys.stderr, flush=True)
        for stored in reader.batch(eligible[start : start + args.batch]):
            if not stored.claims or not stored.chunks:
                continue
            _, truncated, _, _, manifest = _document_view(stored, reader, setup)
            if truncated:
                skipped_truncated += 1
                continue
            documents_used += 1
            for flag in manifest["flags"]:
                if flag["kind"] in pool:
                    pool[flag["kind"]].append(f"{stored.file_id}:{flag['start']}:{flag['end']}:{flag['kind']}")
    if args.total:
        quota = proportional_quota(args.total, {kind: len(found) for kind, found in pool.items()})
    chooser = random.Random(args.seed)
    drawn = []
    for kind, wanted in quota.items():
        candidates = sorted(pool[kind])
        drawn += chooser.sample(candidates, min(wanted, len(candidates)))
    print(
        json.dumps(
            {
                "seed": args.seed,
                "sample_one_in": max(1, args.sample),
                "files_eligible": len(eligible),
                "documents_used": documents_used,
                "documents_skipped_truncated": skipped_truncated,
                "pool": {kind: len(found) for kind, found in pool.items()},
                "quota": quota,
                "files_excluded": len(excluded_files),
                "flags": drawn,
            },
            indent=2,
        )
    )
    return 0


def flags_recheck(args: argparse.Namespace) -> int:
    reader = StoredReader(args.dsn, timeout_ms=args.statement_timeout_ms, max_scan_rows=args.max_scan_rows)
    setup = replay_setup(reader, args)
    wanted = [flag.split(":") for flag in args.ids.split(",") if flag]
    rows = {str(r["file_id"]): r for r in reader.documents_by_id(sorted({w[0] for w in wanted}))}
    stored_of = {s.file_id: s for s in reader.batch([rows[w[0]] for w in wanted if w[0] in rows])}
    out: list[dict[str, Any]] = []
    for file_id, start, end, kind in wanted:
        stored = stored_of.get(file_id)
        if stored is None:
            out.append({"flag": f"{file_id}:{start}:{end}:{kind}", "survives": None})
            continue
        _, _, _, _, manifest = _document_view(stored, reader, setup)
        survives = any(
            f["kind"] == kind and int(f["start"]) < int(end) and int(start) < int(f["end"]) for f in manifest["flags"]
        )
        out.append(
            {
                "flag": f"{file_id}:{start}:{end}:{kind}",
                "survives": survives,
                "tabular_export": bool(manifest.get("tabular_export")),
            }
        )
    print(json.dumps(out, indent=2))
    return 0


def _clip(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _fact_line(fact: Mapping[str, Any]) -> str:
    name = fact.get("id") or f"{fact.get('src')} -{fact.get('type')}-> {fact.get('dst')}"
    attrs = json.dumps(fact.get("attrs") or {}, ensure_ascii=False, default=str)
    quotes = " | ".join(_clip(e.get("quote") or "", 120) for e in fact.get("evidence") or [])
    return f"    {name} {_clip(attrs, 200)} q: {quotes}"


def flags_show(args: argparse.Namespace) -> int:
    from connectors.sharepoint import facts_coverage as coverage
    from connectors.sharepoint.facts_ontology import render_ontology

    reader = StoredReader(args.dsn, timeout_ms=args.statement_timeout_ms, max_scan_rows=args.max_scan_rows)
    setup = replay_setup(reader, args)
    wanted = [flag.split(":") for flag in args.ids.split(",") if flag]
    if args.ontology:
        print(render_ontology(setup.models))
    rows = {str(r["file_id"]): r for r in reader.documents_by_id(sorted({w[0] for w in wanted}))}
    stored_of = {s.file_id: s for s in reader.batch([rows[w[0]] for w in wanted if w[0] in rows])}
    for file_id, start, end, kind in wanted:
        stored = stored_of.get(file_id)
        print(f"=== {file_id}:{start}:{end}:{kind}")
        if stored is None:
            print("  (document not found)")
            continue
        text, _, nodes, edges, manifest = _document_view(stored, reader, setup)
        units = coverage.segment(text)
        unit = next((u for u in units if u.start <= int(start) and int(end) <= u.end), None)
        print(f"  token: {_clip(text[int(start) : int(end)], 200)}")
        if unit is not None:
            print(f"  unit ({unit.kind}): {_clip(text[unit.start : unit.end], args.unit_chars)}")
            if unit.table is not None:
                header = next((u for u in units if u.kind == "header" and u.table == unit.table), None)
                if header is not None:
                    quoted = quoted_headers(text, [*nodes, *edges]).get(int(unit.table), False)
                    print(f"  header (quoted={quoted}): {_clip(text[header.start : header.end], 300)}")
        window = text[unit.start : unit.end] if unit is not None else text[int(start) : int(end)]
        words = {coverage.slugify(w) for w in window.split() if len(w) > 2}
        numbers = set(coverage.numbers_in(coverage.normalise_text(window)))
        related = []
        for fact in [*nodes, *edges]:
            spans = [
                sp for e in fact.get("evidence") or [] for sp in coverage._quote_spans(text, str(e.get("quote") or ""))
            ]
            overlaps = unit is not None and any(a < unit.end and unit.start < b for a, b in spans)
            blob = (
                json.dumps(fact.get("attrs") or {}, default=str)
                + " "
                + str(fact.get("id") or fact.get("src") or "")
                + " "
                + str(fact.get("dst") or "")
            )
            shares = bool(numbers & set(coverage.numbers_in(coverage.normalise_text(blob)))) or any(
                w and w != "x" and len(w) > 3 and w in coverage.slugify(blob) for w in words
            )
            if overlaps or shares:
                related.append((not overlaps, fact))
        print(
            f"  document facts: {len(nodes)} nodes, {len(edges)} edges; related shown: {min(len(related), args.facts)}"
        )
        for _, fact in sorted(related, key=lambda r: r[0])[: args.facts]:
            print(_fact_line(fact))
    return 0


BUNDLED = (
    "connectors/sharepoint/facts_coverage.py",
    "connectors/sharepoint/facts_table_reask.py",
    "connectors/sharepoint/facts_second_pass.py",
    "scripts/eval/coverage_check.py",
)
RUNNER = """import importlib, sys, types
for name, source in {sources!r}:
    module = types.ModuleType(name)
    module.__file__ = "<bundled " + name + ">"
    sys.modules[name] = module
    exec(compile(source, module.__file__, "exec"), module.__dict__)
    parent, _, child = name.rpartition(".")
    setattr(importlib.import_module(parent), child, module)
raise SystemExit(sys.modules["scripts.eval.coverage_check"].main(sys.argv[1:]))
"""


def runner_command(coverage_from: Path | None = None) -> int:
    root = Path(__file__).resolve().parents[2]
    files = {path: root / path for path in BUNDLED}
    if coverage_from is not None:
        files["connectors/sharepoint/facts_coverage.py"] = coverage_from
    sources = [(path[: -len(".py")].replace("/", "."), files[path].read_text(encoding="utf-8")) for path in BUNDLED]
    sys.stdout.write(RUNNER.format(sources=sources))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="coverage_check")
    commands = parser.add_subparsers(dest="command", required=True)
    second = commands.add_parser("second-pass", help="a coverage second pass over a pinned build's flagged units")
    second.add_argument("--lock", type=Path, required=True)
    second.add_argument("--out", type=Path, required=True)
    second.add_argument("--dry-run", action="store_true")
    second.add_argument("--provider", choices=("anthropic", "vertex", PROVIDER_SCRIPTED), default="anthropic")
    second.add_argument("--api-key-env", default="")
    second.add_argument("--vertex-project")
    second.add_argument("--vertex-region")
    second.add_argument("--max-usd", type=float, default=0.0)
    second.add_argument("--concurrency", type=int, default=4)
    second.add_argument("--limit", type=int, default=0)
    second.add_argument("--doc", action="append", default=[])
    second.add_argument("--table-relationships", action="store_true")
    second.add_argument("--allow-prompt-drift", action="store_true")
    replay = commands.add_parser(
        "replay", help="the coverage manifest rebuilt read-only from an instance's stored claims"
    )
    replay.add_argument("--dsn", required=True)
    replay.add_argument("--out", type=Path, required=True)
    replay.add_argument("--collection", action="append", default=[])
    replay.add_argument("--limit", type=int, default=0)
    replay.add_argument("--batch", type=int, default=50)
    replay.add_argument("--statement-timeout-ms", type=int, default=5000)
    replay.add_argument("--max-scan-rows", type=int, default=100_000)
    replay.add_argument("--max-doc-chars", type=int, default=0)
    replay.add_argument("--max-prompt-tokens", type=int, default=0)
    replay.add_argument("--pause-ms", type=int, default=0)
    replay.add_argument("--progress", type=int, default=0)
    replay.add_argument("--sample", type=int, default=0)
    replay.add_argument("--profile-kept-nothing", action="store_true")
    replay.add_argument("--only-kept-nothing", action="store_true")
    replay.add_argument("--model", default=REPLAY_MODEL)
    replay.add_argument("--lock", type=Path)
    replay.add_argument("--compare-lock", type=Path)
    replay.add_argument("--table-relationships", action="store_true")
    replay.add_argument("--table-reask", action="store_true")
    replay.add_argument("--table-part-rows", type=int, default=50)
    replay.add_argument("--table-part-chars", type=int, default=10_000)
    replay.add_argument("--reask-max-per-document", type=int, default=2)
    replay.add_argument("--no-second-pass", action="store_true")
    replay.add_argument("--offsets", action="store_true")
    runner = commands.add_parser("runner", help="print a self-contained replay script to pipe into an app container")
    runner.add_argument("--coverage-from", type=Path)
    for name, help_text in (
        ("flags-draw", "draw a fixed-seed sample of flags, ids and offsets only"),
        ("flags-show", "print the context of chosen flags to stdout, writing nothing"),
        ("flags-recheck", "say for each chosen flag whether the bundled checker still raises it"),
    ):
        sub = commands.add_parser(name, help=help_text)
        sub.add_argument("--dsn", required=True)
        sub.add_argument("--collection", action="append", default=[])
        sub.add_argument("--sample", type=int, default=0)
        sub.add_argument("--seed", type=int, default=1929)
        sub.add_argument("--batch", type=int, default=100)
        sub.add_argument("--pause-ms", type=int, default=0)
        sub.add_argument("--progress", type=int, default=0)
        sub.add_argument("--statement-timeout-ms", type=int, default=5000)
        sub.add_argument("--max-scan-rows", type=int, default=100_000)
        sub.add_argument("--max-doc-chars", type=int, default=0)
        sub.add_argument("--max-prompt-tokens", type=int, default=0)
        sub.add_argument("--model", default=REPLAY_MODEL)
        sub.add_argument("--lock", type=Path)
        sub.add_argument("--table-relationships", action="store_true")
        sub.add_argument("--ids", default="")
        sub.add_argument("--quota", default="")
        sub.add_argument("--total", type=int, default=0)
        sub.add_argument("--exclude-files", default="")
        sub.add_argument("--ontology", action="store_true")
        sub.add_argument("--facts", type=int, default=8)
        sub.add_argument("--unit-chars", type=int, default=500)
    args = parser.parse_args(argv)
    if args.command == "runner":
        return runner_command(args.coverage_from)
    if args.command == "flags-recheck":
        return flags_recheck(args)
    if args.command == "flags-draw":
        return flags_draw(args)
    if args.command == "flags-show":
        return flags_show(args)
    if args.command == "replay":
        return replay_command(args)
    if not args.dry_run and args.provider != PROVIDER_SCRIPTED and args.max_usd <= 0:
        parser.error("a paid second pass needs --max-usd above 0")
    return second_pass_command(args)


if __name__ == "__main__":
    raise SystemExit(main())

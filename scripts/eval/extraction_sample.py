from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from scripts.bench_memory.cost import GenerationLedger
from scripts.eval.company_build import (
    CANONICAL_ID_PREFIX_KEY,
    PROVIDER_SCRIPTED,
    PROVIDERS,
    TABLE_REASK_KEY,
    TABLE_RELATIONSHIPS_KEY,
    TABLE_ROW_EDGES_KEY,
    BuildRefused,
    BuildRequest,
    Document,
    GuardedClient,
    build_client,
    build_reask,
    build_settings,
    document_call_bound,
    document_calls,
    document_estimate,
    document_work,
    import_ontology,
    load_fixture,
    ontology_gate,
    pinned_build,
    reserve_calls,
    table_part_limits,
    table_reask,
    table_relationships,
    table_row_edges,
)
from scripts.eval.extraction_score import score_extraction
from scripts.eval.lock import load_lock, verify_lock
from connectors.sharepoint.facts_table_reask import DEFAULT_MAX_PER_DOCUMENT, DEFAULT_MAX_PER_RUN
from src.llm_pricing import call_cost_usd

SAMPLE_FILE = "sample.jsonl"
SUMMARY_FILE = "summary.json"
RUN_FILE = "run.json"


@dataclass(frozen=True)
class SampleRequest:
    lock: Path
    documents: Path
    max_usd: float
    provider: str
    out: Path
    api_key_env: str | None = None
    base_url: str = "http://127.0.0.1:8765"
    instance_dir: Path = Path(".bench-runs/instance")
    vertex_project: str | None = None
    vertex_region: str | None = None
    command: str = ""
    plan_only: bool = False
    table_relationships: bool | None = None
    table_row_edges: bool | None = None
    table_reask: bool | None = None


class RecordingExtractor:
    def __init__(self, extractor: Any) -> None:
        self._inner = extractor
        self.replies: list[str] = []
        self.calls: list[dict[str, Any]] = []

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def call(self, message: str, **kwargs: Any) -> str:
        reply = self._inner.call(message, **kwargs)
        part = re.search(r'"part": "(\d+ of \d+)"', str(kwargs.get("cache_prefix") or message))
        self.replies.append(reply)
        self.calls.append(
            {
                "call": "first" if message == kwargs.get("cache_prefix", message) else "retry",
                "part": part.group(1) if part else None,
            }
        )
        return reply


def _spaced(text: str) -> str:
    return " ".join(text.split()).casefold()


def _unpiped(text: str) -> str:
    return _spaced(text.replace("|", " "))


def quote_failure_kind(quote: str, text: str) -> str:
    if quote.startswith("<"):
        return "no_quote"
    if quote in text:
        return "in_text_but_rejected"
    if _spaced(quote) and _spaced(quote) in _spaced(text):
        return "spacing_changed"
    if _unpiped(quote) and _unpiped(quote) in _unpiped(text):
        return "pipes_changed"
    return "not_in_text"


def table_stated(fact: Mapping[str, Any], text: str) -> bool:
    name = str(fact.get("object_name") or "")
    lines = text.splitlines()
    in_table = any(line.startswith("|") and name in line for line in lines)
    in_prose = any(not line.startswith(("|", "#")) and name in line for line in lines)
    return bool(name) and in_table and not in_prose


def document_kind(doc_id: str) -> str:
    if re.match(r"(fiscal|fy)", doc_id):
        return "price-list"
    match = re.match(r"([a-z]+-[a-z]+)", doc_id)
    return match.group(1) if match else doc_id


def read_sample_ids(path: Path, documents: Mapping[str, Document]) -> list[str]:
    ids = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not ids:
        raise BuildRefused(f"{path} names no document, so there is nothing to sample")
    unknown = [doc_id for doc_id in ids if doc_id not in documents]
    if unknown:
        raise BuildRefused(f"{path} names documents the lock's company lacks: {', '.join(unknown[:5])}")
    if len(set(ids)) != len(ids):
        raise BuildRefused(f"{path} names a document more than once")
    return ids


def analyse_document(
    document: Document,
    replies: Sequence[str],
    kept: Mapping[str, Any],
    facts: Sequence[Mapping[str, Any]],
    calls: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    from connectors.sharepoint.facts_extraction import parse_streams, verbatim_failures

    attempts = []
    emitted_nodes: list[dict[str, Any]] = []
    emitted_edges: list[dict[str, Any]] = []
    for index, reply in enumerate(replies):
        nodes, edges, parse_errors = parse_streams(reply)
        emitted_nodes += nodes
        emitted_edges += edges
        failures = verbatim_failures(
            [*nodes, *edges], chunk_texts=[document.text], filename=document.name, path=document.name
        )
        attempts.append(
            {
                "call": calls[index]["call"] if calls else ("first" if index == 0 else "retry"),
                "part": calls[index]["part"] if calls else None,
                "reply": reply,
                "facts": len(nodes) + len(edges),
                "parse_errors": parse_errors,
                "failures": [
                    {
                        "type": str(fact.get("type")),
                        "edge": "src" in fact,
                        "quote": quote,
                        "kind": quote_failure_kind(quote, document.text),
                    }
                    for fact, quote in failures
                ],
            }
        )
    raw = score_extraction(facts, [{"doc_id": document.id, "nodes": emitted_nodes, "edges": emitted_edges}])
    final = score_extraction(facts, [{"doc_id": document.id, "nodes": kept["nodes"], "edges": kept["edges"]}])
    raw_missed, final_missed = set(raw["missed"]), set(final["missed"])
    outcomes = []
    for fact in facts:
        if fact["id"] not in final_missed:
            outcome = "kept"
        elif fact["id"] in raw_missed:
            outcome = "not_emitted"
        else:
            outcome = "emitted_then_dropped"
        outcomes.append(
            {
                "fact": fact["id"],
                "relation": fact["relation"],
                "table": table_stated(fact, document.text),
                "outcome": outcome,
            }
        )
    return {
        "doc_id": document.id,
        "kind": document_kind(document.id),
        "attempts": attempts,
        "dropped": kept["dropped"],
        "repaired": kept["repaired"],
        "off_ontology_dropped": int(kept["off_ontology_dropped"]),
        "facts": outcomes,
        "cost_usd": kept["cost_usd"],
    }


def summarise(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    failures: Counter[str] = Counter()
    by_kind: dict[str, Counter[str]] = {}
    facts: Counter[str] = Counter()
    for row in rows:
        for attempt in row["attempts"]:
            for failure in attempt["failures"]:
                key = f"{attempt['call']}:{failure['kind']}"
                failures[key] += 1
                by_kind.setdefault(row["kind"], Counter())[key] += 1
        for fact in row["facts"]:
            where = "table" if fact["table"] else "prose"
            facts[f"{where}:{fact['outcome']}"] += 1
    return {
        "documents": len(rows),
        "dropped": sum(int(row["dropped"]) for row in rows),
        "repaired": sum(int(row["repaired"]) for row in rows),
        "off_ontology_dropped": sum(int(row["off_ontology_dropped"]) for row in rows),
        "quote_failures": dict(sorted(failures.items())),
        "quote_failures_by_document_kind": {kind: dict(sorted(c.items())) for kind, c in sorted(by_kind.items())},
        "truth_facts": dict(sorted(facts.items())),
        "cost_usd": round(sum(float(row["cost_usd"]) for row in rows), 4),
    }


def sample_extraction(
    request: SampleRequest, *, client: Any | None = None, log: Callable[[str], None] = print
) -> dict[str, Any]:
    from connectors.sharepoint.facts_extraction import _Extractor, build_system_prompt, extract_one
    from connectors.sharepoint.facts_ontology import ontology_vocabulary, render_ontology
    from connectors.sharepoint.facts_prompt import (
        DEFAULT_EXTRACTION_PROMPT,
        TABLE_ROW_EDGES_RULE,
        TABLE_ROW_RELATIONSHIPS_RULE,
        prompt_fingerprint,
        resolve_extraction_prompt,
    )
    from scripts.eval.checks import FixedBudget, connect

    lock = load_lock(request.lock)
    verify_lock(lock)
    if request.provider not in PROVIDERS:
        raise BuildRefused(f"provider {request.provider!r} is not one of {', '.join(PROVIDERS)}")
    build = pinned_build(lock)
    fixture = load_fixture(lock)
    documents = {d.id: d for d in fixture.documents}
    ids = read_sample_ids(request.documents, documents)
    extraction_model, _, estimate = build_settings(lock)
    if build.manifest.get("extraction_model") != extraction_model:
        raise BuildRefused(
            f"the pinned build used {build.manifest.get('extraction_model')}, the lock says {extraction_model}"
        )
    relationships = table_relationships(lock) if request.table_relationships is None else request.table_relationships
    row_edges = table_row_edges(lock) if request.table_row_edges is None else request.table_row_edges
    reask = table_reask(lock) if request.table_reask is None else request.table_reask
    built_with = bool(build.manifest.get(TABLE_RELATIONSHIPS_KEY, False))
    built_row_edges = bool(build.manifest.get(TABLE_ROW_EDGES_KEY, False))
    built_canonical_ids = bool(build.manifest.get(CANONICAL_ID_PREFIX_KEY, False))
    limits = table_part_limits(lock)
    parts = None if limits is None else {"max_rows": limits[0], "max_chars": limits[1]}
    if build.manifest.get("extraction_table_parts") != parts:
        raise BuildRefused(
            f"the pinned build split tables at {build.manifest.get('extraction_table_parts')}, the lock says {parts}"
        )
    longest = max(len(documents[doc_id].text) for doc_id in ids)
    rule = TABLE_ROW_EDGES_RULE if row_edges else TABLE_ROW_RELATIONSHIPS_RULE if relationships else ""
    rules_chars = len(DEFAULT_EXTRACTION_PROMPT) + len(rule)
    per_document = document_estimate(rules_chars * 2, longest, extraction_model, estimate)
    reasks = min(len(ids) * DEFAULT_MAX_PER_DOCUMENT, DEFAULT_MAX_PER_RUN) if reask else 0
    total = round(per_document * (document_calls([documents[doc_id] for doc_id in ids], limits) + reasks), 2)
    key = f"${request.api_key_env}" if request.provider == "anthropic" else request.provider
    kinds = Counter(document_kind(doc_id) for doc_id in ids)
    log(
        f"sample-extraction: command=`{request.command}` documents={len(ids)} {dict(sorted(kinds.items()))} "
        f"provider={request.provider} key={key} model={extraction_model} est=${total:.2f} cap=${request.max_usd:.2f}"
        f" table_relationships={'on' if relationships else 'off'} table_row_edges={'on' if row_edges else 'off'}"
        f" table_reask={'on' if reask else 'off'} reask_calls_bound={reasks}"
    )
    scripted = request.provider == PROVIDER_SCRIPTED
    if request.plan_only:
        return {"plan_only": True, "documents": len(ids), "kinds": dict(kinds), "estimate_usd": total}
    if total > request.max_usd and not scripted:
        raise BuildRefused(f"the estimate ${total:.2f} is over the cap ${request.max_usd:.2f}; raise --max-usd")

    prompt_text, origin = resolve_extraction_prompt()
    if origin != "builtin":
        raise BuildRefused(f"the extraction prompt in force is the {origin} one; a sample uses the product default")
    driver, _ = connect(request.base_url, request.instance_dir)
    models = import_ontology(driver, build.ontology_text)
    ontology_text = render_ontology(models)
    built = build_system_prompt(
        prompt_text, ontology_text, table_relationships=built_with, table_row_edges=built_row_edges
    )
    if prompt_fingerprint(built) != build.manifest.get("extraction_prompt_fingerprint"):
        raise BuildRefused(
            f"this stack's extraction prompt has fingerprint {prompt_fingerprint(built)}, the pinned build's is "
            f"{build.manifest.get('extraction_prompt_fingerprint')}; the sample would not repeat the build"
        )
    system = build_system_prompt(
        prompt_text, ontology_text, table_relationships=relationships, table_row_edges=row_edges
    )
    if client is None:
        build_request = BuildRequest(
            lock=request.lock,
            max_usd=request.max_usd,
            provider=request.provider,
            api_key_env=request.api_key_env,
            vertex_project=request.vertex_project,
            vertex_region=request.vertex_region,
        )
        client, call_model = build_client(build_request, extraction_model, fixture)
    else:
        call_model = extraction_model
    budget = FixedBudget(
        max_usd=request.max_usd,
        ledger=GenerationLedger(),
        estimates={"extract": 0.0 if scripted else per_document},
    )
    vocabulary = ontology_vocabulary(models)
    sample_reask = build_reask(models, reask)
    extractor = _Extractor(system_prompt=system, model=call_model, client=GuardedClient(client, require_streams=True))
    facts_by_doc: dict[str, list[Mapping[str, Any]]] = {}
    for fact in fixture.facts:
        for doc in fact.get("docs") or [fact["doc"]]:
            facts_by_doc.setdefault(str(doc), []).append(fact)
    request.out.mkdir(parents=True, exist_ok=True)
    identity: dict[str, Any] = {
        "lock_sha256": lock.sha256,
        "provider": request.provider,
        "model": extraction_model,
        "prompt_fingerprint": prompt_fingerprint(system),
        "table_parts": parts,
    }
    if relationships:
        identity["table_relationships"] = True
    if row_edges:
        identity[TABLE_ROW_EDGES_KEY] = True
    if reask:
        identity[TABLE_REASK_KEY] = True
    run_file = request.out / RUN_FILE
    if run_file.exists() and json.loads(run_file.read_text(encoding="utf-8")) != identity:
        raise BuildRefused(f"{request.out} holds a sample of another lock, provider, model or prompt; use a new --out")
    run_file.write_text(json.dumps(identity, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    path = request.out / SAMPLE_FILE
    earlier = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
    if any("off_ontology_dropped" not in row for row in earlier):
        raise BuildRefused(
            f"{path} holds rows from before the ontology filter, so they can't be resumed; use a new --out"
        )
    done = {str(row["doc_id"]) for row in earlier}
    budget.settle("extract", 0.0, sum(float(row["cost_usd"]) for row in earlier))
    for index, doc_id in enumerate(ids, 1):
        if doc_id in done:
            continue
        document = documents[doc_id]
        recorder = RecordingExtractor(extractor)
        work = document_work(document, limits, sample_reask)
        reserved = reserve_calls(budget, "extract", document_call_bound(work, sample_reask))
        before = extractor.usage_snapshot()
        cost = reserved
        try:
            result = extract_one(recorder, work)
        finally:
            after = extractor.usage_snapshot()
            cost = call_cost_usd(
                model=extraction_model,
                input_tokens=after["input_tokens"] - before["input_tokens"],
                output_tokens=after["output_tokens"] - before["output_tokens"],
                cache_read_tokens=after["cache_read_input_tokens"] - before["cache_read_input_tokens"],
                cache_creation_tokens=after["cache_creation_input_tokens"] - before["cache_creation_input_tokens"],
            )
            budget.settle("extract", reserved, cost)
        canonicalised, off_ontology = ontology_gate(result, vocabulary, built_canonical_ids)
        kept = {
            "off_ontology_dropped": off_ontology,
            **({"ids_canonicalised": canonicalised} if built_canonical_ids else {}),
            "nodes": result.nodes,
            "edges": result.edges,
            "dropped": result.dropped,
            "repaired": result.repaired,
            "cost_usd": cost,
        }
        row = analyse_document(document, recorder.replies, kept, facts_by_doc.get(doc_id, []), recorder.calls)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n")
        log(f"sample: {index}/{len(ids)} {doc_id} dropped={result.dropped} spent=${budget.spent():.3f}")
    selected = set(ids)
    rows = [row for row in map(json.loads, path.read_text(encoding="utf-8").splitlines()) if row["doc_id"] in selected]
    summary = summarise(rows)
    (request.out / SUMMARY_FILE).write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return summary

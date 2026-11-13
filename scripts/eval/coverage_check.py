from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import threading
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

    ontology = yaml.safe_load(ontology_text)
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
    models = ontology_models(build.ontology_text)
    system = build_system_prompt(prompt, render_ontology(models), table_relationships=table_relationships)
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
    from connectors.sharepoint.facts_ontology import drop_off_ontology, ontology_vocabulary
    from scripts.eval.company_build import write_build

    before = [_row(result) for result in results]
    extractor = make_extractor(inputs, args)
    checkpoints = Checkpoints(args.out / CHECKPOINTS_DIR)
    with ThreadPoolExecutor(max_workers=max(1, args.concurrency)) as pool:
        states = list(pool.map(lambda result: second.run(extractor, result, sender=checkpoints.send), results))
    vocabulary = ontology_vocabulary(inputs.models)
    off_ontology = sum(drop_off_ontology(result, vocabulary) for result in results)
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
    args = parser.parse_args(argv)
    if not args.dry_run and args.provider != PROVIDER_SCRIPTED and args.max_usd <= 0:
        parser.error("a paid second pass needs --max-usd above 0")
    return second_pass_command(args)


if __name__ == "__main__":
    raise SystemExit(main())

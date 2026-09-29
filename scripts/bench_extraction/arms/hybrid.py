"""A2 -- GLiNER finds and anchors spans; the LLM only asserts edges/attrs.

The LLM NEVER retypes a quote. It cites `span_id` against a catalogue, and
this module resolves the citation back to GLiNER's sliced text. Quotes are
most of the output, and output is the larger half of the bill.
"""

from __future__ import annotations

import json
import time
from typing import Any

from scripts.bench_extraction.arms.base import ArmResult
from scripts.bench_extraction.arms.gliner import GlinerArm
from scripts.bench_extraction.corpus import Document
from scripts.bench_extraction.ontology import GlinerSchema

_HYBRID_RULES = """\
You are given a CATALOGUE of verified spans already extracted from one
document, each with an id, an entity type and the exact sentence it came
from. Your job is ONLY to assert relationships and attributes between them.

Output two JSONL streams and nothing else:

NODES
{"id": "...", "type": "...", "attrs": {...}, "evidence": [{"span_id": "s3"}]}
EDGES
{"src": "...", "type": "...", "dst": "...", "attrs": {}, "evidence": [{"span_id": "s7"}]}

Rules:
1. NEVER write a quote. Cite a span id. A fact citing an id not in the
   catalogue is discarded.
2. Only the ontology's types. No invented types or attribute names.
3. The cited span must STATE the fact, not merely mention its entities.
   Two names in one sentence do not establish a relationship.
4. Uncertain facts are omitted, never hedged.
"""


def _spans(nodes: list[dict]) -> list[tuple[str, dict, dict]]:
    """`(span_id, node, evidence)` for every quote on every node.

    ONE span per (node, quote) pair, not per node. `GlinerArm.run()`
    deduplicates nodes by id and appends EVERY occurrence to that node's
    evidence list, so a node routinely carries several quotes from different
    sentences. Exposing only `evidence[0]` meant the later sentences never
    reached the LLM -- and when the only sentence stating an edge or an
    attribute was one of those, the LLM could neither assert the fact nor
    cite it, and the hybrid arm was blamed for a limit of its own catalogue.

    Rendering and citation resolution share this one enumeration so their
    span ids cannot drift apart.
    """
    out: list[tuple[str, dict, dict]] = []
    for node in nodes:
        for evidence in node.get("evidence") or [{}]:
            out.append((f"s{len(out) + 1}", node, evidence))
    return out


def render_span_catalogue(nodes: list[dict]) -> str:
    return "\n".join(
        f"{span_id}\t{node['type']}\t{node['id']}\t{evidence.get('quote', '')}"
        for span_id, node, evidence in _spans(nodes)
    )


def _span_index(nodes: list[dict]) -> dict[str, dict]:
    return {span_id: evidence for span_id, _node, evidence in _spans(nodes)}


def resolve_span_citations(facts: list[dict], nodes: list[dict]) -> list[dict]:
    """Replace every {"span_id": ...} with the catalogue's sliced evidence.

    A fact citing an unknown span is DROPPED, not repaired -- it is the
    hybrid arm's equivalent of a failed verbatim check.
    """
    index = _span_index(nodes)
    resolved: list[dict] = []
    for fact in facts:
        evidence = []
        ok = True
        for entry in fact.get("evidence") or []:
            found = index.get(str(entry.get("span_id")))
            if found is None:
                ok = False
                break
            evidence.append({"doc_id": found["doc_id"], "quote": found["quote"]})
        if ok and evidence:
            resolved.append({**fact, "evidence": evidence})
    return resolved


def merge_node_citations(base_nodes: list[dict], resolved_facts: list[dict]) -> list[dict]:
    """Merge validly-cited LLM NODES facts onto GLiNER's node set, by `id`.

    This is a merge, not a swap: `base_nodes` (GLiNER's anchored spans) is
    the floor, and a GLiNER node the LLM never re-cited is still returned
    unchanged. Asserting attributes is precisely the LLM's job here -- the
    system prompt invites it, and it is the expected way to recover
    attributes for the multi-node-per-type cases `GlinerArm.run()`
    deliberately skips -- so citing only a subset of the catalogue in a
    non-empty `NODES` stream is the *normal* case, not a failure one.

    `resolved_facts` must already have passed through
    `resolve_span_citations` (an unresolvable citation was dropped there,
    not repaired). Only a fact's `attrs` are taken here: its resolved
    `evidence` names whatever span the LLM cited to justify the attribute,
    which need not be -- and need not even mention -- the node's own
    anchoring quote, so a merged node keeps GLiNER's original evidence
    untouched. A fact whose `id` matches no GLiNER node is dropped: this
    arm never manufactures a node the span pass didn't anchor.
    """
    facts_by_id = {fact["id"]: fact for fact in resolved_facts if fact.get("id") is not None}
    merged: list[dict] = []
    for node in base_nodes:
        fact = facts_by_id.get(node.get("id"))
        if fact is None:
            merged.append(node)
            continue
        merged.append({**node, "attrs": {**(node.get("attrs") or {}), **(fact.get("attrs") or {})}})
    return merged


class HybridArm:
    name = "A2"

    def __init__(self, *, schema: GlinerSchema, gliner_model: Any, client: Any, model: str, ontology_text: str) -> None:
        self._gliner = GlinerArm(schema=schema, model=gliner_model)
        self._client = client
        self._model = model
        self._system = _HYBRID_RULES + "\n\nThe ontology (authoritative):\n\n```\n" + ontology_text + "\n```\n"

    def run(self, doc: Document) -> ArmResult:
        # `_reply_text` is production's own content-block-to-string reducer
        # (`src.anonymization_ner`, also what `_Extractor.call()` uses for
        # A0) -- imported rather than re-walking `response.content` here,
        # so a reply split across more than one text block still parses:
        # it joins blocks with "\n", which a bare `"".join(...)` would not,
        # and a multi-block reply could otherwise fuse the "EDGES" header
        # onto the previous block's last JSON line.
        from src.anonymization_ner import _reply_text

        started = time.perf_counter()
        spans = self._gliner.run(doc)
        catalogue = render_span_catalogue(spans.nodes)

        response = self._client.messages.create(
            model=self._model,
            max_tokens=4096,
            # SAME caching posture as A0. `_Extractor` puts an ephemeral
            # breakpoint on its system prompt -- production calls that "the
            # single largest cost lever this stage has" -- and this arm's
            # system message is likewise byte-identical across documents.
            # Granting A0 a cache and denying it to A2 would inflate A2's
            # cost against a bar that is a RATIO of A0's, failing the arm for
            # a harness reason rather than a modelling one.
            system=[{"type": "text", "text": self._system, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": f"CATALOGUE\n{catalogue}\n"}],
        )
        nodes, edges = _parse_streams(_reply_text(response))
        usage = response.usage

        return ArmResult(
            nodes=merge_node_citations(spans.nodes, resolve_span_citations(nodes, spans.nodes)),
            edges=resolve_span_citations(edges, spans.nodes),
            input_tokens=int(getattr(usage, "input_tokens", 0) or 0),
            output_tokens=int(getattr(usage, "output_tokens", 0) or 0),
            cache_read_tokens=int(getattr(usage, "cache_read_input_tokens", 0) or 0),
            cache_creation_tokens=int(getattr(usage, "cache_creation_input_tokens", 0) or 0),
            calls=1,
            seconds=time.perf_counter() - started,
            model=self._model,
        )


def _parse_streams(text: str) -> tuple[list[dict], list[dict]]:
    nodes: list[dict] = []
    edges: list[dict] = []
    bucket = None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped == "NODES":
            bucket = nodes
            continue
        if stripped == "EDGES":
            bucket = edges
            continue
        if not stripped or bucket is None:
            continue
        try:
            bucket.append(json.loads(stripped))
        except json.JSONDecodeError:
            continue
    return nodes, edges

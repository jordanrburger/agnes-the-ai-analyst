"""Jev (TypeSafe AI) as a post-processing stage over an extraction ArmResult.

PORTABLE CORE. This file imports only the extraction bench's own types and the
TypeSafe SDK -- no paths, no keys, no I/O -- so porting it to Agnes is copying
it to `scripts/bench_extraction/stages/jev.py`. See README.md.

Jev cannot extract: it has no spans and nothing to anchor. It judges candidates
an extractor already produced, in two roles:

  gate        drop an edge the document it was cited from does not state
  adjudicate  merge entity ids that name the same real-world entity

Both are pure functions of an `ArmResult` plus Jev's verdicts, so a stage can
sit behind any arm and be scored by the bench's unchanged `score()`.
"""

from __future__ import annotations

import asyncio
import itertools
import re
import time
from collections import Counter
from dataclasses import replace
from typing import Any

from scripts.bench_extraction.arms.base import ArmResult
from scripts.bench_extraction.corpus import Document

#: Pinned. `jev-latest` moves; a benchmark against a moving model is drift.
MODEL = "jev-1.13.0"

#: The ontology gives relations a name and endpoint types, never a definition,
#: so this one literal gloss per relation is the entire meaning Jev receives.
#: Derived from name + endpoint types only -- nothing the extractor did not see.
GLOSS = {
    "worked_on": "{s} worked on the {d} engagement",
    "for_client": "the {s} engagement was carried out for the client {d}",
    "owned_by": "{s} is owned by {d}",
    "of_type": "the {s} engagement is an instance of the service offering {d}",
    "in_industry": "{s} operates in the {d} industry",
    "has_skill": "{s} has the skill {d}",
    "used_tool": "the {s} engagement used the tool {d}",
    "uses_technology": "{s} uses the technology {d}",
    "has_finding": 'the {s} engagement produced the finding "{d}"',
    "part_of": "the document {s} belongs to the {d} engagement",
}

#: Provenance, not content. "Does this text state it is evidenced by this
#: document?" has no right answer, so these pass through the gate untouched.
META = {"evidenced_by", "possible_duplicate_of"}

#: Three-level adjudication scale, lowest first. Jev returns a Score in
#: LEVEL-INDEX space (0..n-1), not 0..1 -- map with `score / (len - 1)`.
SAME_ENTITY_LEVELS = [
    "Different real-world entities.",
    "Unclear from the information given.",
    "The same real-world entity.",
]


# --------------------------------------------------------------------------
# shared helpers
# --------------------------------------------------------------------------


def edge_key(edge: dict) -> str:
    """The bench scorer's edge identity, (src, type, dst), as one string."""
    return f"{edge.get('src')}|{edge.get('type')}|{edge.get('dst')}"


def _rows_by_id(result: ArmResult) -> dict[str, list[dict]]:
    rows: dict[str, list[dict]] = {}
    for node in result.nodes:
        if node.get("id"):
            rows.setdefault(node["id"], []).append(node)
    return rows


def entity_name(result: ArmResult, node_id: str | None) -> str:
    """A node's readable name, falling back to its id slug turned into words."""
    for node in _rows_by_id(result).get(node_id or "", []):
        attrs = node.get("attrs") or {}
        name = attrs.get("name") or attrs.get("text") or attrs.get("title")
        if name:
            return name
    return re.sub(r"[-_]+", " ", (node_id or "").split(":", 1)[-1])


# --------------------------------------------------------------------------
# role 1: the edge gate
# --------------------------------------------------------------------------


def edge_claims(result: ArmResult, docs: list[Document]) -> list[dict]:
    """One plain-language claim per unique edge, with the document it was cited from.

    Judged against the CITED document, not the corpus: that makes this an
    evidence gate, consistent with the production verbatim gate. A true fact
    cited from a document that does not state it is dropped, not re-cited.

    PRECONDITION: pass a single document's result. One claim is built per edge
    key, against the key's FIRST cited document, and `apply_gate` applies that
    verdict to every row sharing the key. On a corpus-merged result, a key that
    several documents cite is judged against only the first -- so an edge that
    document A does not state but document B does is dropped. The bench's
    adapter gates per document, which is per-citation by construction. The
    spike's recorded run gated the merged result: 4 of its 41 keys cited more
    than one document, and per-citation gating scores it 0.421 edge F1 rather
    than the recorded 0.429.
    """
    text_of = {d.doc_id: d.text for d in docs}
    seen: set[str] = set()
    claims: list[dict] = []
    for edge in result.edges:
        key = edge_key(edge)
        if key in seen:
            continue
        seen.add(key)
        rel = edge.get("type") or ""
        doc_id = ((edge.get("evidence") or [{}])[0]).get("doc_id")
        template = GLOSS.get(rel, "{s} " + rel.replace("_", " ") + " {d}")
        claims.append(
            {
                "key": key,
                "type": rel,
                "meta": rel in META,
                "claim": template.format(
                    s=entity_name(result, edge.get("src")),
                    d=entity_name(result, edge.get("dst")),
                ),
                "document": text_of.get(doc_id, ""),
            }
        )
    return claims


def gate_questions() -> dict[str, Any]:
    from typesafe_sdk import Choice, Noul

    return {
        "supported": Noul(
            instructions=(
                "Does the document state that the claim is true? Two entities "
                "appearing in the same sentence is not enough: the document must "
                "say that this specific relationship holds between them."
            ),
            criteria={
                "true": "The document states this relationship holds.",
                "false": "The document does not state it, states something different, or only mentions both entities.",
            },
        ),
        # Measured to add nothing (it scores below Haiku alone). Kept only so a
        # re-run asks Jev exactly what the recorded spike asked.
        "status": Choice(
            instructions="How does the document present the claim?",
            criteria={
                "asserted": "Stated as a present or past fact.",
                "hypothetical": "Proposed, planned, possible, recommended or conditional.",
                "negated": "The document says it is not the case.",
                "not_stated": "The document does not address this relationship.",
            },
        ),
    }


def apply_gate(result: ArmResult, verdicts: dict[str, dict], threshold: float = 0.5) -> ArmResult:
    """Keep edges Jev judged supported at or above `threshold`.

    Meta edges and edges Jev never judged are KEPT: a gate that silently drops
    what it was not asked about would score as a precision gain it did not earn.
    """

    def keep(edge: dict) -> bool:
        if (edge.get("type") or "") in META:
            return True
        verdict = verdicts.get(edge_key(edge))
        return verdict is None or not verdict.get("ok", True) or verdict["supported"] >= threshold

    return replace(result, edges=[e for e in result.edges if keep(e)])


# --------------------------------------------------------------------------
# role 2: entity adjudication
# --------------------------------------------------------------------------


def entity_card(result: ArmResult, node_id: str, max_mentions: int = 3) -> dict:
    """What Jev sees of one entity. Deliberately NOT its id: ids are the
    extractor's own slugs of the name, and would let Jev match on spelling
    rather than on meaning."""
    rows = _rows_by_id(result).get(node_id, [])
    attrs: dict[str, Any] = {}
    mentions: list[str] = []
    for row in rows:
        for name, value in (row.get("attrs") or {}).items():
            attrs.setdefault(name, value)
        for evidence in row.get("evidence") or []:
            quote = evidence.get("quote")
            if quote and quote not in mentions:
                mentions.append(quote)
    return {
        "type": rows[0].get("type") if rows else None,
        "name": entity_name(result, node_id),
        "attributes": {k: v for k, v in attrs.items() if k not in ("name", "text", "title")},
        "mentions": mentions[:max_mentions],
    }


def entity_pairs(result: ArmResult) -> list[dict]:
    """Every pair of same-type entity ids. No blocking: a blocking heuristic
    would decide which merges are even possible before Jev is asked."""
    by_type: dict[str, list[str]] = {}
    for node_id, rows in _rows_by_id(result).items():
        by_type.setdefault(rows[0].get("type") or "", []).append(node_id)
    pairs = []
    for ids in by_type.values():
        for a, b in itertools.combinations(sorted(ids), 2):
            pairs.append(
                {
                    "key": f"{a}||{b}",
                    "a": a,
                    "b": b,
                    "state": {
                        "entity_a": entity_card(result, a),
                        "entity_b": entity_card(result, b),
                    },
                }
            )
    return pairs


def adjudication_questions() -> dict[str, Any]:
    from typesafe_sdk import Score

    return {
        "same_entity": Score(
            instructions=(
                "Do entity_a and entity_b refer to the same real-world entity? "
                "Use their names, attributes and the sentences each was mentioned in."
            ),
            criteria=SAME_ENTITY_LEVELS,
        )
    }


def same_entity_score(raw_score: float) -> float:
    """Map Jev's level-index Score (0..n-1) onto 0..1."""
    return float(raw_score) / (len(SAME_ENTITY_LEVELS) - 1)


def merge_map(
    result: ArmResult, pair_verdicts: dict[str, dict], threshold: float = 0.75, linkage: str = "single"
) -> dict[str, str]:
    """`{id: canonical_id}` for every id that merges into another.

    Pairs judged same are joined greedily, most-confident first.

    `linkage="single"` (the pre-registered default) joins two clusters on ANY
    same-judged pair between them -- plain union-find. That chains: an id Jev
    judges the same as both A and B pulls A and B together even when Jev judged
    A and B different. On the planted corpus it collapsed two clients'
    engagements through one ambiguous id.

    `linkage="complete"` joins two clusters only if EVERY cross pair was judged
    same, so a single ambiguous id can no longer bridge entities Jev itself
    kept apart. It is the textbook fix for single-linkage chaining, and was
    chosen AFTER seeing that failure -- a diagnosis, not a pre-registered result.

    Survivor, fixed before the spike ran: the most-mentioned spelling across
    nodes and edge endpoints, ties to the longest, then alphabetical.
    """
    if linkage not in ("single", "complete"):
        raise ValueError(f"unknown linkage {linkage!r}; use 'single' or 'complete'")
    judged = {k: v for k, v in pair_verdicts.items() if v.get("ok", True)}

    def same(a: str, b: str) -> bool:
        verdict = judged.get(f"{min(a, b)}||{max(a, b)}")
        return verdict is not None and verdict["same"] >= threshold

    parent: dict[str, str] = {}
    members: dict[str, set[str]] = {}

    def find(x: str) -> str:
        while parent.get(x, x) != x:
            x = parent[x]
        return x

    for _score, key in sorted(((v["same"], k) for k, v in judged.items() if v["same"] >= threshold), reverse=True):
        a, b = key.split("||")
        ra, rb = find(a), find(b)
        if ra == rb:
            continue
        cluster_a, cluster_b = members.get(ra, {ra}), members.get(rb, {rb})
        if linkage == "complete" and not all(same(x, y) for x in cluster_a for y in cluster_b):
            continue
        parent[rb] = ra
        members[ra] = cluster_a | cluster_b
        members.pop(rb, None)

    mentions = Counter(n.get("id") for n in result.nodes)
    for edge in result.edges:
        mentions.update([edge.get("src"), edge.get("dst")])

    mapping: dict[str, str] = {}
    for cluster in members.values():
        if len(cluster) < 2:
            continue
        canonical = min(cluster, key=lambda m: (-mentions[m], -len(m), m))
        mapping.update({m: canonical for m in cluster if m != canonical})
    return mapping


def apply_merges(result: ArmResult, mapping: dict[str, str]) -> ArmResult:
    """Rewrite node ids and edge endpoints through `mapping`.

    An edge between two ids that turn out to be ONE entity no longer relates two
    things -- `a possible_duplicate_of b`, once a and b merge, would claim an
    entity is a duplicate of itself -- so it is dropped. An edge that was a
    self-loop before merging is the extractor's and is left alone. Any other
    duplicates the rewrite creates stay in place: the bench scorer deduplicates
    by key.
    """

    def canon(node_id: Any) -> Any:
        return mapping.get(node_id, node_id)

    edges = []
    for edge in result.edges:
        src, dst = canon(edge.get("src")), canon(edge.get("dst"))
        if src == dst and edge.get("src") != edge.get("dst"):
            continue
        edges.append({**edge, "src": src, "dst": dst})
    nodes = [
        {**n, "id": mapping[n["id"]], "merged_from": n.get("merged_from", n["id"])} if n.get("id") in mapping else n
        for n in result.nodes
    ]
    return replace(result, nodes=nodes, edges=edges)


# --------------------------------------------------------------------------
# calling Jev
# --------------------------------------------------------------------------


async def judge(
    client: Any,
    items: list[dict],
    *,
    state: Any,
    questions: dict[str, Any],
    parse: Any,
    model: str = MODEL,
    concurrency: int = 8,
    on_result: Any = None,
) -> dict[str, dict]:
    """Ask Jev the same questions about every item, `concurrency` at a time.

    `state(item)` builds what Jev reads; `parse(answers)` turns the raw answer
    dict into the fields a caller keeps. A failed call is recorded as
    `{"ok": False, "error": ...}` rather than raised, so one bad item cannot
    lose a whole paid run -- and callers treat it as "not judged", never as a
    verdict either way.
    """
    sem = asyncio.Semaphore(concurrency)
    out: dict[str, dict] = {}

    async def one(item: dict) -> None:
        async with sem:
            t0 = time.perf_counter()
            try:
                res = await client.system_one(state(item), questions, model=model)
                dumped = res.model_dump(mode="json")
                rec = {
                    "key": item["key"],
                    "ok": True,
                    "latency_s": time.perf_counter() - t0,
                    "model": dumped.get("model"),
                    "usage": dumped.get("usage"),
                    **parse(dumped["answers"]),
                }
            except Exception as exc:  # noqa: BLE001 - recorded, never raised: see docstring
                rec = {
                    "key": item["key"],
                    "ok": False,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            out[item["key"]] = rec
            if on_result is not None:
                on_result(rec)

    await asyncio.gather(*(one(i) for i in items))
    return out


def parse_gate(answers: dict) -> dict:
    return {
        "supported": answers["supported"]["noul"],
        "status": answers["status"]["choice"],
        "status_probs": answers["status"].get("probabilities"),
    }


def parse_adjudication(answers: dict) -> dict:
    raw = answers["same_entity"]["score"]
    return {
        "raw_score": raw,
        "same": same_entity_score(raw),
        "legend": answers["same_entity"].get("legend"),
        "probabilities": answers["same_entity"].get("probabilities"),
    }

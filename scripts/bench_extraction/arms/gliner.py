"""A1 -- GLiNER only. Zero model tokens; quotes sliced, never regenerated.

Fed CHUNK-BY-CHUNK, not whole documents: a 3,200-char chunk fits the
4,096-token window in one forward pass, and a quote sliced from a chunk is
trivially a substring of it (spec 5.2). Every per-chunk state (which entity
spans exist, which node types are present) is rebuilt from scratch at the
top of the chunk loop and never carried into the next chunk -- a stale
carry-over is exactly how one chunk's answer ends up stamped on another
chunk's node (see the `run()` docstring below).
"""

from __future__ import annotations

import re
import time
from typing import Any

from scripts.bench_extraction.arms.base import ArmResult
from scripts.bench_extraction.corpus import Document
from scripts.bench_extraction.ontology import GlinerSchema
from scripts.bench_extraction.score import slug

#: A sentence terminator optionally followed by a CLOSING QUOTATION MARK,
#: still required to precede whitespace or end-of-string. A plain
#: `(?<=[.!?])\s` test (the brief's original) misses this: every
#: client-feedback document in the planted corpus is a testimonial shaped
#: EXACTLY as `'...before we signed." -- Corundum Foods, CFO'` -- the period
#: is immediately followed by the closing quote, not whitespace, so the bare
#: pattern never matches inside that file's one real sentence and the
#: "enclosing sentence" balloons to the entire rest of the document.
_SENTENCE_TERMINAL = re.compile(r'[.!?][\'"’”]?(?=\s|$)')

#: A blank line is ALSO a sentence boundary, not just [.!?]. Every planted
#: document opens with a "# Heading" line carrying no terminal punctuation at
#: all -- without this, an entity found in the heading (a client's own name
#: is routinely restated there) pulls the first real sentence of the BODY
#: into the same "sentence", and vice versa.
_PARAGRAPH_BREAK = re.compile(r"\n[ \t]*\n")

#: Leading run of non-word characters -- e.g. the "# " a markdown heading
#: marker leaves behind once bounded to its own line. Trimmed after bounding:
#: the verbatim gate requires evidence to START with a word character
#: (`src.repositories.facts_pg._is_meaningful_quote`), and formatting markup
#: is not sentence content. (`re.UNICODE` is a no-op on a `str` pattern in
#: Python 3 -- `\w` is already Unicode-aware -- so it is not passed here.)
_LEADING_NON_WORD = re.compile(r"^[^\w]+")


def expand_to_sentence(text: str, start: int, end: int) -> str:
    """The enclosing sentence, still a verbatim substring of `text`.

    Ground-truth evidence quotes are sentences, not bare entity names, so a
    bare span would score as valid-but-useless evidence. Bounded by a real
    sentence terminator OR a paragraph break, whichever is nearer, with any
    leading formatting markup trimmed afterwards -- see the module-level
    patterns above for why both refinements are load-bearing against this
    corpus's actual content, not merely defensive.
    """
    left = 0
    for match in _SENTENCE_TERMINAL.finditer(text, 0, start):
        left = match.end()
    for match in _PARAGRAPH_BREAK.finditer(text, 0, start):
        left = max(left, match.end())

    term_match = _SENTENCE_TERMINAL.search(text, end)
    right = term_match.end() if term_match else len(text)
    para_match = _PARAGRAPH_BREAK.search(text, end)
    if para_match:
        right = min(right, para_match.start())

    quote = text[left:right]
    prefix = _LEADING_NON_WORD.match(quote)
    if prefix and prefix.end() < len(quote):
        quote = quote[prefix.end() :]
    return quote.strip()


def valid_endpoints(edge_type: str, src_type: str, dst_type: str, schema: GlinerSchema) -> bool:
    """The ontology types every edge; extract_relations does not. Enforce it."""
    want = schema.endpoints.get(edge_type)
    if want is None:
        return False
    want_src, want_dst = want
    return (want_src in ("*", src_type)) and (want_dst in ("*", dst_type))


def _flatten_attr_record(raw: Any, *, min_confidence: float = 0.0) -> dict[str, str]:
    """`extract_json`'s real return, flattened to `{attr: value}`.

    OBSERVED live against fastino/gliner2.5-multi-v1 (gliner2 2.0.0), NOT
    taken from documentation::

        {"engagement": [{"sow_date":  {"text": "November 3, 2025", "confidence": 0.99},
                         "price_usd": {"text": "$412,000",         "confidence": 0.99}}]}

    Three shapes occur and all three are handled: the node type maps to a
    LIST of records (not a flat mapping -- calling ``.items()`` on it raises
    AttributeError); each attribute value is a ``{"text", "confidence"}``
    dict with a triple-colon field spec, a LIST of such dicts with bare field
    names, or a plain scalar via the fused ``create_schema()`` path.
    """
    if not raw:
        return {}
    records = raw if isinstance(raw, list) else [raw]
    flat: dict[str, str] = {}
    for record in records:
        if not isinstance(record, dict):
            continue
        for attr, value in record.items():
            if isinstance(value, list):
                # The bare-field-name shape wraps each value in a list of
                # candidate {"text","confidence"} dicts; only the top
                # (highest-confidence) candidate is kept -- extract_json has
                # no notion of "these are all valid", so any candidate past
                # the first would just be a lower-confidence duplicate.
                value = value[0] if value else None
            confidence = 1.0
            if isinstance(value, dict):
                confidence = float(value.get("confidence") or 0.0)
                value = value.get("text")
            # A forced-choice API answers every field; the floor is what
            # separates "found it" from "guessed". A plain scalar (the fused
            # create_schema path) carries no confidence and is taken as-is.
            if confidence < min_confidence:
                continue
            if value not in (None, "") and attr not in flat:
                flat[attr] = str(value)
    return flat


def attr_schema_for(node_type: str, schema: GlinerSchema) -> dict[str, list[str]]:
    """The extract_json field spec for one node type, from the ontology.

    `name` is excluded: it is already the entity span, and re-asking for it
    would let the model contradict the span the quote was sliced from.
    """
    fields = [f"{attr}::str::{attr}" for attr in schema.attrs.get(node_type, []) if attr != "name"]
    return {node_type: fields} if fields else {}


#: Confidence floors. `extract_json` is a FORCED-CHOICE extractor: it returns
#: a value for EVERY requested field whether the text supports it or not.
#: Measured on one real chunk with the ontology's 10 engagement attributes,
#: the correct `sow_date` came back at 0.9996 while `end_date` was
#: "Manufacturing industry" at 0.006 and `price_note` was an unrelated clause
#: at 0.0009. Accepting any non-empty value would populate all ten attributes,
#: mostly with garbage, and A1's attribute accuracy would collapse for a
#: HARNESS reason rather than a model one -- using a forced-choice API with no
#: floor measures a misuse of the model, not the model. Entity labels need the
#: same treatment: measured on the real corpus at threshold=0.0, "NetSuite
#: rollout work" came back typed `engagement` at 0.42 in one document -- a
#: plausible near-miss the 0.5 floor correctly removes.
#:
#: `entity_confidence` is plumbed through as `extract_entities`'s own
#: `threshold` kwarg below -- gliner2 defaults that to 0.5 internally, so
#: leaving it unpassed meant everything below 0.5 was already gone before
#: this module ever saw it, and setting `entity_confidence` below 0.5 changed
#: nothing. The code-level check in `run()` is kept alongside it: it is what
#: actually enforces the floor against a test double that ignores the
#: `threshold` kwarg.
#:
#: These are TUNED ON TIER 1, which is the dev set and exists for exactly
#: this; Tier 2 stays held out.
DEFAULT_ENTITY_CONFIDENCE = 0.5
DEFAULT_ATTR_CONFIDENCE = 0.5

#: The one checkpoint this arm is built against (binding constraint:
#: `AutoExtractor` is mandatory -- v2's `GLiNER2.from_pretrained` will not
#: load this boundary checkpoint). Stamped onto every `ArmResult` so a run
#: can always be traced back to the model that produced it (A0 does the same
#: with its own `model` constructor argument).
DEFAULT_MODEL_NAME = "fastino/gliner2.5-multi-v1"


class GlinerArm:
    name = "A1"

    def __init__(
        self,
        *,
        schema: GlinerSchema,
        model: Any,
        device: str = "cpu",
        entity_confidence: float = DEFAULT_ENTITY_CONFIDENCE,
        attr_confidence: float = DEFAULT_ATTR_CONFIDENCE,
        model_name: str = DEFAULT_MODEL_NAME,
    ) -> None:
        self._schema = schema
        self._model = model
        self._device = device
        # Move the model to the requested device if it supports one (the
        # real AutoExtractor is a torch.nn.Module and does; the fakes tests
        # use do not, and `hasattr` keeps this a no-op for them rather than
        # an AttributeError).
        if device and hasattr(model, "to"):
            model.to(device)
        self._entity_confidence = float(entity_confidence)
        self._attr_confidence = float(attr_confidence)
        self._model_name = model_name

    def run(self, doc: Document) -> ArmResult:
        started = time.perf_counter()
        nodes: dict[str, dict] = {}
        edges: list[dict] = []
        calls = 0

        for chunk in doc.chunk_texts:
            # Reset EVERY per-chunk time. `extract_json` is forced-choice --
            # it answers every field of every type it is asked about whether
            # or not that type is actually present -- so a map that survived
            # from an earlier chunk would keep querying (and merging
            # attributes for) a type that chunk no longer has any node of.
            # That is precisely how a chunk-2 answer for "client" landed on
            # a chunk-1 client node in a two-chunk document: the map was
            # declared once outside this loop and never cleared.
            chunk_spans: list[dict] = []

            ents = self._model.extract_entities(
                chunk,
                dict(self._schema.entities),  # name -> description; see module docstring
                threshold=self._entity_confidence,
                include_spans=True,
                include_confidence=True,
            )
            calls += 1
            for ent_type, spans in (ents.get("entities") or {}).items():
                for span in spans:
                    if float(span.get("confidence") or 0.0) < self._entity_confidence:
                        continue
                    node_id = f"{ent_type}:{slug(span['text'])}"
                    chunk_spans.append(
                        {
                            "node_id": node_id,
                            "type": ent_type,
                            "start": span["start"],
                            "end": span["end"],
                            "text": span["text"],
                        }
                    )
                    quote = expand_to_sentence(chunk, span["start"], span["end"])
                    # `name` is set ONLY where the ontology declares it. The
                    # span always drives the node id, but inventing a `name`
                    # on a type that has none (the ontology's `finding` carries
                    # `finding_type`/`text` instead) both violates the ontology
                    # and defeats the scorer: relaxed matching falls through
                    # name -> text -> title, so a fabricated `name` would be
                    # compared against ground truth's `text` and never match.
                    attrs = {"name": span["text"]} if "name" in self._schema.attrs.get(ent_type, []) else {}
                    node = nodes.setdefault(
                        node_id,
                        {"id": node_id, "type": ent_type, "attrs": attrs, "evidence": []},
                    )
                    node["evidence"].append({"doc_id": doc.doc_id, "quote": quote})

            # Typed attributes -- one extract_json call per node TYPE present
            # in THIS CHUNK (chunk_spans is rebuilt every iteration above, so
            # a type absent from this chunk costs nothing), and ONLY when
            # exactly ONE node of that type is present. extract_json returns
            # a single record per type, so with N>1 nodes of one type at most
            # one node's attributes can be right -- broadcasting that record
            # to every node of the type would fabricate attributes on the
            # other N-1 (measured live on sow.md: two engagement nodes both
            # received the client's annual revenue as their own price).
            # Skipping is the correct direction to err in: a missing
            # attribute only costs recall, honestly; a fabricated one costs
            # precision AND pollutes the graph.
            node_ids_by_type: dict[str, set[str]] = {}
            for span in chunk_spans:
                node_ids_by_type.setdefault(span["type"], set()).add(span["node_id"])
            for ent_type, node_ids in node_ids_by_type.items():
                if len(node_ids) != 1:
                    continue
                fields = attr_schema_for(ent_type, self._schema)
                if not fields:
                    continue
                got = self._model.extract_json(chunk, fields, include_confidence=True) or {}
                calls += 1
                values = _flatten_attr_record(got.get(ent_type), min_confidence=self._attr_confidence)
                declared = set(self._schema.attrs.get(ent_type, []))
                (node_id,) = node_ids
                for attr, value in values.items():
                    if attr in declared and attr != "name" and value not in (None, ""):
                        nodes[node_id]["attrs"].setdefault(attr, value)

            rels = self._model.extract_relations(
                chunk, list(self._schema.relations), include_spans=True, include_confidence=True
            )
            calls += 1
            for rel_type, pairs in (rels.get("relation_extraction") or {}).items():
                for pair in pairs:
                    head, tail = pair["head"], pair["tail"]
                    src = self._resolve_endpoint(head, chunk_spans)
                    dst = self._resolve_endpoint(tail, chunk_spans)
                    if src is None or dst is None:
                        continue
                    if not valid_endpoints(rel_type, src["type"], dst["type"], self._schema):
                        continue
                    edges.append(
                        {
                            "src": src["node_id"],
                            "type": rel_type,
                            "dst": dst["node_id"],
                            "attrs": {},
                            "evidence": [
                                {
                                    "doc_id": doc.doc_id,
                                    "quote": expand_to_sentence(
                                        chunk,
                                        min(head["start"], tail["start"]),
                                        max(head["end"], tail["end"]),
                                    ),
                                }
                            ],
                        }
                    )

        return ArmResult(
            nodes=list(nodes.values()),
            edges=edges,
            seconds=time.perf_counter() - started,
            model=self._model_name,
            calls=calls,
        )

    @staticmethod
    def _resolve_endpoint(endpoint: dict, chunk_spans: list[dict]) -> dict | None:
        """Resolve one `extract_relations` head/tail to a span from THIS CHUNK.

        `extract_relations` returns real character offsets for each endpoint,
        and they land in the same coordinate space as the offsets
        `extract_entities` just emitted for this same chunk -- but the two
        calls routinely disagree on the exact boundary (measured on the
        corpus: `has_skill` head "NetSuite implementation experience" against
        an entity span of "NetSuite implementation" -- same text region,
        different length). Maximal character overlap is the correct match
        for that case; exact slug equality is kept only as the fallback for
        the rarer case of a relation endpoint with no offset overlap onto
        any span this chunk actually emitted.
        """
        e_start, e_end = endpoint.get("start"), endpoint.get("end")
        best: dict | None = None
        best_overlap = 0
        if e_start is not None and e_end is not None:
            for span in chunk_spans:
                overlap = min(e_end, span["end"]) - max(e_start, span["start"])
                if overlap > best_overlap:
                    best_overlap = overlap
                    best = span
        if best is not None:
            return best
        target = slug(endpoint.get("text") or "")
        for span in chunk_spans:
            if slug(span["text"]) == target:
                return span
        return None

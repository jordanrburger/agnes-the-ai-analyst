"""A1 -- GLiNER only. Zero model tokens; quotes sliced, never regenerated.

Fed CHUNK-BY-CHUNK, not whole documents: a 3,200-char chunk fits the
4,096-token window in one forward pass, and a quote sliced from a chunk is
trivially a substring of it (spec 5.2).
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
#: is not sentence content.
_LEADING_NON_WORD = re.compile(r"^[^\w]+", re.UNICODE)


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
#: same treatment: the client "Vantable Systems" came back typed
#: `service_offering` at 0.60.
#:
#: These are TUNED ON TIER 1, which is the dev set and exists for exactly this;
#: Tier 2 stays held out. Both values are reported in the run metadata so a
#: result can never be read without the floor that produced it.
DEFAULT_ENTITY_CONFIDENCE = 0.5
DEFAULT_ATTR_CONFIDENCE = 0.5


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
    ) -> None:
        self._schema = schema
        self._model = model
        self._device = device
        self._entity_confidence = float(entity_confidence)
        self._attr_confidence = float(attr_confidence)

    def run(self, doc: Document) -> ArmResult:
        started = time.perf_counter()
        nodes: dict[str, dict] = {}
        edges: list[dict] = []
        types_by_id: dict[str, str] = {}

        for chunk in doc.chunk_texts:
            ents = self._model.extract_entities(
                chunk, list(self._schema.entities), include_spans=True, include_confidence=True
            )
            for ent_type, spans in (ents.get("entities") or {}).items():
                for span in spans:
                    if float(span.get("confidence") or 0.0) < self._entity_confidence:
                        continue
                    node_id = f"{ent_type}:{slug(span['text'])}"
                    types_by_id[node_id] = ent_type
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

            # Typed attributes -- one extract_json per node type PRESENT in
            # this chunk, never per ontology type, so an absent type costs
            # nothing.
            for ent_type in {types_by_id[i] for i in types_by_id}:
                fields = attr_schema_for(ent_type, self._schema)
                if not fields:
                    continue
                got = self._model.extract_json(chunk, fields, include_confidence=True) or {}
                values = _flatten_attr_record(got.get(ent_type), min_confidence=self._attr_confidence)
                declared = set(self._schema.attrs.get(ent_type, []))
                for node_id, node_type in types_by_id.items():
                    if node_type != ent_type or node_id not in nodes:
                        continue
                    for attr, value in values.items():
                        if attr in declared and attr != "name" and value not in (None, ""):
                            nodes[node_id]["attrs"].setdefault(attr, value)

            rels = self._model.extract_relations(
                chunk, list(self._schema.relations), include_spans=True, include_confidence=True
            )
            for rel_type, pairs in (rels.get("relation_extraction") or {}).items():
                for pair in pairs:
                    head, tail = pair["head"], pair["tail"]
                    src_id = self._resolve(head["text"], types_by_id)
                    dst_id = self._resolve(tail["text"], types_by_id)
                    if src_id is None or dst_id is None:
                        continue
                    if not valid_endpoints(rel_type, types_by_id[src_id], types_by_id[dst_id], self._schema):
                        continue
                    edges.append(
                        {
                            "src": src_id,
                            "type": rel_type,
                            "dst": dst_id,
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

        return ArmResult(nodes=list(nodes.values()), edges=edges, seconds=time.perf_counter() - started)

    @staticmethod
    def _resolve(text: str, types_by_id: dict[str, str]) -> str | None:
        target = slug(text)
        for node_id in types_by_id:
            if node_id.split(":", 1)[-1] == target:
                return node_id
        return None

from pathlib import Path

import pytest

from scripts.bench_extraction.arms.gliner import (
    GlinerArm,
    attr_schema_for,
    expand_to_sentence,
    valid_endpoints,
)
from scripts.bench_extraction.corpus import load_corpus
from scripts.bench_extraction.ontology import load_model, render_for_gliner

_ROOT = Path(__file__).resolve().parents[1] / "tests/fixtures/eval/planted_corpus_small"
_YAML = Path(__file__).resolve().parents[1] / "tests/fixtures/eval/ontology.yaml"


def test_expand_to_sentence_returns_the_enclosing_sentence():
    text = "Alpha ships widgets. Vantable Systems operates in Manufacturing. Beta does not."
    start = text.index("Vantable")
    got = expand_to_sentence(text, start, start + len("Vantable Systems"))
    assert got == "Vantable Systems operates in Manufacturing."
    assert got in text  # the whole point: still a verbatim substring


def test_expand_to_sentence_treats_terminal_punctuation_before_a_closing_quote_as_a_boundary():
    """Divergence from the brief: a bare `(?<=[.!?])\\s` test never matches
    inside a testimonial shaped like the real planted corpus's
    client-feedback docs -- the period is immediately followed by a closing
    quote, not whitespace -- so the "sentence" swallowed the entire rest of
    the document. Reproduced against
    tests/fixtures/eval/planted_corpus_small/.../client-feedback.md."""
    text = (
        "# Corundum Foods — Client Feedback\n\n"
        '"The due diligence team gave us a clear-eyed view of the technology risk before we signed." '
        "— Corundum Foods, CFO\n"
    )
    start = text.index("due diligence")
    got = expand_to_sentence(text, start, start + len("due diligence"))
    assert got == 'The due diligence team gave us a clear-eyed view of the technology risk before we signed."'
    assert got in text


def test_expand_to_sentence_does_not_pull_a_markdown_heading_marker_into_the_quote():
    """Divergence from the brief: every planted document opens with a
    "# Heading" line with no terminal punctuation, so an entity found there
    (a client's own name is routinely restated in the heading) had no
    preceding boundary and pulled the ENTIRE rest of the document in too --
    starting with "#", which fails the verbatim gate's meaningfulness floor
    (`facts_pg._is_meaningful_quote` requires a leading word character)."""
    text = (
        "# Corundum Foods — Client Feedback\n\n"
        '"The due diligence team gave us a clear-eyed view of the technology risk before we signed." '
        "— Corundum Foods, CFO\n"
    )
    start = text.index("Corundum")
    got = expand_to_sentence(text, start, start + len("Corundum Foods"))
    assert got == "Corundum Foods — Client Feedback"
    assert got in text
    assert not got.startswith("#")


def test_endpoint_validation_rejects_a_wrongly_typed_edge():
    schema = render_for_gliner(load_model(_YAML))
    assert valid_endpoints("for_client", "engagement", "client", schema) is True
    assert valid_endpoints("for_client", "person", "client", schema) is False


class _FakeModel:
    """Stands in for AutoExtractor: one entity, one relation, real offsets."""

    def __init__(self, chunk: str):
        self._chunk = chunk
        self._name = chunk.strip().split()[0]

    def extract_entities(self, text, labels, **kw):
        start = text.index(self._name)
        return {
            "entities": {
                "client": [{"text": self._name, "start": start, "end": start + len(self._name), "confidence": 0.9}]
            }
        }

    def extract_relations(self, text, labels, **kw):
        return {"relation_extraction": {}}

    def extract_json(self, text, schema, **kw):
        # Mirrors the REAL observed shape: node type -> LIST of records,
        # each attribute value a {"text", "confidence"} dict.
        return {
            "client": [
                {
                    "revenue_usd_estimate": {"text": "200000000", "confidence": 0.9},
                    "name": {"text": "SHOULD BE IGNORED", "confidence": 0.9},
                }
            ]
        }


def test_attr_schema_is_built_from_the_ontology_fields():
    schema = render_for_gliner(load_model(_YAML))
    built = attr_schema_for("engagement", schema)
    assert "engagement" in built
    assert any(entry.startswith("sow_date::") for entry in built["engagement"])


def test_attribute_floor_drops_a_forced_choice_guess():
    """`extract_json` answers EVERY field regardless of support. Measured live:
    a correct sow_date at 0.9996 beside an `end_date` of "Manufacturing
    industry" at 0.006. Without a floor A1 emits the garbage too."""
    from scripts.bench_extraction.arms.gliner import _flatten_attr_record

    raw = [
        {
            "sow_date": {"text": "November 3, 2025", "confidence": 0.9996},
            "end_date": {"text": "Manufacturing industry", "confidence": 0.006},
        }
    ]
    assert _flatten_attr_record(raw, min_confidence=0.5) == {"sow_date": "November 3, 2025"}
    # No floor keeps both -- which is exactly the failure this guards.
    assert len(_flatten_attr_record(raw, min_confidence=0.0)) == 2
    # A plain scalar carries no confidence and must survive any floor.
    assert _flatten_attr_record([{"sow_date": "November 3, 2025"}], min_confidence=0.9) == {
        "sow_date": "November 3, 2025"
    }


def test_entity_floor_drops_a_low_confidence_span():
    schema = render_for_gliner(load_model(_YAML))
    docs, _ = load_corpus(_ROOT)
    doc = docs[0]

    class _LowConfidence(_FakeModel):
        def extract_entities(self, text, labels, **kw):
            start = text.index(self._name)
            return {
                "entities": {
                    "client": [{"text": self._name, "start": start, "end": start + len(self._name), "confidence": 0.2}]
                }
            }

    kept = GlinerArm(schema=schema, model=_FakeModel(doc.chunk_texts[0]), entity_confidence=0.5).run(doc)
    dropped = GlinerArm(schema=schema, model=_LowConfidence(doc.chunk_texts[0]), entity_confidence=0.5).run(doc)
    assert kept.nodes
    assert dropped.nodes == []


def test_flatten_attr_record_handles_every_observed_shape():
    from scripts.bench_extraction.arms.gliner import _flatten_attr_record

    # triple-colon field spec -> {attr: {"text", "confidence"}}
    assert _flatten_attr_record([{"sow_date": {"text": "November 3, 2025", "confidence": 0.99}}]) == {
        "sow_date": "November 3, 2025"
    }
    # bare field names -> {attr: [{"text", "confidence"}]}
    assert _flatten_attr_record([{"price_usd": [{"text": "$412,000", "confidence": 0.88}]}]) == {
        "price_usd": "$412,000"
    }
    # fused create_schema() path -> plain scalars
    assert _flatten_attr_record([{"sow_date": "November 3, 2025"}]) == {"sow_date": "November 3, 2025"}
    # a bare dict rather than a list, and the empty cases
    assert _flatten_attr_record({"sow_date": {"text": "x"}}) == {"sow_date": "x"}
    assert _flatten_attr_record(None) == {}
    assert _flatten_attr_record([]) == {}


def test_typed_attributes_land_on_the_node():
    docs, _ = load_corpus(_ROOT)
    doc = docs[0]
    schema = render_for_gliner(load_model(_YAML))
    arm = GlinerArm(schema=schema, model=_FakeModel(doc.chunk_texts[0]))
    result = arm.run(doc)
    node = next(n for n in result.nodes if n["type"] == "client")
    # An attribute the ontology declares AND the model returned must land.
    assert node["attrs"].get("revenue_usd_estimate") == "200000000"
    # An attribute the ontology does NOT declare for this type must not.
    assert "sow_date" not in node["attrs"]


def test_name_is_not_invented_on_a_type_that_has_no_name_attr():
    """`finding` is the ontology's only node type without `name`. Inventing
    one there would be scored against ground truth's `text` and never match."""
    schema = render_for_gliner(load_model(_YAML))
    assert "name" not in schema.attrs["finding"]
    assert "name" in schema.attrs["client"]

    docs, _ = load_corpus(_ROOT)
    doc = docs[0]

    class _FindingModel(_FakeModel):
        def extract_entities(self, text, labels, **kw):
            start = text.index(self._name)
            return {
                "entities": {
                    "finding": [{"text": self._name, "start": start, "end": start + len(self._name), "confidence": 0.9}]
                }
            }

        def extract_json(self, text, schema, **kw):
            return {"finding": [{"text": {"text": "a real finding sentence", "confidence": 0.9}}]}

    result = GlinerArm(schema=schema, model=_FindingModel(doc.chunk_texts[0])).run(doc)
    node = next(n for n in result.nodes if n["type"] == "finding")
    assert "name" not in node["attrs"]
    assert node["attrs"]["text"] == "a real finding sentence"


def test_gliner_quotes_are_verbatim_by_construction():
    from connectors.sharepoint.facts_extraction import quote_is_verbatim

    docs, _ = load_corpus(_ROOT)
    doc = docs[0]
    schema = render_for_gliner(load_model(_YAML))
    arm = GlinerArm(schema=schema, model=_FakeModel(doc.chunk_texts[0]))
    result = arm.run(doc)

    assert arm.name == "A1"
    assert result.input_tokens == 0 and result.output_tokens == 0
    assert result.nodes
    for node in result.nodes:
        for entry in node["evidence"]:
            assert quote_is_verbatim(entry["quote"], chunk_texts=doc.chunk_texts, filename=doc.name, path=doc.path)


@pytest.mark.slow
@pytest.mark.filterwarnings("ignore:Checkpoint uses legacy list-valued extra_special_tokens metadata.*:UserWarning")
@pytest.mark.filterwarnings("ignore:`torch.jit.script` is deprecated.*:FutureWarning")
@pytest.mark.filterwarnings("ignore:Encoder rejected attn_implementation='sdpa'.*:RuntimeWarning")
def test_real_model_loads_and_extracts():
    """Three benign warnings are expected from a fresh model load (legacy
    tokenizer metadata, a deprecated torch.jit.script call, and DebertaV2's
    lack of SDPA support) and explicitly silenced above rather than left to
    print -- noisy but harmless test output is still a reviewable finding."""
    pytest.importorskip("gliner2")
    from gliner2 import AutoExtractor

    docs, _ = load_corpus(_ROOT)
    schema = render_for_gliner(load_model(_YAML))
    model = AutoExtractor.from_pretrained("fastino/gliner2.5-multi-v1")
    result = GlinerArm(schema=schema, model=model).run(docs[0])
    assert result.seconds > 0

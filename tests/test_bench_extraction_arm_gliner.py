from pathlib import Path

import pytest

from scripts.bench_extraction.arms.gliner import (
    DEFAULT_MODEL_NAME,
    GlinerArm,
    attr_schema_for,
    expand_to_sentence,
    valid_endpoints,
)
from scripts.bench_extraction.corpus import Document, load_corpus
from scripts.bench_extraction.ontology import load_model, render_for_gliner
from scripts.bench_extraction.score import slug

_ROOT = Path(__file__).resolve().parents[1] / "tests/fixtures/eval/planted_corpus_small"
_YAML = Path(__file__).resolve().parents[1] / "tests/fixtures/bench_extraction/ontology.yaml"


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


def test_entity_confidence_is_plumbed_as_the_extract_entities_threshold():
    """gliner2's OWN `extract_entities` defaults `threshold` to 0.5
    internally. Before this fix, `entity_confidence` was only ever checked
    AFTER the call, so anything the library itself had already dropped below
    0.5 never came back regardless of what `entity_confidence` said -- an
    `entity_confidence=0.3` probe changed nothing. The floor must reach the
    call, not just gate its output."""
    schema = render_for_gliner(load_model(_YAML))
    docs, _ = load_corpus(_ROOT)
    doc = docs[0]

    class _CaptureThreshold:
        def __init__(self):
            self.received_threshold = None

        def extract_entities(self, text, labels, threshold=None, **kw):
            self.received_threshold = threshold
            return {"entities": {}}

        def extract_relations(self, text, labels, **kw):
            return {"relation_extraction": {}}

        def extract_json(self, text, schema, **kw):
            return {}

    model = _CaptureThreshold()
    GlinerArm(schema=schema, model=model, entity_confidence=0.3).run(doc)
    assert model.received_threshold == 0.3


def test_entity_descriptions_are_passed_to_the_model_not_just_type_names():
    """`GlinerSchema.entities` is `dict[str, str]` (name -> description) built
    by `render_for_gliner` specifically so the model sees the same ontology
    prose the LLM arm's prompt does. Passing `list(schema.entities)` instead
    discards every description and silently voids the A0/A1 comparison. This
    test would fail if that call site were "simplified" back to a list."""
    schema = render_for_gliner(load_model(_YAML))
    docs, _ = load_corpus(_ROOT)
    doc = docs[0]

    class _CaptureLabels:
        def __init__(self):
            self.received_labels = None

        def extract_entities(self, text, labels, **kw):
            self.received_labels = labels
            return {"entities": {}}

        def extract_relations(self, text, labels, **kw):
            return {"relation_extraction": {}}

        def extract_json(self, text, schema, **kw):
            return {}

    model = _CaptureLabels()
    GlinerArm(schema=schema, model=model).run(doc)

    assert isinstance(model.received_labels, dict)
    assert model.received_labels == dict(schema.entities)
    assert model.received_labels["client"] != "client"  # a real description, not the bare name
    assert "target company" in model.received_labels["client"].lower()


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


def test_types_by_id_is_reset_per_chunk_and_never_leaks_across_chunks():
    """Regression for the leak: `extract_json` is forced-choice and answers
    every field of every type it's asked about, whether or not that type
    actually has a node in the chunk being queried. If the per-chunk type map
    is never reset, chunk 2 re-triggers an `extract_json` call for "client"
    (seen back in chunk 1) even though chunk 2 has no client at all, and
    whatever chunk 2's forced-choice answer is can land on the chunk-1 node.
    Demonstrated here: chunk 1's own `extract_json` answer is empty (below
    the confidence floor), so the node must show NO revenue_usd_estimate --
    it must not have been filled in by a second, chunk-2-triggered call."""
    schema = render_for_gliner(load_model(_YAML))
    chunk_one = "Acme Corp signed the deal."
    chunk_two = "Zenith Industries is unrelated."
    doc = Document(
        doc_id="document:leak-test",
        stable_id="",
        name="leak.md",
        path="leak.md",
        text=f"{chunk_one}\n\n{chunk_two}",
        chunk_texts=[chunk_one, chunk_two],
    )

    class _LeakProbeModel:
        def __init__(self):
            self.client_json_calls = 0

        def extract_entities(self, text, labels, **kw):
            if "Acme Corp" in text:
                start = text.index("Acme Corp")
                return {
                    "entities": {
                        "client": [
                            {"text": "Acme Corp", "start": start, "end": start + len("Acme Corp"), "confidence": 0.9}
                        ]
                    }
                }
            return {"entities": {}}

        def extract_relations(self, text, labels, **kw):
            return {"relation_extraction": {}}

        def extract_json(self, text, schema, **kw):
            self.client_json_calls += 1
            if self.client_json_calls == 1:
                # Nothing usable in chunk 1's own (legitimate) call.
                return {"client": [{"revenue_usd_estimate": {"text": "", "confidence": 0.0}}]}
            # A second call would only happen if chunk 2 wrongly re-queried
            # "client" -- and this is the value that would leak.
            return {"client": [{"revenue_usd_estimate": {"text": "LEAKED-FROM-CHUNK2", "confidence": 0.9}}]}

    model = _LeakProbeModel()
    result = GlinerArm(schema=schema, model=model).run(doc)
    node = next(n for n in result.nodes if n["type"] == "client")

    assert model.client_json_calls == 1
    assert "revenue_usd_estimate" not in node["attrs"]


def test_extract_json_broadcast_is_skipped_when_multiple_nodes_of_a_type_share_a_chunk():
    """Live on sow.md: two engagement nodes in one chunk both received the
    SAME extract_json record (the client's own annual revenue landed on both
    engagements' `price_usd`). `extract_json` returns one record per type, so
    with N>1 nodes at most one can be right -- the harness must not fabricate
    attributes on the other N-1. Skipping is the correct direction to err:
    a missing attribute costs recall honestly; a fabricated one costs
    precision AND pollutes the graph."""
    schema = render_for_gliner(load_model(_YAML))
    chunk = "Engagement Alpha is one project. Engagement Beta is another project."
    doc = Document(
        doc_id="document:two-engagements",
        stable_id="",
        name="two.md",
        path="two.md",
        text=chunk,
        chunk_texts=[chunk],
    )

    class _TwoEngagementsModel:
        def extract_entities(self, text, labels, **kw):
            e1, e2 = "Engagement Alpha", "Engagement Beta"
            s1, s2 = text.index(e1), text.index(e2)
            return {
                "entities": {
                    "engagement": [
                        {"text": e1, "start": s1, "end": s1 + len(e1), "confidence": 0.9},
                        {"text": e2, "start": s2, "end": s2 + len(e2), "confidence": 0.9},
                    ]
                }
            }

        def extract_relations(self, text, labels, **kw):
            return {"relation_extraction": {}}

        def extract_json(self, text, schema, **kw):
            # The model returns exactly ONE record even though two nodes exist.
            return {"engagement": [{"price_usd": {"text": "$210M", "confidence": 0.9}}]}

    result = GlinerArm(schema=schema, model=_TwoEngagementsModel()).run(doc)
    engagements = [n for n in result.nodes if n["type"] == "engagement"]
    assert len(engagements) == 2
    for node in engagements:
        assert "price_usd" not in node["attrs"]


class _SkillEntityModel:
    """Emits a person and a skill entity with real offsets; extract_relations
    is overridden per-test to probe endpoint resolution."""

    def extract_entities(self, text, labels, **kw):
        person, skill = "Dax Okonkwo-Reyes", "NetSuite implementation"
        p_start, s_start = text.index(person), text.index(skill)
        return {
            "entities": {
                "person": [{"text": person, "start": p_start, "end": p_start + len(person), "confidence": 0.9}],
                "skill": [{"text": skill, "start": s_start, "end": s_start + len(skill), "confidence": 0.9}],
            }
        }

    def extract_json(self, text, schema, **kw):
        return {}

    def extract_relations(self, text, labels, **kw):
        raise NotImplementedError


def test_relation_endpoint_resolves_by_maximal_span_overlap_when_slugs_differ():
    """Measured on the corpus: a `has_skill` head resolved fine, but the tail
    the model returned -- "NetSuite implementation experience" -- has a
    different boundary than the entity span GLiNER actually tagged --
    "NetSuite implementation" -- so exact-slug resolution dropped the edge.
    Character-overlap resolution recovers it."""
    schema = render_for_gliner(load_model(_YAML))
    chunk = "Dax Okonkwo-Reyes has NetSuite implementation experience."
    doc = Document(
        doc_id="document:overlap-test",
        stable_id="",
        name="overlap.md",
        path="overlap.md",
        text=chunk,
        chunk_texts=[chunk],
    )

    class _OverlapModel(_SkillEntityModel):
        def extract_relations(self, text, labels, **kw):
            person = "Dax Okonkwo-Reyes"
            tail_text = "NetSuite implementation experience"
            p_start, t_start = text.index(person), text.index(tail_text)
            return {
                "relation_extraction": {
                    "has_skill": [
                        {
                            "head": {"text": person, "start": p_start, "end": p_start + len(person), "confidence": 0.9},
                            "tail": {
                                "text": tail_text,
                                "start": t_start,
                                "end": t_start + len(tail_text),
                                "confidence": 0.9,
                            },
                        }
                    ]
                }
            }

    result = GlinerArm(schema=schema, model=_OverlapModel()).run(doc)
    assert len(result.edges) == 1
    edge = result.edges[0]
    assert edge["type"] == "has_skill"
    assert edge["src"] == f"person:{slug('Dax Okonkwo-Reyes')}"
    assert edge["dst"] == f"skill:{slug('NetSuite implementation')}"


def test_relation_endpoint_falls_back_to_slug_equality_when_offsets_do_not_overlap():
    """The real API (called with `include_spans=True`) always returns
    start/end alongside text, so the fallback case that matters is not
    "offsets absent" but "offsets present and don't overlap anything this
    chunk emitted" -- exact slug equality is the ORIGINAL resolution
    behavior and must still work as the fallback for that case."""
    schema = render_for_gliner(load_model(_YAML))
    chunk = "Dax Okonkwo-Reyes has NetSuite implementation experience."
    doc = Document(
        doc_id="document:fallback-test",
        stable_id="",
        name="fallback.md",
        path="fallback.md",
        text=chunk,
        chunk_texts=[chunk],
    )

    class _BogusOffsetModel(_SkillEntityModel):
        def extract_relations(self, text, labels, **kw):
            # Offsets are present but nonsensical (well past the chunk's own
            # length) -- zero overlap with any real entity span -- while the
            # text still slugs exactly to spans extract_entities emitted.
            return {
                "relation_extraction": {
                    "has_skill": [
                        {
                            "head": {"text": "Dax Okonkwo-Reyes", "start": 900, "end": 917, "confidence": 0.9},
                            "tail": {"text": "NetSuite implementation", "start": 950, "end": 973, "confidence": 0.9},
                        }
                    ]
                }
            }

    result = GlinerArm(schema=schema, model=_BogusOffsetModel()).run(doc)
    assert len(result.edges) == 1
    assert result.edges[0]["dst"] == f"skill:{slug('NetSuite implementation')}"


def test_run_emits_a_kept_edge_and_drops_an_unresolvable_one_with_verbatim_evidence():
    """The fake's `extract_relations` had returned `{"relation_extraction": {}}`
    for every test, so nothing proved `run()` emits an edge at all, that an
    unresolvable endpoint is dropped rather than emitted dangling, or that the
    edge evidence quote is verbatim. This fake returns a real head/tail pair
    shape and one deliberately unresolvable pair (an endpoint whose offsets
    and text match no entity span this chunk actually emitted)."""
    schema = render_for_gliner(load_model(_YAML))
    chunk = "Engagement Alpha is the SOW for Acme Corp this quarter."
    doc = Document(
        doc_id="document:edge-test", stable_id="", name="edge.md", path="edge.md", text=chunk, chunk_texts=[chunk]
    )

    class _RelationModel:
        def extract_entities(self, text, labels, **kw):
            engagement, client = "Engagement Alpha", "Acme Corp"
            e_start, c_start = text.index(engagement), text.index(client)
            return {
                "entities": {
                    "engagement": [
                        {"text": engagement, "start": e_start, "end": e_start + len(engagement), "confidence": 0.9}
                    ],
                    "client": [{"text": client, "start": c_start, "end": c_start + len(client), "confidence": 0.9}],
                }
            }

        def extract_json(self, text, schema, **kw):
            return {}

        def extract_relations(self, text, labels, **kw):
            engagement, client = "Engagement Alpha", "Acme Corp"
            e_start, c_start = text.index(engagement), text.index(client)
            return {
                "relation_extraction": {
                    "for_client": [
                        # KEPT: resolves to real spans, valid endpoint types.
                        {
                            "head": {
                                "text": engagement,
                                "start": e_start,
                                "end": e_start + len(engagement),
                                "confidence": 0.9,
                            },
                            "tail": {"text": client, "start": c_start, "end": c_start + len(client), "confidence": 0.9},
                        },
                        # DROPPED: head matches no entity span this chunk emitted,
                        # by offset OR by slug.
                        {
                            "head": {"text": "Nonexistent Corp", "start": 900, "end": 910, "confidence": 0.9},
                            "tail": {"text": client, "start": c_start, "end": c_start + len(client), "confidence": 0.9},
                        },
                    ]
                }
            }

    result = GlinerArm(schema=schema, model=_RelationModel()).run(doc)

    assert len(result.edges) == 1
    edge = result.edges[0]
    assert edge["type"] == "for_client"
    assert edge["src"] == f"engagement:{slug('Engagement Alpha')}"
    assert edge["dst"] == f"client:{slug('Acme Corp')}"
    quote = edge["evidence"][0]["quote"]
    assert quote and quote in chunk  # verbatim: an exact substring of the chunk it came from


def test_arm_result_carries_model_identity_and_call_count():
    """A0 stamps `model`/`calls` on every `ArmResult`; A1 did not, so
    `merge()`'s `out.model = out.model or r.model` left the corpus-level
    result with `model=None` -- unable to record which checkpoint produced
    these numbers on the one arm the whole experiment exists to judge."""
    schema = render_for_gliner(load_model(_YAML))
    docs, _ = load_corpus(_ROOT)
    doc = docs[0]

    result = GlinerArm(schema=schema, model=_FakeModel(doc.chunk_texts[0])).run(doc)
    assert result.model == DEFAULT_MODEL_NAME
    assert result.calls > 0

    named = GlinerArm(schema=schema, model=_FakeModel(doc.chunk_texts[0]), model_name="a-different-checkpoint").run(doc)
    assert named.model == "a-different-checkpoint"


def test_device_is_applied_to_a_model_that_supports_it():
    schema = render_for_gliner(load_model(_YAML))
    docs, _ = load_corpus(_ROOT)
    doc = docs[0]

    class _DeviceAwareFake(_FakeModel):
        def __init__(self, chunk):
            super().__init__(chunk)
            self.moved_to = None

        def to(self, device):
            self.moved_to = device
            return self

    model = _DeviceAwareFake(doc.chunk_texts[0])
    GlinerArm(schema=schema, model=model, device="cuda")
    assert model.moved_to == "cuda"


def test_device_is_a_no_op_for_a_model_without_to():
    # _FakeModel has no `.to` -- constructing must not raise.
    schema = render_for_gliner(load_model(_YAML))
    docs, _ = load_corpus(_ROOT)
    doc = docs[0]
    arm = GlinerArm(schema=schema, model=_FakeModel(doc.chunk_texts[0]), device="cuda")
    assert arm.run(doc).nodes


@pytest.mark.slow
@pytest.mark.filterwarnings("ignore:Checkpoint uses legacy list-valued extra_special_tokens metadata.*:UserWarning")
@pytest.mark.filterwarnings("ignore:`torch.jit.script` is deprecated.*:FutureWarning")
@pytest.mark.filterwarnings("ignore:Encoder rejected attn_implementation='sdpa'.*:RuntimeWarning")
def test_real_model_loads_and_extracts():
    """Three benign warnings are expected from a fresh model load (legacy
    tokenizer metadata, a deprecated torch.jit.script call, and DebertaV2's
    lack of SDPA support) and explicitly silenced above rather than left to
    print -- noisy but harmless test output is still a reviewable finding.

    Runs the whole small planted corpus (23 documents), not just one, and
    merges the per-document results: `result.seconds > 0` alone would not
    notice the arm going silent (e.g. an ontology-rendering regression that
    empties every entity type). Asserting on nodes AND at least one non-name
    attribute makes this test fail exactly when the arm stops doing its job.
    """
    pytest.importorskip("gliner2")
    from gliner2 import AutoExtractor

    from scripts.bench_extraction.arms.base import merge

    docs, _ = load_corpus(_ROOT)
    schema = render_for_gliner(load_model(_YAML))
    model = AutoExtractor.from_pretrained(DEFAULT_MODEL_NAME)
    arm = GlinerArm(schema=schema, model=model)
    result = merge([arm.run(doc) for doc in docs])

    assert result.seconds > 0
    assert result.model == DEFAULT_MODEL_NAME
    assert result.nodes
    non_name_attrs = [attr for node in result.nodes for attr in node["attrs"] if attr != "name"]
    assert non_name_attrs, "expected at least one non-name typed attribute across the corpus"

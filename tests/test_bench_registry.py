from pathlib import Path

import pytest
import yaml

from scripts.bench_extraction.ontology import load_model, render_for_gliner
from scripts.bench_extraction.registry import build_arm, load_registry

_YAML = Path(__file__).resolve().parents[1] / "tests/fixtures/eval/ontology.yaml"


@pytest.fixture
def registry_file(tmp_path):
    p = tmp_path / "models.yaml"
    p.write_text(
        yaml.safe_dump(
            {
                "models": {
                    "spanmodel": {
                        "adapter": "span",
                        "checkpoint": "some/checkpoint",
                        "entity_confidence": 0.4,
                        "attr_confidence": 0.6,
                    },
                }
            }
        ),
        encoding="utf-8",
    )
    return p


def test_registry_parses_declared_models(registry_file):
    reg = load_registry(registry_file)
    assert set(reg) == {"spanmodel"}
    assert reg["spanmodel"].adapter == "span"
    assert reg["spanmodel"].config["checkpoint"] == "some/checkpoint"


def test_build_arm_wires_a_span_model_through_the_registry(registry_file, monkeypatch):
    """`build_arm`'s span branch, exercised end-to-end from a registry entry
    to a constructed adapter -- previously verified only by inspection."""
    monkeypatch.setattr(
        "scripts.bench_extraction.adapters.span.load_span_model",
        lambda checkpoint, *, device="cpu": object(),
    )
    from scripts.bench_extraction.adapters.span import SpanAdapter

    schema = render_for_gliner(load_model(_YAML))
    reg = load_registry(registry_file)
    arm = build_arm(reg["spanmodel"], schema=schema, ontology_yaml=_YAML)
    assert isinstance(arm, SpanAdapter)
    assert arm.name == "spanmodel"
    assert arm.entity_confidence == 0.4
    assert arm.attr_confidence == 0.6


def test_span_adapter_passes_descriptions_not_bare_type_names(registry_file):
    """Giving one model bare type names while another gets the full ontology
    means they are not being asked the same question — and the type-name
    coverage check cannot detect it."""
    schema = render_for_gliner(load_model(_YAML))
    seen = {}

    class _FakeModel:
        def extract_entities(self, text, labels, **kw):
            seen["labels"] = labels
            return {"entities": {}}

        def extract_relations(self, text, labels, **kw):
            return {"relation_extraction": {}}

        def extract_json(self, text, spec, **kw):
            return {}

    from scripts.bench_extraction.adapters.span import SpanAdapter
    from scripts.bench_extraction.corpus import Document

    arm = SpanAdapter(schema=schema, model=_FakeModel(), checkpoint="x", entity_confidence=0.4, attr_confidence=0.6)
    arm.run(
        Document(
            doc_id="document:aa",
            stable_id="",
            name="n.md",
            path="n.md",
            text="Acme ships widgets.",
            chunk_texts=["Acme ships widgets."],
        )
    )
    assert isinstance(seen["labels"], dict), "must pass name->description, not a list"
    assert seen["labels"] == dict(schema.entities)


def test_span_adapter_carries_its_confidence_floors(registry_file):
    schema = render_for_gliner(load_model(_YAML))
    from scripts.bench_extraction.adapters.span import SpanAdapter

    arm = SpanAdapter(schema=schema, model=object(), checkpoint="x", entity_confidence=0.4, attr_confidence=0.6)
    assert arm.entity_confidence == 0.4
    assert arm.attr_confidence == 0.6


def test_unknown_adapter_fails_loudly(tmp_path):
    p = tmp_path / "models.yaml"
    p.write_text(yaml.safe_dump({"models": {"x": {"adapter": "telepathy"}}}), encoding="utf-8")
    reg = load_registry(p)
    schema = render_for_gliner(load_model(_YAML))
    with pytest.raises(ValueError, match="telepathy"):
        build_arm(reg["x"], schema=schema, ontology_yaml=_YAML)

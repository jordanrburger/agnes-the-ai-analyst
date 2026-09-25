from pathlib import Path

import pytest
import yaml

from scripts.bench_extraction.errors import BenchError
from scripts.bench_extraction.ontology import load_model, render_for_gliner
from scripts.bench_extraction.registry import ModelSpec, build_arm, load_registry

_YAML = Path(__file__).resolve().parents[1] / "tests/fixtures/eval/ontology.yaml"
_MODELS_YAML = Path(__file__).resolve().parents[1] / "scripts/bench_extraction/models.yaml"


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
    """`BenchError`, not a bare `ValueError`: `main` catches
    `(BenchError, OntologyMismatch)`, so an adapter name merely misspelled in
    models.yaml must land there like every other config mistake instead of
    escaping as a raw traceback."""
    p = tmp_path / "models.yaml"
    p.write_text(yaml.safe_dump({"models": {"x": {"adapter": "telepathy"}}}), encoding="utf-8")
    reg = load_registry(p)
    schema = render_for_gliner(load_model(_YAML))
    with pytest.raises(BenchError, match="telepathy"):
        build_arm(reg["x"], schema=schema, ontology_yaml=_YAML)


def test_span_adapter_falls_back_to_the_arm_s_own_tuned_confidence_defaults(monkeypatch):
    """Finding 8 (deferred minor): the registry used to hardcode a literal
    `0.5` in two places instead of importing `GlinerArm`'s own tuned
    defaults -- if those floors are ever revised, the registry would
    silently drift out of step and measure a model at a stale floor."""
    from scripts.bench_extraction.adapters.span import SpanAdapter
    from scripts.bench_extraction.arms.gliner import DEFAULT_ATTR_CONFIDENCE, DEFAULT_ENTITY_CONFIDENCE

    monkeypatch.setattr(
        "scripts.bench_extraction.adapters.span.load_span_model",
        lambda checkpoint, *, device="cpu": object(),
    )
    spec = ModelSpec(key="spanmodel", adapter="span", config={"checkpoint": "some/checkpoint"})
    schema = render_for_gliner(load_model(_YAML))
    arm = build_arm(spec, schema=schema, ontology_yaml=_YAML)
    assert isinstance(arm, SpanAdapter)
    assert arm.entity_confidence == DEFAULT_ENTITY_CONFIDENCE
    assert arm.attr_confidence == DEFAULT_ATTR_CONFIDENCE


def test_missing_required_config_key_raises_a_clean_bench_error():
    """Finding 5: `spec.config["checkpoint"]`/`spec.config["model"]` used to
    raise a bare `KeyError` that escaped past `main`'s `except (BenchError,
    OntologyMismatch)` -- the one un-clean CLI failure on this branch. A
    malformed declared model must instead name itself and the missing
    field in a clean, user-facing error."""
    schema = render_for_gliner(load_model(_YAML))

    broken_span = ModelSpec(key="brokenspan", adapter="span", config={})
    with pytest.raises(BenchError, match="brokenspan"):
        build_arm(broken_span, schema=schema, ontology_yaml=_YAML)

    broken_llm = ModelSpec(key="brokenllm", adapter="llm", config={"provider": "anthropic"})
    with pytest.raises(BenchError, match="brokenllm"):
        build_arm(broken_llm, schema=schema, ontology_yaml=_YAML)


def test_every_declared_model_in_the_shipped_registry_instantiates(monkeypatch):
    """Spec requirement: a test asserting every declared model instantiates.
    Guards against a malformed `models.yaml` entry (missing `checkpoint` or
    `model`) ever reaching the CLI as an untested config -- no checkpoint is
    actually downloaded and no network call is made; both constructors are
    stubbed the same way the other registry tests already stub them."""
    monkeypatch.setattr(
        "scripts.bench_extraction.adapters.span.load_span_model",
        lambda checkpoint, *, device="cpu": object(),
    )
    monkeypatch.setattr(
        "scripts.bench_extraction.adapters.llm.build_client",
        lambda provider: object(),
    )
    schema = render_for_gliner(load_model(_YAML))
    reg = load_registry(_MODELS_YAML)
    assert reg, "models.yaml declared no models"
    for key, spec in reg.items():
        arm = build_arm(spec, schema=schema, ontology_yaml=_YAML)
        assert arm.name == key

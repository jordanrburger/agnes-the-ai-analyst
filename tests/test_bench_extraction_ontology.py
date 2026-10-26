from pathlib import Path

import pytest

from scripts.bench_extraction.ontology import (
    OntologyMismatch,
    assert_renderings_agree,
    load_model,
    render_for_gliner,
    render_for_llm,
)

_YAML = Path(__file__).resolve().parents[1] / "tests/fixtures/bench_extraction/ontology.yaml"


def test_both_renderings_cover_every_type():
    model = load_model(_YAML)
    llm_text = render_for_llm(model)
    schema = render_for_gliner(model)
    assert_renderings_agree(model, llm_text, schema)  # must not raise
    assert "engagement" in schema.entities
    assert "for_client" in schema.relations
    assert schema.endpoints["for_client"] == ("engagement", "client")
    assert "sow_date" in schema.attrs["engagement"]


def test_mismatch_is_a_hard_failure_not_a_warning():
    model = load_model(_YAML)
    llm_text = render_for_llm(model)
    schema = render_for_gliner(model)
    schema.entities.pop("engagement")
    with pytest.raises(OntologyMismatch, match="engagement"):
        assert_renderings_agree(model, llm_text, schema)

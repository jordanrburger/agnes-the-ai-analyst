from pathlib import Path

import pytest
import yaml
from scripts.bench_extraction.adapters.llm import LlmAdapter

from scripts.bench_extraction.corpus import Document
from scripts.bench_extraction.ontology import load_model, render_for_gliner
from scripts.bench_extraction.registry import build_arm, load_registry

_YAML = Path(__file__).resolve().parents[1] / "tests/fixtures/bench_extraction/ontology.yaml"
_DOC = Document(
    doc_id="document:aa",
    stable_id="",
    name="n.md",
    path="n.md",
    text="Acme Corp is the client.",
    chunk_texts=["Acme Corp is the client."],
)


class _Recorder:
    def __init__(self):
        self.kwargs = None

    class _M:
        def __init__(self, outer):
            self._outer = outer

        def create(self, **kwargs):
            self._outer.kwargs = kwargs

            class _R:
                def __init__(self):
                    self.content = [type("B", (), {"type": "text", "text": "NODES\nEDGES\n"})()]
                    self.usage = type(
                        "U",
                        (),
                        {
                            "input_tokens": 10,
                            "output_tokens": 2,
                            "cache_read_input_tokens": 5,
                            "cache_creation_input_tokens": 3,
                        },
                    )()
                    self.stop_reason = "end_turn"

            return _R()

    @property
    def messages(self):
        return self._M(self)


def test_llm_adapter_keeps_the_production_caching_posture():
    client = _Recorder()
    arm = LlmAdapter(ontology_yaml=_YAML, client=client, model="m", name="haiku")
    arm.run(_DOC)
    system = client.kwargs["system"]
    assert isinstance(system, list), "system must be a block list to carry cache_control"
    assert system[0]["cache_control"] == {"type": "ephemeral"}


def test_llm_adapter_records_all_four_token_kinds():
    arm = LlmAdapter(ontology_yaml=_YAML, client=_Recorder(), model="m", name="haiku")
    result = arm.run(_DOC)
    assert result.input_tokens == 10
    assert result.output_tokens == 2
    assert result.cache_read_tokens == 5
    assert result.cache_creation_tokens == 3
    assert result.model == "m"


def test_registry_builds_an_llm_model(tmp_path, monkeypatch):
    p = tmp_path / "models.yaml"
    p.write_text(
        yaml.safe_dump({"models": {"haiku": {"adapter": "llm", "provider": "anthropic", "model": "m"}}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "scripts.bench_extraction.adapters.llm.build_client",
        lambda provider: _Recorder(),
    )
    schema = render_for_gliner(load_model(_YAML))
    arm = build_arm(load_registry(p)["haiku"], schema=schema, ontology_yaml=_YAML)
    assert arm.name == "haiku"


def test_unknown_provider_fails_loudly():
    from scripts.bench_extraction.adapters.llm import build_client

    with pytest.raises(ValueError, match="carrier-pigeon"):
        build_client("carrier-pigeon")

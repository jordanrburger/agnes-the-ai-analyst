from __future__ import annotations

import asyncio
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from connectors.llm import vertex_provider
from connectors.llm.vertex_provider import base_model_id, vertex_region_for_model

REPO = Path(__file__).resolve().parent.parent
HAIKU_EU = {"claude-haiku-4-5": "europe-west1"}


def _model_regions(monkeypatch, regions):
    def fake_get_value(*keys, default=None):
        if keys == ("ai", "vertex", "model_regions"):
            return regions
        return default

    monkeypatch.setattr("app.instance_config.get_value", fake_get_value)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("claude-haiku-4-5-20251001", "claude-haiku-4-5"),
        ("claude-haiku-4-5@20251001", "claude-haiku-4-5"),
        ("claude-haiku-4-5", "claude-haiku-4-5"),
        (" Claude-Opus-4-8 ", "claude-opus-4-8"),
        ("", ""),
    ],
)
def test_base_model_id_drops_the_snapshot_in_either_spelling(model, expected):
    assert base_model_id(model) == expected


def test_without_model_regions_the_callers_region_stands(monkeypatch):
    _model_regions(monkeypatch, None)
    assert vertex_region_for_model("claude-haiku-4-5-20251001", "eu") == "eu"


@pytest.mark.parametrize("model", ["claude-haiku-4-5-20251001", "claude-haiku-4-5@20251001", "claude-haiku-4-5"])
def test_a_mapped_model_goes_to_its_region_whatever_snapshot_spelling(monkeypatch, model):
    _model_regions(monkeypatch, HAIKU_EU)
    assert vertex_region_for_model(model, "eu") == "europe-west1"


def test_a_dated_key_matches_the_undated_model(monkeypatch):
    _model_regions(monkeypatch, {"claude-haiku-4-5-20251001": "Europe-West1"})
    assert vertex_region_for_model("claude-haiku-4-5", "eu") == "europe-west1"


def test_an_unmapped_model_keeps_the_callers_region(monkeypatch):
    _model_regions(monkeypatch, HAIKU_EU)
    assert vertex_region_for_model("claude-opus-4-8", "eu") == "eu"


def test_a_model_regions_value_that_is_not_a_mapping_is_ignored(monkeypatch):
    _model_regions(monkeypatch, ["claude-haiku-4-5"])
    assert vertex_region_for_model("claude-haiku-4-5", "eu") == "eu"


@pytest.mark.parametrize("region", ["", "europe-west1.evil.example", "eu/x", None])
def test_a_malformed_mapped_region_is_refused_rather_than_put_in_a_hostname(monkeypatch, region):
    _model_regions(monkeypatch, {"claude-haiku-4-5": region})
    with pytest.raises(ValueError, match="model_regions"):
        vertex_region_for_model("claude-haiku-4-5", "eu")


def test_the_mapping_is_read_on_every_call(monkeypatch):
    _model_regions(monkeypatch, None)
    assert vertex_region_for_model("claude-haiku-4-5", "eu") == "eu"
    _model_regions(monkeypatch, HAIKU_EU)
    assert vertex_region_for_model("claude-haiku-4-5", "eu") == "europe-west1"


def _capture_create_vertex_client(monkeypatch):
    captured = {}

    def fake_create_vertex_client(*, project_id, region, timeout=None):
        captured.update(project_id=project_id, region=region)
        return SimpleNamespace(messages=None)

    monkeypatch.setattr("connectors.llm.vertex_provider.create_vertex_client", fake_create_vertex_client)
    return captured


def test_the_structured_extractor_follows_model_regions(monkeypatch):
    _model_regions(monkeypatch, HAIKU_EU)
    captured = _capture_create_vertex_client(monkeypatch)
    vertex_provider.VertexExtractor(project_id="p", region="eu", model="claude-haiku-4-5-20251001")
    assert captured["region"] == "europe-west1"


def test_an_unmapped_extractor_model_stays_on_the_instance_region(monkeypatch):
    _model_regions(monkeypatch, HAIKU_EU)
    captured = _capture_create_vertex_client(monkeypatch)
    vertex_provider.VertexExtractor(project_id="p", region="eu", model="claude-opus-4-8")
    assert captured["region"] == "eu"


def test_image_transcription_follows_model_regions(monkeypatch, tmp_path):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.setattr("connectors.llm.factory.vertex_config_or_none", lambda *a, **k: ("proj-1", "eu"))
    _model_regions(monkeypatch, HAIKU_EU)
    captured = {}

    class _Msgs:
        def create(self, **kw):
            return SimpleNamespace(content=[SimpleNamespace(type="text", text="hello")])

    class _FakeVertex:
        def __init__(self, **kw):
            captured.update(kw)
            self.messages = _Msgs()

    import anthropic

    monkeypatch.setattr(anthropic, "AnthropicVertex", _FakeVertex, raising=False)
    img = tmp_path / "x.png"
    img.write_bytes(b"\x89PNG fake")
    from src.ingest.vision import extract_image_text

    assert extract_image_text(str(img), ext="png") == "hello"
    assert captured["region"] == "europe-west1"


def test_the_shared_llm_client_follows_model_regions(monkeypatch):
    from src import anonymization_ner

    monkeypatch.setattr(anonymization_ner, "resolve_llm_provider", lambda *a, **k: ("vertex", "test"))
    monkeypatch.setattr(anonymization_ner, "_vertex_config", lambda: ("proj-1", "eu"))
    _model_regions(monkeypatch, HAIKU_EU)
    captured = _capture_create_vertex_client(monkeypatch)
    _client, model = anonymization_ner.build_client("claude-haiku-4-5", 30.0)
    assert captured["region"] == "europe-west1"
    assert model == "claude-haiku-4-5"


def test_fact_extraction_falls_back_to_model_regions_before_ai_vertex_region(monkeypatch):
    from connectors.sharepoint.facts_extraction import resolve_vertex_region

    monkeypatch.setattr("connectors.llm.factory.vertex_config_or_none", lambda *a, **k: ("proj", "eu"))
    _model_regions(monkeypatch, HAIKU_EU)
    assert resolve_vertex_region(None, model="claude-haiku-4-5-20251001") == (
        "europe-west1",
        "instance:ai.vertex.model_regions",
    )
    assert resolve_vertex_region(None, model="claude-opus-4-8") == ("eu", "instance:ai.vertex")


def test_an_explicit_fact_extraction_region_beats_model_regions(monkeypatch):
    from connectors.sharepoint.facts_extraction import resolve_vertex_region

    def fake_get_value(*keys, default=None):
        return {
            ("ai", "vertex", "model_regions"): HAIKU_EU,
            ("extraction", "facts", "vertex_region"): "us-east5",
        }.get(keys, default)

    monkeypatch.setattr("app.instance_config.get_value", fake_get_value)
    monkeypatch.setattr("connectors.llm.factory.vertex_config_or_none", lambda *a, **k: ("proj", "eu"))
    assert resolve_vertex_region(None, model="claude-haiku-4-5") == ("us-east5", "instance")


def test_a_malformed_mapping_does_not_break_fact_region_resolution(monkeypatch):
    from connectors.sharepoint.facts_extraction import resolve_vertex_region

    monkeypatch.setattr("connectors.llm.factory.vertex_config_or_none", lambda *a, **k: ("proj", "eu"))
    _model_regions(monkeypatch, {"claude-haiku-4-5": "europe-west1.evil.example"})
    assert resolve_vertex_region(None, model="claude-haiku-4-5") == (None, "invalid:ai.vertex.model_regions")


def test_a_vertex_fact_pass_refuses_a_malformed_mapping_cleanly(monkeypatch):
    from connectors.sharepoint import facts_extraction

    monkeypatch.setattr("connectors.llm.factory.vertex_config_or_none", lambda *a, **k: ("proj", "eu"))
    _model_regions(monkeypatch, {"claude-haiku-4-5": "europe-west1.evil.example"})
    with pytest.raises(facts_extraction.FactsExtractionUnavailable, match="model_regions"):
        facts_extraction._build_facts_client("vertex", "claude-haiku-4-5", 30.0)


def test_the_fact_extraction_client_follows_model_regions_when_no_region_was_resolved(monkeypatch):
    from connectors.sharepoint import facts_extraction

    monkeypatch.setattr("connectors.llm.factory.vertex_config_or_none", lambda *a, **k: ("proj", "eu"))
    _model_regions(monkeypatch, HAIKU_EU)
    captured = _capture_create_vertex_client(monkeypatch)
    facts_extraction._build_facts_client("vertex", "claude-haiku-4-5", 30.0)
    assert captured["region"] == "europe-west1"


def _fake_anthropic_vertex(monkeypatch, captured):
    class _Msgs:
        def create(self, **kw):
            return SimpleNamespace(content=[SimpleNamespace(type="text", text="Weekly revenue")])

    class _FakeVertex:
        def __init__(self, **kw):
            captured.update(kw)
            self.messages = _Msgs()

    import anthropic

    monkeypatch.setattr(anthropic, "AnthropicVertex", _FakeVertex, raising=False)


def test_auto_title_follows_model_regions(monkeypatch):
    from app.chat import auto_title

    _model_regions(monkeypatch, HAIKU_EU)
    captured = {}
    _fake_anthropic_vertex(monkeypatch, captured)
    auto_title._generate_title_sync("Show me revenue", vertex=("proj-1", "eu"))
    assert captured["region"] == "europe-west1"


def test_the_readiness_probe_follows_model_regions(monkeypatch):
    from app.auth import vertex_gcp
    from app.chat import readiness

    monkeypatch.setattr(vertex_gcp, "get_vertex_access_token", lambda: "tok")
    _model_regions(monkeypatch, HAIKU_EU)
    captured = {}
    _fake_anthropic_vertex(monkeypatch, captured)
    result = asyncio.run(readiness.test_vertex_credentials("proj-1", "eu"))
    assert result["ok"] is True
    assert captured["region"] == "europe-west1"


_BUILDS_A_VERTEX_CLIENT = re.compile(r"create_vertex_client\(|AnthropicVertex\(|=\s*anthropic\.AnthropicVertex\b")


def test_every_module_that_builds_a_vertex_client_consults_model_regions():
    sources = [
        path
        for top in ("app", "src", "connectors", "services", "scripts", "cli")
        for path in (REPO / top).rglob("*.py")
        if "tests" not in path.parts and path.name != "vertex_provider.py"
    ]
    builders = [path for path in sources if _BUILDS_A_VERTEX_CLIENT.search(path.read_text(encoding="utf-8"))]
    assert builders
    bypassing = [
        str(path.relative_to(REPO))
        for path in builders
        if "vertex_region_for_model" not in path.read_text(encoding="utf-8")
    ]
    assert bypassing == []


def _post_ai(seeded_app, ai: dict):
    return seeded_app["client"].post(
        "/api/admin/server-config",
        json={"sections": {"ai": ai}},
        headers=_auth(seeded_app["admin_token"]),
    )


def test_server_config_saves_model_regions(seeded_app):
    resp = _post_ai(seeded_app, {"vertex": {"model_regions": HAIKU_EU}})
    assert resp.status_code == 200, resp.text

    from app.secrets import _state_dir

    loaded = yaml.safe_load((_state_dir() / "instance.yaml").read_text())
    assert loaded["ai"]["vertex"]["model_regions"] == HAIKU_EU


def test_server_config_removes_a_model_region_with_null(seeded_app):
    assert _post_ai(seeded_app, {"vertex": {"model_regions": HAIKU_EU}}).status_code == 200
    resp = _post_ai(seeded_app, {"vertex": {"model_regions": {"claude-haiku-4-5": None}}})
    assert resp.status_code == 200, resp.text

    from app.secrets import _state_dir

    loaded = yaml.safe_load((_state_dir() / "instance.yaml").read_text())
    assert "claude-haiku-4-5" not in ((loaded.get("ai") or {}).get("vertex") or {}).get("model_regions", {})


def test_server_config_refuses_two_spellings_of_one_model(seeded_app):
    assert (
        _post_ai(seeded_app, {"vertex": {"model_regions": {"claude-haiku-4-5-20251001": "us-east5"}}}).status_code
        == 200
    )
    resp = _post_ai(seeded_app, {"vertex": {"model_regions": HAIKU_EU}})
    assert resp.status_code == 422, resp.text
    assert "name the same model" in resp.json()["detail"]
    replaced = _post_ai(seeded_app, {"vertex": {"model_regions": {"claude-haiku-4-5-20251001": None, **HAIKU_EU}}})
    assert replaced.status_code == 200, replaced.text


def test_an_unset_vertex_region_is_not_saved_as_a_default():
    from app.api.admin import _KNOWN_FIELDS

    assert "default" not in _KNOWN_FIELDS["ai"]["vertex"]["fields"]["region"]


@pytest.mark.parametrize(
    ("model_regions", "fragment"),
    [
        (["claude-haiku-4-5"], "must be a mapping"),
        ({"gpt-4o": "europe-west1"}, "must be a Claude model id"),
        ({"claude-haiku-4-5": "europe-west1.evil.example"}, "must be a Vertex region"),
        ({"claude-haiku-4-5": ""}, "must be a Vertex region"),
    ],
)
def test_server_config_refuses_a_malformed_model_regions(seeded_app, model_regions, fragment):
    resp = _post_ai(seeded_app, {"vertex": {"model_regions": model_regions}})
    assert resp.status_code == 422, resp.text
    assert fragment in resp.json()["detail"]


def test_the_panel_declares_model_regions_as_a_string_map():
    from app.api.admin import _KNOWN_FIELDS

    spec = _KNOWN_FIELDS["ai"]["vertex"]["fields"]["model_regions"]
    assert (spec["kind"], spec["key_kind"], spec["value_kind"]) == ("map", "string", "string")

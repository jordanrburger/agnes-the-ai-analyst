"""Choosing the model of the viewer-data security check on /admin/server-config.

``artifacts.code_review.model`` used to be a free-text box: a typo or a model
the provider does not serve silently broke every review (each one errored and
live per-reader data stayed held). Pinned here:

  - ``GET /api/admin/artifacts/code-review/models`` lists what the configured
    provider offers (live where the provider can list, a curated list derived
    from the code otherwise — never a 500), plus the default and current model.
  - ``POST /api/admin/artifacts/code-review/test`` makes one tiny call through
    the very client path the review uses and says in plain words why it failed.
  - Saving a non-empty model that fails the same probe is refused (422, nothing
    written); an empty model always saves; an unchanged model is not re-probed.

No test reaches the network: the extractor and the probe are seams.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
import yaml

from connectors.llm.exceptions import LLMAuthError, LLMModelNotFoundError, LLMTimeoutError

_MODELS = "/api/admin/artifacts/code-review/models"
_TEST = "/api/admin/artifacts/code-review/test"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class _Item:
    def __init__(self, id_: str, display_name: str | None = None) -> None:
        self.id = id_
        if display_name is not None:
            self.display_name = display_name


class _Models:
    def __init__(self, items: list | Exception) -> None:
        self._items = items

    def list(self, **_kw):
        if isinstance(self._items, Exception):
            raise self._items
        return type("Page", (), {"data": self._items})()


class _Client:
    def __init__(self, items: list | Exception) -> None:
        self.models = _Models(items)

    def with_options(self, **_kw):
        return self


def _fake_extractor(
    kind: str, model: str, *, items: list | Exception = (), error: Exception | None = None, answer: object = None
):
    cls = type(kind, (), {})

    def extract_json(self, **kw):
        if error is not None:
            raise error
        assert kw["timeout_s"] > 0
        return {"ok": True} if answer is None else answer

    cls.extract_json = extract_json
    obj = cls()
    obj._model = model
    obj._client = _Client(list(items) if not isinstance(items, Exception) else items)
    return obj


@pytest.fixture
def audit(monkeypatch):
    rows: list[dict] = []
    monkeypatch.setattr("app.api.admin.log_safe", lambda **kw: rows.append(kw))
    monkeypatch.setattr("app.api.artifacts_admin.log_safe", lambda **kw: rows.append(kw))
    return rows


def _use(monkeypatch, factory):
    """Route ``_extractor`` through ``factory(model_or_None)``."""
    monkeypatch.setattr(
        "src.artifacts.code_review._extractor",
        lambda cfg=None: factory((cfg or {}).get("model")),
    )


def _no_provider(_model):
    raise ValueError("LLM not configured. Add an ai: block to instance.yaml")


# -- the probe ---------------------------------------------------------------


def test_probe_ok_reports_provider_model_and_latency(monkeypatch):
    from src.artifacts import code_review

    _use(monkeypatch, lambda m: _fake_extractor("AnthropicExtractor", m or "claude-haiku-4-5"))
    out = code_review.probe_model("claude-opus-5-5")
    assert out["ok"] is True
    assert out["provider"] == "anthropic"
    assert out["model"] == "claude-opus-5-5"
    assert isinstance(out["latency_ms"], int)


def test_probe_empty_model_uses_the_default(monkeypatch):
    from src.artifacts import code_review

    seen = []

    def factory(m):
        seen.append(m)
        return _fake_extractor("AnthropicExtractor", m or "claude-haiku-4-5")

    _use(monkeypatch, factory)
    out = code_review.probe_model("")
    assert out["ok"] is True and out["model"] == "claude-haiku-4-5"
    assert seen == [None]


@pytest.mark.parametrize(
    ("error", "reason", "needle"),
    [
        (LLMModelNotFoundError("404 not_found"), "model_not_found", "does not offer"),
        (LLMAuthError("401"), "auth", "credentials"),
        (LLMTimeoutError("slow"), "timeout", "did not answer"),
        (RuntimeError("boom"), "error", "RuntimeError"),
    ],
)
def test_probe_failure_is_explained(monkeypatch, error, reason, needle):
    from src.artifacts import code_review

    _use(monkeypatch, lambda m: _fake_extractor("AnthropicExtractor", m, error=error))
    out = code_review.probe_model("claude-nope-9")
    assert out["ok"] is False
    assert out["reason"] == reason
    assert needle in out["detail"]


def test_probe_without_a_provider(monkeypatch):
    from src.artifacts import code_review

    _use(monkeypatch, _no_provider)
    out = code_review.probe_model("claude-opus-5-5")
    assert out["ok"] is False and out["reason"] == "not_configured"
    assert out["provider"] is None
    assert "No AI provider is configured" in out["detail"]


# -- the models list ---------------------------------------------------------


def test_models_is_admin_only(seeded_app):
    c = seeded_app["client"]
    assert c.get(_MODELS, headers=_auth(seeded_app["analyst_token"])).status_code == 403
    assert c.post(_TEST, json={"model": ""}, headers=_auth(seeded_app["analyst_token"])).status_code == 403


def test_models_lists_live_from_the_provider(seeded_app, monkeypatch):
    items = [_Item("claude-opus-5-5", "Claude Opus 5.5"), _Item("claude-haiku-4-5", "Claude Haiku 4.5")]
    _use(monkeypatch, lambda m: _fake_extractor("AnthropicExtractor", m or "claude-haiku-4-5", items=items))
    r = seeded_app["client"].get(_MODELS, headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["provider"] == "anthropic"
    assert body["source"] == "provider"
    assert body["default_model"] == "claude-haiku-4-5"
    assert body["current_model"] == ""
    assert [m["id"] for m in body["models"]] == ["claude-opus-5-5", "claude-haiku-4-5"]
    assert "Claude Opus 5.5" in body["models"][0]["label"]


def test_models_openai_compat_lists_ids(seeded_app, monkeypatch):
    items = [_Item("qwen3-32b")]
    _use(monkeypatch, lambda m: _fake_extractor("OpenAICompatExtractor", m or "qwen3-32b", items=items))
    body = seeded_app["client"].get(_MODELS, headers=_auth(seeded_app["admin_token"])).json()
    assert body["provider"] == "openai_compat" and body["source"] == "provider"
    assert body["models"] == [{"id": "qwen3-32b", "label": "qwen3-32b"}]


def test_models_falls_back_to_the_curated_list_when_listing_fails(seeded_app, monkeypatch):
    from connectors.llm.factory import CURRENT_CLAUDE_MODELS

    _use(
        monkeypatch,
        lambda m: _fake_extractor("AnthropicExtractor", m or "claude-haiku-4-5", items=RuntimeError("down")),
    )
    r = seeded_app["client"].get(_MODELS, headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["source"] == "curated"
    ids = [m["id"] for m in body["models"]]
    # Current models only, newest first — no retired ids from the price table.
    assert ids == list(CURRENT_CLAUDE_MODELS)


@pytest.mark.parametrize("answer", [{"ok": False}, {}, "ok", []])
def test_probe_refuses_a_model_that_does_not_return_the_requested_json(monkeypatch, answer):
    from src.artifacts import code_review

    _use(monkeypatch, lambda m: _fake_extractor("OpenAICompatExtractor", m or "qwen3-32b", answer=answer))
    out = code_review.probe_model("qwen3-32b")
    assert out["ok"] is False and out["reason"] == "bad_answer"


def test_models_openai_compat_offers_no_claude_ids_when_listing_fails(seeded_app, monkeypatch):
    _use(
        monkeypatch,
        lambda m: _fake_extractor("OpenAICompatExtractor", m or "qwen3-32b", items=RuntimeError("down")),
    )
    body = seeded_app["client"].get(_MODELS, headers=_auth(seeded_app["admin_token"])).json()
    assert body["provider"] == "openai_compat" and body["source"] == "curated"
    assert body["models"] == []


def test_models_vertex_uses_the_curated_list(seeded_app, monkeypatch):
    _use(monkeypatch, lambda m: _fake_extractor("VertexExtractor", m or "claude-haiku-4-5@20251001"))
    body = seeded_app["client"].get(_MODELS, headers=_auth(seeded_app["admin_token"])).json()
    assert body["provider"] == "vertex" and body["source"] == "curated"
    assert body["models"]


def test_models_without_a_provider(seeded_app, monkeypatch):
    _use(monkeypatch, _no_provider)
    r = seeded_app["client"].get(_MODELS, headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["provider"] is None and body["default_model"] is None


# -- the test button ---------------------------------------------------------


def test_test_endpoint_ok_and_audited(seeded_app, monkeypatch, audit):
    _use(monkeypatch, lambda m: _fake_extractor("AnthropicExtractor", m or "claude-haiku-4-5"))
    r = seeded_app["client"].post(_TEST, json={"model": "claude-opus-5-5"}, headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True and body["model"] == "claude-opus-5-5" and body["provider"] == "anthropic"
    row = [a for a in audit if a["action"] == "artifact.code_review.model_probe"][-1]
    assert row["params"]["ok"] is True and row["params"]["trigger"] == "test"


def test_test_endpoint_model_not_found(seeded_app, monkeypatch, audit):
    _use(monkeypatch, lambda m: _fake_extractor("AnthropicExtractor", m, error=LLMModelNotFoundError("nf")))
    r = seeded_app["client"].post(_TEST, json={"model": "claude-typo"}, headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is False and body["reason"] == "model_not_found"
    assert "claude-typo" in body["detail"]


def test_test_endpoint_no_provider(seeded_app, monkeypatch, audit):
    _use(monkeypatch, _no_provider)
    r = seeded_app["client"].post(_TEST, json={"model": ""}, headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200, r.text
    assert r.json()["reason"] == "not_configured"


# -- the save guard ----------------------------------------------------------


def _post(seeded_app, model: str):
    return seeded_app["client"].post(
        "/api/admin/server-config",
        json={"sections": {"artifacts": {"code_review": {"model": model}}}},
        headers=_auth(seeded_app["admin_token"]),
    )


def _overlay() -> dict:
    path = Path(os.environ["DATA_DIR"]) / "state" / "instance.yaml"
    return (yaml.safe_load(path.read_text()) or {}) if path.exists() else {}


@pytest.fixture
def probes(monkeypatch):
    """Record every probe; ``probes.fail`` makes the next ones fail."""
    calls: list[str] = []

    class P:
        fail = False

    def fake(model):
        calls.append(model)
        if P.fail:
            return {
                "ok": False,
                "provider": "anthropic",
                "model": model,
                "latency_ms": 3,
                "reason": "model_not_found",
                "detail": f"This provider does not offer the model '{model}'.",
            }
        return {"ok": True, "provider": "anthropic", "model": model, "latency_ms": 3, "reason": None, "detail": "ok"}

    monkeypatch.setattr("src.artifacts.code_review.probe_model", fake)
    P.calls = calls
    return P


def test_save_refuses_a_model_that_fails_the_probe(seeded_app, probes, audit):
    probes.fail = True
    r = _post(seeded_app, "claude-typo")
    assert r.status_code == 422, r.text
    assert "does not offer the model 'claude-typo'" in r.text
    assert "artifacts" not in _overlay()
    assert probes.calls == ["claude-typo"]
    row = [a for a in audit if a["action"] == "artifact.code_review.model_probe"][-1]
    assert row["params"]["ok"] is False and row["params"]["trigger"] == "save"


def test_save_accepts_a_model_that_passes_the_probe(seeded_app, probes):
    assert _post(seeded_app, "claude-opus-5-5").status_code == 200
    assert _overlay()["artifacts"]["code_review"]["model"] == "claude-opus-5-5"
    assert probes.calls == ["claude-opus-5-5"]


def test_save_of_empty_never_probes(seeded_app, probes):
    probes.fail = True
    assert _post(seeded_app, "").status_code == 200
    assert probes.calls == []


def test_save_of_the_unchanged_model_is_not_reprobed(seeded_app, probes):
    assert _post(seeded_app, "claude-opus-5-5").status_code == 200
    probes.fail = True
    assert _post(seeded_app, "claude-opus-5-5").status_code == 200
    assert probes.calls == ["claude-opus-5-5"]


def test_save_refuses_a_new_model_together_with_an_ai_change(seeded_app, probes):
    """The probe tests the STORED provider; with `ai` changing in the same
    save it would vouch for a provider the next review does not use."""
    r = seeded_app["client"].post(
        "/api/admin/server-config",
        json={
            "sections": {"ai": {"model": "claude-sonnet-5"}, "artifacts": {"code_review": {"model": "claude-opus-5-5"}}}
        },
        headers=_auth(seeded_app["admin_token"]),
    )
    assert r.status_code == 422, r.text
    assert "Save the AI settings first" in r.text
    assert probes.calls == []
    assert "artifacts" not in _overlay()

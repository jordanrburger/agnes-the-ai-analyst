"""The automatic artifact-summaries switch on /admin/server-config.

``artifacts.summaries.llm_enabled`` is ONE editable leaf of a section that is
otherwise locked (it holds the reader host and bucket credentials), so it has
its own ``GET/PUT /api/admin/artifacts/summaries`` rather than making the
whole ``artifacts`` section editable. Pinned here: admin-only, written to the
overlay under the right block, audited as ``instance_config.update`` with the
diff, refused when an env var pins it, and the model shown by name only.
"""

from __future__ import annotations

import pytest
import yaml

_URL = "/api/admin/artifacts/summaries"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def env(seeded_app, tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    (tmp_path / "state").mkdir(parents=True, exist_ok=True)
    for name in ("AGNES_ARTIFACTS_SUMMARIES_LLM_ENABLED", "AGNES_PUBLICATIONS_SUMMARIES_LLM_ENABLED"):
        monkeypatch.delenv(name, raising=False)
    from app.instance_config import reset_cache

    reset_cache()
    audit: list[dict] = []
    monkeypatch.setattr("app.api.artifacts_admin.log_safe", lambda **kw: audit.append(kw))
    yield seeded_app, tmp_path, audit
    reset_cache()


class _OpenAICompat:
    """Named like the real class so ``model_info`` maps it to its provider."""

    def __init__(self) -> None:
        self._model = "qwen3-32b"
        self._client = type("C", (), {"base_url": "http://gpu-box.internal:8000/v1/"})()
        self._api_key = "sk-never-shown"


_OpenAICompat.__name__ = "OpenAICompatExtractor"


def test_admin_only(env):
    app, _tmp, _audit = env
    c = app["client"]
    assert c.get(_URL, headers=_auth(app["analyst_token"])).status_code == 403
    assert c.put(_URL, json={"llm_enabled": True}, headers=_auth(app["analyst_token"])).status_code == 403


def test_toggle_writes_the_overlay_leaf_and_is_audited(env):
    app, tmp, audit = env
    c = app["client"]
    r = c.put(_URL, json={"llm_enabled": True}, headers=_auth(app["admin_token"]))
    assert r.status_code == 200, r.text
    assert r.json()["llm_enabled"] is True

    overlay = yaml.safe_load((tmp / "state" / "instance.yaml").read_text())
    assert overlay["artifacts"] == {"summaries": {"llm_enabled": True}}
    from app.instance_config import publications_config

    assert publications_config()["summaries_llm_enabled"] is True

    row = audit[-1]
    assert row["action"] == "instance_config.update" and row["resource"] == "instance.yaml"
    assert row["params"]["keys"] == ["artifacts.summaries.llm_enabled"]
    assert any(d["path"] == "artifacts.summaries.llm_enabled" and d["after"] is True for d in row["params"]["diff"])

    r = c.put(_URL, json={"llm_enabled": False}, headers=_auth(app["admin_token"]))
    assert r.json()["llm_enabled"] is False


def test_the_rest_of_the_artifacts_block_is_not_writable_here(env):
    app, tmp, _audit = env
    r = app["client"].put(
        _URL, json={"llm_enabled": True, "host": "evil.example.com"}, headers=_auth(app["admin_token"])
    )
    assert r.status_code == 200
    overlay = yaml.safe_load((tmp / "state" / "instance.yaml").read_text())
    assert "host" not in overlay["artifacts"]
    # And the section editor still refuses the section as a whole.
    r = app["client"].post(
        "/api/admin/server-config",
        json={"sections": {"artifacts": {"summaries": {"llm_enabled": True}}}},
        headers=_auth(app["admin_token"]),
    )
    assert r.status_code == 400


def test_a_legacy_publications_block_keeps_the_leaf(env):
    """Writing a lone `artifacts:` block would shadow a `publications:`
    block's reader host and bucket — the leaf goes where the config lives."""
    app, tmp, _audit = env
    (tmp / "state" / "instance.yaml").write_text(yaml.dump({"publications": {"host": "hub.example.com"}}))
    from app.instance_config import reset_cache

    reset_cache()
    r = app["client"].put(_URL, json={"llm_enabled": True}, headers=_auth(app["admin_token"]))
    assert r.status_code == 200
    overlay = yaml.safe_load((tmp / "state" / "instance.yaml").read_text())
    assert "artifacts" not in overlay
    assert overlay["publications"] == {"host": "hub.example.com", "summaries": {"llm_enabled": True}}


def test_an_env_pinned_switch_is_read_only(env, monkeypatch):
    app, _tmp, audit = env
    monkeypatch.setenv("AGNES_ARTIFACTS_SUMMARIES_LLM_ENABLED", "1")
    c = app["client"]
    got = c.get(_URL, headers=_auth(app["admin_token"])).json()
    assert got["llm_enabled"] is True and got["locked_by_env"] == "AGNES_ARTIFACTS_SUMMARIES_LLM_ENABLED"
    r = c.put(_URL, json={"llm_enabled": False}, headers=_auth(app["admin_token"]))
    assert r.status_code == 409 and r.json()["detail"]["error"] == "field_locked_by_deployment"
    assert audit == []


def test_shows_the_model_by_name_never_a_key(env, monkeypatch):
    app, _tmp, _audit = env
    monkeypatch.setattr("src.artifacts.summaries._extractor", lambda: _OpenAICompat())
    got = app["client"].get(_URL, headers=_auth(app["admin_token"])).json()
    assert got["model"] == {
        "configured": True,
        "provider": "openai_compat",
        "model": "qwen3-32b",
        "endpoint": "gpu-box.internal",
    }
    assert "sk-never-shown" not in str(got)


def test_no_model_configured(env, monkeypatch):
    app, _tmp, _audit = env

    def _none():
        raise ValueError("LLM not configured")

    monkeypatch.setattr("src.artifacts.summaries._extractor", _none)
    got = app["client"].get(_URL, headers=_auth(app["admin_token"])).json()
    assert got["model"]["configured"] is False and got["model"]["provider"] is None


def test_the_server_config_page_carries_the_panel(env):
    app, _tmp, _audit = env
    c = app["client"]
    c.cookies.set("access_token", app["admin_token"])
    try:
        body = c.get("/admin/server-config", headers={"Accept": "text/html"}).text
    finally:
        c.cookies.clear()
    assert 'id="artifact-summaries-section"' in body and 'id="asum-enabled"' in body
    assert "/api/admin/artifacts/summaries" in body
    assert "No server-side model configured — set one in the AI config" in body

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import content_systems as api
from app.auth.dependencies import get_current_user
from cli.commands import content_system as cli_mod
from src.content_systems import resolve
from src.content_systems.render import Header
from src.content_systems.schema import payload_digest, validate_payload
from tests._cli import CliRunner
from tests.content_systems.test_style_schema import _structure, _style

REF = "agnes/plain@1"
HEADER = Header(ref=REF, publisher="Agnes (built in)", provenance="product release")


def _found(raw):
    payload = validate_payload(raw)
    return resolve.ResolvedContentSystem("starter", REF, payload_digest(payload), payload, HEADER)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[get_current_user] = lambda: {"id": "someone"}
    app.dependency_overrides[api._require_postgres] = lambda: None
    monkeypatch.setattr(api, "_viewer", lambda user: "someone")
    return TestClient(app)


def _use(monkeypatch, raw):
    monkeypatch.setattr(api, "_resolve_or_raise", lambda ref, viewer: _found(raw))


def test_a_style_ref_runs_the_style_check_with_the_language(client, monkeypatch):
    _use(monkeypatch, _style())
    body = {"content_system": REF, "markdown": "The valve is closed by the operator.\n", "language": "en"}
    resp = client.post("/api/content-systems/check", json=body)
    assert resp.status_code == 200, resp.text
    result = resp.json()
    assert [f["code"] for f in result["findings"]] == ["passive_voice"]
    assert result["effective_language"] == "en"
    assert result["segmenter_version"] == 1
    assert result["skipped_checks"] == []
    assert result["checklist"].count("- [ ] Facts survive the rewrite.") == 1


def test_a_style_without_language_reports_skipped_checks(client, monkeypatch):
    _use(monkeypatch, _style())
    resp = client.post("/api/content-systems/check", json={"content_system": REF, "markdown": "Select Save.\n"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["effective_language"] == "unknown"
    assert "passive_voice" in resp.json()["skipped_checks"]


def test_a_structure_ref_still_runs_the_structure_check(client, monkeypatch):
    _use(monkeypatch, _structure())
    resp = client.post("/api/content-systems/check", json={"content_system": REF, "markdown": "# x\n"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["findings"][0]["code"] == "missing_section"
    assert resp.json().get("segmenter_version") is None


def test_a_malformed_language_is_refused(client, monkeypatch):
    _use(monkeypatch, _style())
    resp = client.post(
        "/api/content-systems/check", json={"content_system": REF, "markdown": "x", "language": "english"}
    )
    assert resp.status_code == 422


def test_the_cli_sends_the_language(monkeypatch, tmp_path):
    draft = tmp_path / "draft.md"
    draft.write_text("Hello.\n")
    sent = {}

    def fake_post(path, json=None, **kwargs):
        sent["path"], sent["json"] = path, json
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {"status": "checked", "findings": [], "checklist": "", "note": ""}
        return resp

    monkeypatch.setattr(cli_mod, "api_post", fake_post)
    result = CliRunner().invoke(
        cli_mod.content_system_app, ["check", REF, "--markdown", str(draft), "--language", "cs", "--json"]
    )
    assert result.exit_code == 0, result.output
    assert sent["json"]["language"] == "cs"
    assert json.loads(result.output)["status"] == "checked"
    CliRunner().invoke(cli_mod.content_system_app, ["check", REF, "--markdown", str(draft)])
    assert "language" not in sent["json"]

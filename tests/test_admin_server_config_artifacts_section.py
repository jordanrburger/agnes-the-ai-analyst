"""``artifacts.code_review.model`` in /admin/server-config.

Behaviour contract:
  - ``artifacts`` is an editable section for exactly one leaf,
    ``code_review.model`` — the model the security check for per-reader live
    data uses.
  - A save is read by the check on its very next run, no restart, and the
    section is classified ``live``.
  - Every other ``artifacts`` key is refused with a 422 and nothing is
    written: above all ``enabled`` (the ``artifacts`` switch, deliberately
    locked — turning the feature on needs a reader host, a bucket and a
    restart), and the deployment-owned ``host`` / ``object_store``.
  - An empty model clears it; the check then falls back to the ``ai:`` model.

``seeded_app`` sets DATA_DIR to a fresh tmp dir.
"""

from __future__ import annotations

import pytest
import yaml


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _post(seeded_app, artifacts: dict):
    return seeded_app["client"].post(
        "/api/admin/server-config",
        json={"sections": {"artifacts": artifacts}},
        headers=_auth(seeded_app["admin_token"]),
    )


def _overlay(seeded_app) -> dict:
    import os
    from pathlib import Path

    path = Path(os.environ["DATA_DIR"]) / "state" / "instance.yaml"
    return (yaml.safe_load(path.read_text()) or {}) if path.exists() else {}


def test_artifacts_is_editable_for_the_review_model_only(seeded_app):
    r = seeded_app["client"].get("/api/admin/server-config", headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert "artifacts" in body["editable_sections"]
    fields = body["known_fields"]["artifacts"]
    assert set(fields) == {"code_review"}
    assert set(fields["code_review"]["fields"]) == {"model"}
    assert "enabled" not in fields


def test_a_saved_model_is_used_by_the_next_check_without_a_restart(seeded_app):
    from src.artifacts.code_review import review_config

    r = _post(seeded_app, {"code_review": {"model": "claude-opus-5-5"}})
    assert r.status_code == 200, r.text
    assert r.json()["sections_effect"]["artifacts"] == "live"
    assert review_config()["model"] == "claude-opus-5-5"
    assert _overlay(seeded_app)["artifacts"]["code_review"]["model"] == "claude-opus-5-5"


def test_an_empty_model_falls_back_to_the_ai_model(seeded_app):
    from src.artifacts.code_review import review_config

    assert _post(seeded_app, {"code_review": {"model": "claude-opus-5-5"}}).status_code == 200
    assert _post(seeded_app, {"code_review": {"model": ""}}).status_code == 200
    assert review_config()["model"] is None


@pytest.mark.parametrize(
    "patch",
    [
        {"enabled": True},
        {"host": "hub.example.com"},
        {"object_store": {"bucket": "other-bucket"}},
        {"external_access": "deny"},
        {"code_review": {"enabled": False}},
        {"code_review": {"timeout_seconds": 5}},
    ],
)
def test_every_other_artifacts_key_is_refused_and_nothing_is_written(seeded_app, patch):
    r = _post(seeded_app, patch)
    assert r.status_code == 422, r.text
    assert "artifacts.code_review.model" in r.text
    assert "artifacts" not in _overlay(seeded_app)


@pytest.mark.parametrize("bad", [42, ["claude-opus-5-5"], {"id": "x"}])
def test_a_model_that_is_not_a_string_is_refused(seeded_app, bad):
    r = _post(seeded_app, {"code_review": {"model": bad}})
    assert r.status_code == 422, r.text
    assert "artifacts" not in _overlay(seeded_app)


def test_a_non_admin_cannot_save_it(seeded_app):
    r = seeded_app["client"].post(
        "/api/admin/server-config",
        json={"sections": {"artifacts": {"code_review": {"model": "claude-opus-5-5"}}}},
        headers=_auth(seeded_app["analyst_token"]),
    )
    assert r.status_code == 403, r.text

from __future__ import annotations

import json

import pytest
from fastapi import HTTPException

from app.api.store import _require_stable_content_kind
from tests.content_systems.test_style_schema import _style
from tests.test_store_content_systems import (  # noqa: F401
    _generated,
    _login,
    _payload,
    _upload,
    client,
)


def _style_payload():
    return _style() | {"skill": {"name": "plain-style", "title": "Plain", "description": "Short plain sentences."}}


def _create(client, headers, payload):  # noqa: F811
    resp = client.post("/api/store/entities/content-system", json={"payload": payload}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _put(client, headers, entity_id, payload):  # noqa: F811
    return client.put(f"/api/store/entities/{entity_id}/content-system", json={"payload": payload}, headers=headers)


def test_a_style_publishes_and_gets_a_new_version(client):  # noqa: F811
    _, headers = _login(client)
    entity_id = _create(client, headers, _style_payload())
    before = client.get(f"/api/store/entities/{entity_id}", headers=headers).json()["version"]
    resp = _put(client, headers, entity_id, _style_payload() | {"purpose": "Write so a busy reader understands."})
    assert resp.status_code == 200, resp.text
    assert resp.json()["id"] == entity_id
    assert resp.json()["version"] != before


def test_a_structure_cannot_become_a_style_through_the_payload_endpoint(client):  # noqa: F811
    _, headers = _login(client)
    entity_id = _create(client, headers, _payload())
    resp = _put(client, headers, entity_id, _style_payload() | {"skill": _payload()["skill"]})
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["code"] == "content_system_kind_changed"


def test_a_style_cannot_become_a_structure_through_the_payload_endpoint(client):  # noqa: F811
    _, headers = _login(client)
    entity_id = _create(client, headers, _style_payload())
    resp = _put(client, headers, entity_id, _payload() | {"skill": _style_payload()["skill"]})
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["code"] == "content_system_kind_changed"


def test_a_zip_upload_cannot_change_the_kind(client):  # noqa: F811
    _, headers = _login(client)
    entity_id = _create(client, headers, _payload())
    skill_md, payload = _generated(_style_payload() | {"skill": _payload()["skill"]})
    resp = _upload(
        client,
        headers,
        {"incident-review/SKILL.md": skill_md, "incident-review/content-system.json": payload},
        url=f"/api/store/entities/{entity_id}",
        method="put",
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["code"] == "content_system_kind_changed"


def test_dropping_the_payload_cannot_evade_the_kind(client):  # noqa: F811
    _, headers = _login(client)
    entity_id = _create(client, headers, _style_payload())
    plain_skill = "---\nname: plain-style\ndescription: Short plain sentences.\n---\n\n# Plain\n"
    resp = _upload(
        client,
        headers,
        {"plain-style/SKILL.md": plain_skill},
        url=f"/api/store/entities/{entity_id}",
        method="put",
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["code"] == "content_system_kind_changed"


def _tree(root, payload):
    skill = root / "skills" / "x"
    skill.mkdir(parents=True)
    (skill / "content-system.json").write_text(json.dumps(payload), encoding="utf-8")
    return root


def test_the_shared_boundary_refuses_a_kind_change_for_import_and_restore(tmp_path):
    from src.content_systems.schema import validate_payload

    structure = _tree(tmp_path / "a", validate_payload(_payload()))
    style = _tree(tmp_path / "b", validate_payload(_style_payload()))
    plain = tmp_path / "c"
    plain.mkdir()
    for previous, incoming in ((structure, style), (style, structure), (style, plain)):
        with pytest.raises(HTTPException) as exc:
            _require_stable_content_kind(previous, incoming)
        assert exc.value.status_code == 422
        assert exc.value.detail["code"] == "content_system_kind_changed"
    _require_stable_content_kind(style, style)
    _require_stable_content_kind(plain, style)

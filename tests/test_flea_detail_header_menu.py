from __future__ import annotations

import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from src.db import close_system_db
from tests.test_admin_store_submissions import _create_user, _seed_quarantined_entity

_DESC = "Description long enough to clear the content checks comfortably."


@pytest.fixture
def web_client(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-min-32-characters!!")
    (tmp_path / "state").mkdir()
    (tmp_path / "analytics").mkdir()
    (tmp_path / "extracts").mkdir()
    close_system_db()
    yield TestClient(shared_app)
    close_system_db()


def _upload_plugin(client: TestClient, cookies, name: str) -> str:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            ".claude-plugin/plugin.json",
            json.dumps({"name": name, "description": _DESC, "version": "0.1"}),
        )
        zf.writestr("skills/dummy/SKILL.md", f"---\nname: dummy\ndescription: {_DESC}\n---\n\n" + "Body text. " * 40)
    created = client.post(
        "/api/store/entities",
        files={"file": ("p.zip", buf.getvalue(), "application/zip")},
        data={"type": "plugin", "name": name, "description": _DESC},
        cookies=cookies,
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


def _set_visibility(entity_id: str, status: str) -> None:
    from src.repositories import store_entities_repo

    store_entities_repo().set_visibility(entity_id, status)


def _archive_item(html: str) -> str:
    anchor = html.index('id="owner-archive-btn"')
    return html[html.rindex("<", 0, anchor) : html.index(">", anchor) + 1]


def _assert_owner_may_withdraw(client: TestClient, cookies, entity_id: str) -> None:
    r = client.get(f"/marketplace/flea/{entity_id}", cookies=cookies)
    assert r.status_code == 200, r.text
    assert 'id="owner-archive-btn"' in r.text, "the owner has no withdraw control on their own pending upload"
    assert "disabled" not in _archive_item(r.text)
    assert "Delete is locked until checks finish" not in r.text
    assert client.delete(f"/api/store/entities/{entity_id}", cookies=cookies).status_code == 204


def test_redesigned_item_page_lets_the_owner_withdraw_a_pending_upload(web_client: TestClient, monkeypatch):
    monkeypatch.setenv("AGNES_INSTANCE_THEME", "paper")
    owner_id, cookies = _create_user(web_client, "owner@x.com")
    entity_id, _ = _seed_quarantined_entity(owner_id, "owner@x.com", "pending1", status="pending_llm")
    _set_visibility(entity_id, "pending")

    _assert_owner_may_withdraw(web_client, cookies, entity_id)


def test_redesigned_plugin_page_lets_the_owner_withdraw_a_pending_upload(web_client: TestClient, monkeypatch):
    monkeypatch.setenv("AGNES_INSTANCE_THEME", "paper")
    _, cookies = _create_user(web_client, "owner@x.com")
    entity_id = _upload_plugin(web_client, cookies, "pending-plugin")
    _set_visibility(entity_id, "pending")

    _assert_owner_may_withdraw(web_client, cookies, entity_id)


def test_flea_plugin_detail_names_the_served_cowork_plugin(web_client: TestClient):
    _, cookies = _create_user(web_client, "owner@x.com")
    entity_id = _upload_plugin(web_client, cookies, "cowork-plugin")
    _set_visibility(entity_id, "approved")
    assert web_client.post(f"/api/store/entities/{entity_id}/install", cookies=cookies).status_code == 200

    d = web_client.get(f"/api/marketplace/flea/{entity_id}/detail", cookies=cookies).json()

    assert d["prefixed_name"] == f"store-{entity_id}"
    z = web_client.get(f"/marketplace/cowork/{d['prefixed_name']}.zip", cookies=cookies)
    assert z.status_code == 200, z.text


def test_flea_skill_detail_has_no_standalone_cowork_plugin(web_client: TestClient):
    owner_id, cookies = _create_user(web_client, "owner@x.com")
    entity_id, _ = _seed_quarantined_entity(owner_id, "owner@x.com", "skill1", status="approved")

    d = web_client.get(f"/api/marketplace/flea/{entity_id}/detail", cookies=cookies).json()

    assert d["prefixed_name"] is None


def test_flea_plugin_detail_offers_no_cowork_name_before_it_is_served(web_client: TestClient):
    _, cookies = _create_user(web_client, "owner@x.com")
    entity_id = _upload_plugin(web_client, cookies, "unserved-plugin")
    _set_visibility(entity_id, "approved")

    d = web_client.get(f"/api/marketplace/flea/{entity_id}/detail", cookies=cookies).json()

    assert d["prefixed_name"] is None
    assert web_client.get(f"/marketplace/cowork/{f'store-{entity_id}'}.zip", cookies=cookies).status_code == 404


def test_flea_plugin_detail_names_a_required_plugin_before_any_install(web_client: TestClient):
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    _, owner_cookies = _create_user(web_client, "owner@x.com")
    entity_id = _upload_plugin(web_client, owner_cookies, "required-plugin")
    _set_visibility(entity_id, "approved")
    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    resource_grants_repo().create(everyone["id"], "store_entity", entity_id, requirement="required")
    reader_id, cookies = _create_user(web_client, "reader@x.com")
    user_group_members_repo().add_member(reader_id, everyone["id"], source="system_seed")

    d = web_client.get(f"/api/marketplace/flea/{entity_id}/detail", cookies=cookies).json()

    assert d["prefixed_name"] == f"store-{entity_id}"

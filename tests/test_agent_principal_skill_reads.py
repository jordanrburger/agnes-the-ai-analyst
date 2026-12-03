from __future__ import annotations

import uuid

import pytest

from app.auth.session_principal import AgentPrincipal
from app.chat.types import Surface
from src.repositories import agents_repo, chat_session_repo, store_entities_repo

OWNER_ID = "analyst1"
OWNER_EMAIL = "analyst@test.com"


def _agent_token(**modes) -> str:
    from app.auth.access import mint_agent_session_jwt

    agent_id = str(uuid.uuid4())
    kwargs = {
        "id": agent_id,
        "owner_user_id": OWNER_ID,
        "name": "Skill Reader",
        "slug": f"skill-reader-{uuid.uuid4().hex[:8]}",
        "plugins_mode": "selected",
        "connections_mode": "all",
        "tables_mode": "all",
        "memory_mode": "all",
    }
    kwargs.update(modes)
    agents_repo().create(**kwargs)
    session = chat_session_repo().create_session(user_email=OWNER_EMAIL, surface=Surface.WEB, agent_id=agent_id)
    return mint_agent_session_jwt(session.id)


def _entity(visibility: str, type_: str = "skill") -> str:
    entity_id = uuid.uuid4().hex
    store_entities_repo().create(
        id=entity_id,
        owner_user_id=OWNER_ID,
        owner_username="analyst",
        type=type_,
        name=f"fixture-{entity_id[:8]}",
        description="fixture",
        category=None,
        version="v1",
        visibility_status=visibility,
    )
    return entity_id


def _get(client, token, path):
    return client.get(path, headers={"Authorization": f"Bearer {token}"})


def _assert_interactive_refusal(r):
    assert r.status_code == 403, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "unsupported_action"
    assert detail["reason"] == "interactive_session_required"


@pytest.fixture
def client(seeded_app):
    return seeded_app["client"]


@pytest.mark.parametrize(
    "path",
    [
        "/api/store/entities/{id}",
        "/api/store/entities/{id}/markdown",
        "/api/marketplace/flea/{id}/detail",
        "/api/marketplace/flea/{id}/viewer",
    ],
)
def test_approved_detail_reads_are_a_typed_refusal_for_an_agent(client, path):
    entity_id = _entity("approved")
    _assert_interactive_refusal(_get(client, _agent_token(), path.format(id=entity_id)))


@pytest.mark.parametrize(
    "path",
    [
        "/api/store/entities/{id}",
        "/api/store/entities/{id}/markdown",
        "/api/marketplace/flea/{id}/detail",
        "/api/marketplace/flea/{id}/viewer",
        "/api/store/entities/{id}/files",
    ],
)
def test_unapproved_reads_are_a_not_found_for_an_agent(client, path):
    entity_id = _entity("pending")
    r = _get(client, _agent_token(), path.format(id=entity_id))
    assert r.status_code == 404, r.text
    assert r.json()["detail"] == "entity_not_found"


@pytest.mark.parametrize(
    "path",
    [
        "/api/store/entities/{id}",
        "/api/store/entities/{id}/markdown",
        "/api/marketplace/flea/{id}/detail",
    ],
)
def test_missing_entity_is_the_same_not_found_for_an_agent(client, path):
    r = _get(client, _agent_token(), path.format(id=uuid.uuid4().hex))
    assert r.status_code == 404, r.text


def test_approved_asset_read_still_works_for_an_agent(client):
    entity_id = _entity("approved")
    r = _get(client, _agent_token(), f"/api/store/entities/{entity_id}/files")
    assert r.status_code == 200, r.text
    assert r.json() == {"files": []}


def test_owner_still_reads_their_own_pending_entity(client, seeded_app):
    entity_id = _entity("pending")
    r = _get(client, seeded_app["analyst_token"], f"/api/store/entities/{entity_id}")
    assert r.status_code == 200, r.text
    assert r.json()["id"] == entity_id


def _skill_stub(monkeypatch, served):
    import src.marketplace_filter as mf
    from app.api import v2_marketplace

    calls = []

    def _resolve(conn, user, **kwargs):
        calls.append(user)
        return list(served)

    def _skills(marketplace_id, plugin_name, source=None):
        return [
            v2_marketplace.SkillEntry(
                marketplace_id=marketplace_id,
                plugin_name=plugin_name,
                skill_name="s",
                name=f"{marketplace_id}/{plugin_name}",
                body=str(source),
            )
        ]

    monkeypatch.setattr(mf, "resolve_user_marketplace", _resolve)
    monkeypatch.setattr(v2_marketplace, "_skills_for_plugin", _skills)
    return calls


def test_skills_listing_for_an_agent_is_its_scoped_curated_set(client, monkeypatch):
    served = [
        {"source": "marketplace", "marketplace_id": "mk", "original_name": "p1", "raw": {"source": "./"}},
        {"source": "store", "marketplace_id": "store", "original_name": "notes", "raw": {}},
        {"source": "store-bundle", "marketplace_id": "store", "original_name": "flea", "raw": {}},
    ]
    calls = _skill_stub(monkeypatch, served)
    r = _get(client, _agent_token(), "/api/v2/marketplace/skills")
    assert r.status_code == 200, r.text
    skills = r.json()["skills"]
    assert [s["name"] for s in skills] == ["mk/p1"]
    assert skills[0]["body"] == "./"
    assert len(calls) == 1
    assert isinstance(calls[0], AgentPrincipal)


def test_skills_listing_for_a_human_does_not_take_the_principal_path(client, seeded_app, monkeypatch):
    calls = _skill_stub(monkeypatch, [])
    r = _get(client, seeded_app["analyst_token"], "/api/v2/marketplace/skills")
    assert r.status_code == 200, r.text
    assert calls == []


def test_builder_save_stores_canonical_plugin_scope(client, seeded_app, chat_setup_off):
    from src.repositories import marketplace_registry_repo

    entity_id = _entity("approved")
    slug = f"mk{uuid.uuid4().hex[:8]}"
    marketplace_registry_repo().register(id=slug, name=slug, url="https://example.com/mk.git")
    r = client.post(
        "/api/v1/agents",
        json={
            "name": "Canonical Scope",
            "slug": f"canonical-{uuid.uuid4().hex[:8]}",
            "plugins": [f"flea-{entity_id}", f"curated-{slug}/p1", f"curated-{slug}/p1", "flea-missing"],
        },
        headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
    )
    assert r.status_code == 201, r.text
    agent_id = r.json()["id"]
    plugins = sorted(row["item_id"] for row in agents_repo().get_scope(agent_id) if row["item_type"] == "plugin")
    assert plugins == sorted([entity_id, f"{slug}/p1", "flea-missing"])

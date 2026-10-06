from __future__ import annotations

import pytest

from app.auth.session_principal import AgentPrincipal
from src.content_systems import resolve, starters
from src.repositories import store_entities_repo, store_submissions_repo
from tests.test_store_content_systems import _login, _payload, client  # noqa: F401


def _publish(client, headers, **body):  # noqa: F811
    resp = client.post("/api/store/entities/content-system", json={"payload": _payload(), **body}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _set_status(entity_id, version, status):
    entity = store_entities_repo().get(entity_id)
    entry = next(e for e in entity["version_history"] if int(e["n"]) == version)
    store_submissions_repo().update_status(entry["submission_id"], status=status, allow_terminal_overwrite=True)


def test_a_starter_resolves_with_its_pinned_digest():
    latest = starters.latest_versions()[0]
    found = resolve.resolve(latest.ref, "anyone")
    assert found.kind == "starter"
    assert found.digest == latest.digest
    assert resolve.verify_pinned(latest.ref, latest.digest, "anyone").ref == latest.ref


def test_a_changed_digest_is_refused():
    latest = starters.latest_versions()[0]
    with pytest.raises(resolve.ContentSystemInvalid):
        resolve.verify_pinned(latest.ref, "0" * 64, "anyone")


@pytest.mark.parametrize("text", ["agnes/data-report", "agnes/data-report@0", "agnes/../x@1", "nope", 42, None])
def test_malformed_references_are_invalid(text):
    with pytest.raises(resolve.ContentSystemInvalid):
        resolve.resolve(text, "anyone")


def test_an_unknown_starter_is_not_found():
    with pytest.raises(resolve.ContentSystemNotFound):
        resolve.resolve("agnes/no-such-thing@1", "anyone")


def test_a_store_version_resolves_only_once_approved(client):  # noqa: F811
    user_id, headers = _login(client)
    entity_id = _publish(client, headers)
    _set_status(entity_id, 1, "pending_llm")
    with pytest.raises(resolve.ContentSystemInvalid):
        resolve.resolve(f"{entity_id}@1", user_id)
    _set_status(entity_id, 1, "approved")
    found = resolve.resolve(f"{entity_id}@1", user_id)
    assert found.kind == "store"
    assert found.payload["skill"]["name"] == "incident-review"
    assert found.header.provenance == "approved without an automated review"


def test_resolution_is_exact_version(client):  # noqa: F811
    user_id, headers = _login(client)
    entity_id = _publish(client, headers)
    _set_status(entity_id, 1, "approved")
    with pytest.raises(resolve.ContentSystemNotFound):
        resolve.resolve(f"{entity_id}@2", user_id)


def test_a_blocked_version_is_refused_even_to_its_owner(client):  # noqa: F811
    user_id, headers = _login(client)
    entity_id = _publish(client, headers)
    _set_status(entity_id, 1, "blocked_llm")
    with pytest.raises(resolve.ContentSystemInvalid):
        resolve.resolve(f"{entity_id}@1", user_id)


def test_a_private_content_system_resolves_for_its_owner_only(client):  # noqa: F811
    owner_id, headers = _login(client)
    entity_id = _publish(client, headers, access="private")
    _set_status(entity_id, 1, "unpublished")
    assert resolve.resolve(f"{entity_id}@1", owner_id).header.provenance == "not reviewed (private)"
    other_id, _ = _login(client, email="other@example.com")
    with pytest.raises(resolve.ContentSystemNotFound):
        resolve.resolve(f"{entity_id}@1", other_id)


def test_a_restricted_agent_resolves_as_its_owner(client):  # noqa: F811
    owner_id, headers = _login(client)
    entity_id = _publish(client, headers, access="private")
    principal = AgentPrincipal(
        session_id="s", agent_id="a", owner_user_id=owner_id, owner_email="author@example.com", intersection={}
    )
    viewer = resolve.viewer_user_id(principal)
    assert viewer == owner_id
    assert resolve.resolve(f"{entity_id}@1", viewer).kind == "store"


def test_listing_offers_starters_and_visible_store_content_systems(client):  # noqa: F811
    user_id, headers = _login(client)
    entity_id = _publish(client, headers)
    _set_status(entity_id, 1, "approved")
    store_entities_repo().set_visibility(entity_id, "approved")
    refs = [item["ref"] for item in resolve.list_available(user_id)]
    assert {s.ref for s in starters.latest_versions()} <= set(refs)
    assert f"{entity_id}@1" in refs


def test_a_restricted_agent_never_inherits_its_owners_admin_reach(client, monkeypatch):  # noqa: F811
    from tests.test_store_content_systems import _login as login

    _, headers = _login(client)
    entity_id = _publish(client, headers, access="private")
    _set_status(entity_id, 1, "unpublished")
    admin_id, _ = login(client, email="boss@example.com")
    monkeypatch.setattr("app.auth.access.is_user_admin", lambda user_id, *a, **k: user_id == admin_id)
    assert resolve.resolve(f"{entity_id}@1", admin_id).kind == "store"
    principal = AgentPrincipal(
        session_id="s", agent_id="a", owner_user_id=admin_id, owner_email="boss@example.com", intersection={}
    )
    with pytest.raises(resolve.ContentSystemNotFound):
        resolve.resolve(f"{entity_id}@1", resolve.viewer_user_id(principal))
    monkeypatch.setattr("app.auth.access.can_access", lambda *a, **k: True)
    with pytest.raises(resolve.ContentSystemNotFound):
        resolve.resolve(f"{entity_id}@1", resolve.viewer_user_id(principal))


def test_an_archived_private_content_system_is_not_public(client):  # noqa: F811
    _, headers = _login(client)
    entity_id = _publish(client, headers, access="private")
    entity = store_entities_repo().get(entity_id)
    entity["visibility_status"] = "archived"
    assert not resolve._visible(entity, "someone-else")


def test_listing_pages_past_the_first_store_page(client, monkeypatch):  # noqa: F811
    user_id, headers = _login(client)
    entity_id = _publish(client, headers)
    _set_status(entity_id, 1, "approved")
    store_entities_repo().set_visibility(entity_id, "approved")
    monkeypatch.setattr(resolve, "LIST_PAGE", 1)
    for name in ("filler-one", "filler-two"):
        made = client.post(
            "/api/store/entities/from-markdown",
            json={
                "name": name,
                "description": "Use when padding the Store listing so paging past one page is exercised",
                "skill_md": "Body line explaining the skill. " * 12,
            },
            headers=headers,
        )
        assert made.status_code == 201, made.text
    assert f"{entity_id}@1" in [item["ref"] for item in resolve.list_available(user_id)]

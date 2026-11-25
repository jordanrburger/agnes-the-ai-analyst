from __future__ import annotations

import pytest

from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only

HOST = "hub.agnes.example.com"
MAIN_URL = "https://agnes.example.com"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", HOST)
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    monkeypatch.setenv("PUBLIC_URL", MAIN_URL)
    from app import switches

    real = switches.switch_value
    on = {"artifact_knowledge_spaces", "artifact_space_reader", "artifact_space_map"}
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name in on else real(name))
    return on


@pytest.fixture
def world(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("Artifacts tables are Postgres-only (A3 ratchet)")
    c = seeded_app_both["client"]
    owner, teammate = _auth(seeded_app_both["admin_token"]), _auth(seeded_app_both["analyst_token"])

    def publish(title, audience):
        r = c.post(
            "/api/artifacts",
            json={"html": f"<h1>{title}</h1>", "title": title, "visibility": "instance", "instance_audience": audience},
            headers=owner,
        )
        assert r.status_code == 201, r.text
        return r.json()

    space = publish("Handbook", "everyone")
    hidden = publish("Salary bands", "shared")
    assert c.put(f"/api/artifacts/{space['id']}/space", json={"enabled": True}, headers=owner).status_code == 204
    r = c.put(f"/api/artifacts/{space['id']}/space-members/{hidden['id']}", json={}, headers=owner)
    assert r.status_code == 204, r.text
    return {"client": c, "owner": owner, "teammate": teammate, "space": space, "hidden": hidden}


def _node(world, who, artifact_id):
    r = world["client"].get(f"/api/artifacts/{world['space']['id']}/space-map", headers=world[who])
    assert r.status_code == 200, r.text
    return next(node for node in r.json()["nodes"] if node["artifact_id"] == artifact_id)


def test_a_locked_document_offers_an_access_request_to_a_person_who_may_ask(world):
    locked = _node(world, "teammate", world["hidden"]["id"])
    assert locked["locked"] and locked["access_reason"] == "no_access"
    expected = f"{MAIN_URL}/artifacts-access?share={world['hidden']['share_id']}"
    assert locked["request_access_url"] == expected
    assert locked["access_url"] == expected and locked["action_label"] == "Request access"


def test_a_readable_document_offers_no_access_request(world):
    readable = _node(world, "owner", world["hidden"]["id"])
    assert not readable["locked"]
    assert readable["request_access_url"] is None and readable["action_label"] is None


def _index(world, who, **params):
    params.setdefault("include_locked", "true")
    r = world["client"].get(f"/api/artifacts/{world['space']['id']}/space-index", headers=world[who], params=params)
    assert r.status_code == 200, r.text
    return r.json()


def _items(index):
    return [item for group in index["groups"] for item in group["items"]]


def test_the_overview_lists_a_locked_document_by_title_only(world):
    index = _index(world, "teammate")
    [locked] = [item for item in _items(index) if item["id"] == world["hidden"]["id"]]
    assert locked["locked"] and locked["title"] == "Salary bands"
    assert locked["url"] is None and locked["summary"] is None and locked["cover_url"] is None
    assert locked["request_access_url"] == f"{MAIN_URL}/artifacts-access?share={world['hidden']['share_id']}"
    assert not index["partial"]


def test_the_overview_and_the_map_count_the_same_documents(world):
    r = world["client"].get(f"/api/artifacts/{world['space']['id']}/space-map", headers=world["teammate"])
    mapped = {node["artifact_id"] for node in r.json()["nodes"] if node["parent_id"]}
    assert {item["id"] for item in _items(_index(world, "teammate"))} == mapped


def test_a_readable_document_is_not_locked_in_the_overview(world):
    [item] = [item for item in _items(_index(world, "owner")) if item["id"] == world["hidden"]["id"]]
    assert not item["locked"] and item["request_access_url"] is None and item["url"]


def test_the_overview_filter_matches_a_locked_title_and_markdown_marks_it(world):
    assert [item["title"] for item in _items(_index(world, "teammate", q="salary"))] == ["Salary bands"]
    markdown = _index(world, "teammate", representation="markdown")["markdown"]
    assert any("Salary bands" in line and "locked" in line for line in markdown.splitlines())


def test_the_overview_keeps_hiding_locked_documents_unless_asked(world):
    index = _index(world, "teammate", include_locked="false")
    assert world["hidden"]["id"] not in {item["id"] for item in _items(index)}
    assert index["partial"]


def test_the_overview_shows_no_locked_documents_while_the_map_is_off(world, _artifacts_env):
    _artifacts_env.discard("artifact_space_map")
    index = _index(world, "teammate")
    assert world["hidden"]["id"] not in {item["id"] for item in _items(index)}

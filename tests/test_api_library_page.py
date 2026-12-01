"""GET /api/library/page, /folders/{id}/files and /facets/{facet} — the data behind the React Library page."""

from __future__ import annotations

import hashlib
import io
import uuid

import pytest

from app.auth.jwt import create_access_token
from app.library_model import LibraryQuery, build_library_model
from app.library_page import PAGE_ROW_DEFAULTS

FORBIDDEN = {
    "search",
    "stack_endpoint",
    "stack_body",
    "stack_remove_endpoint",
    "stack_addable",
    "stack_removable",
    "owner_key",
    "_usage_key",
    "_wire_kind",
    "children",
    "kind",
    "href",
    "in_stack",
    "prehidden",
}


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _collection(seeded, name: str, token: str) -> dict:
    r = seeded["client"].post("/api/collections", json={"name": name}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _upload(seeded, cid: str, filename: str, token: str):
    r = seeded["client"].post(
        f"/api/collections/{cid}/files",
        files={"files": (filename, io.BytesIO(b"# doc\n" + b"x" * 300), "text/markdown")},
        headers=_auth(token),
    )
    assert r.status_code in (200, 201), r.text


def _folder(seeded, name: str, token: str, count: int) -> dict:
    col = _collection(seeded, name, token)
    for i in range(count):
        _upload(seeded, col["id"], f"f-{i:03d}.md", token)
    return col


def _page(seeded, token_key: str = "analyst_token"):
    r = seeded["client"].get("/api/library/page", headers=_auth(seeded[token_key]))
    assert r.status_code == 200, r.text
    return r.json()


def _rows(body: dict) -> list[dict]:
    return [r for s in body["sections"] for r in s["rows"]]


@pytest.fixture
def seeded(tmp_path, monkeypatch, seeded_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return seeded_app


def test_page_row_allowlist_is_exact(seeded):
    _folder(seeded, "Allowlist Folder", seeded["analyst_token"], 2)
    body = _page(seeded)
    rows = _rows(body)
    assert rows
    for row in rows:
        assert set(row["page"]) == set(PAGE_ROW_DEFAULTS)
        assert not (set(row["page"]) & FORBIDDEN)
        assert not ((set(row) - {"kind"}) & FORBIDDEN)
        assert set(row) - {"connection"} == {
            "key",
            "kind",
            "id",
            "backing",
            "name",
            "description",
            "owner",
            "sharing",
            "access",
            "detail_path",
            "used_by",
            "page",
        }


def test_stored_file_search_uses_the_same_date_free_name_as_the_page(seeded):
    token = seeded["analyst_token"]
    title = "8bc844fd-679b-4259-8a60-e783c216b3d4-20261022-005932-1.md"
    filename = "0123456789abcdef0123456789abcdef.md"
    collection = _collection(seeded, title, token)
    _upload(seeded, collection["id"], filename, token)
    row = next(row for row in _rows(_page(seeded)) if row["id"] == collection["id"])
    assert row["page"]["match_terms"] == f"{filename} Document uploaded"

    for query, found in (("Document uploaded", True), (filename, True), ("Document uploaded Jan 1", False)):
        response = seeded["client"].get("/api/library", params={"query": query}, headers=_auth(token))
        assert response.status_code == 200, response.text
        rows = [r for t in response.json()["tabs"] for s in t["sections"] for r in s["rows"]]
        assert any(r["id"] == collection["id"] for r in rows) is found


def test_envelope_keys(seeded):
    body = _page(seeded)
    assert set(body) == {
        "tabs",
        "counts",
        "sections",
        "definitions",
        "load_errors",
        "grantable_exists",
        "connected",
        "show_unverified_trust",
        "entity_facets",
        "add_menu",
        "narrowed",
        "lede",
        "destination",
        "folder_peek",
        "knowledge_map",
        "knowledge",
        "is_admin",
        "user_id",
    }
    assert set(body["add_menu"]) == {
        "source",
        "tools",
        "package",
        "apps",
        "build",
        "upload",
        "agent",
    }
    assert body["user_id"] == "analyst1"
    assert body["is_admin"] is False
    assert body["add_menu"]["source"] is False


def test_pat_is_refused(seeded):
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    jwt_token = create_access_token(user_id="analyst1", email="analyst@test.com", token_id=token_id, typ="pat")
    access_token_repo().create(
        id=token_id,
        user_id="analyst1",
        name="test-pat",
        token_hash=hashlib.sha256(jwt_token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        surface="all",
    )
    r = seeded["client"].get("/api/library/page", headers=_auth(jwt_token))
    assert r.status_code == 403


def test_anonymous_is_refused(seeded):
    assert seeded["client"].get("/api/library/page").status_code in (401, 403)


def test_rows_match_build_library_model_for_member_and_admin(seeded):
    from app.auth_context import build_auth_context
    from src.db import get_system_db
    from src.repositories import users_repo

    _folder(seeded, "Member Folder", seeded["analyst_token"], 1)
    _folder(seeded, "Admin Folder", seeded["admin_token"], 1)
    conn = get_system_db()
    try:
        for token_key, uid in (("analyst_token", "analyst1"), ("admin_token", "admin1")):
            user = users_repo().get_by_id(uid)
            model = build_library_model(build_auth_context(user, conn=conn), LibraryQuery(), conn)
            expected = sorted(c["key"] for sec in model["library_sections"] for c in sec["rows"])
            got = sorted(r["key"] for r in _rows(_page(seeded, token_key)))
            assert got == expected
    finally:
        conn.close()
    analyst_names = {r["name"] for r in _rows(_page(seeded))}
    assert "Member Folder" in analyst_names or "Admin Folder" not in analyst_names
    assert "Admin Folder" not in analyst_names


def test_admin_flags(seeded):
    body = _page(seeded, "admin_token")
    assert body["is_admin"] is True
    assert body["add_menu"]["source"] and body["add_menu"]["package"] and body["add_menu"]["tools"]
    assert body["add_menu"]["upload"] and body["add_menu"]["build"]


def test_narrowed_mode(seeded, monkeypatch):
    monkeypatch.setattr("app.instance_config.get_named_browse_destinations_enabled", lambda: True)
    _folder(seeded, "Narrow Folder", seeded["admin_token"], 1)
    body = _page(seeded, "admin_token")
    assert body["narrowed"] is True
    assert {s["key"] for s in body["sections"]} <= {"files", "data_app"}
    assert body["add_menu"]["build"] is False and body["add_menu"]["source"] is False
    assert body["add_menu"]["upload"] is True
    assert "shelf" in body["lede"]


@pytest.mark.parametrize(
    ("destination", "sections", "package"),
    [
        ("data_packages", {"data_package", "recipe"}, True),
        ("memory", {"memory_domain"}, False),
        ("marketplace", {"skill", "plugin", "mcp_source"}, False),
    ],
)
def test_named_destination(seeded, monkeypatch, destination, sections, package):
    monkeypatch.setattr("app.instance_config.get_named_browse_destinations_enabled", lambda: True)
    r = seeded["client"].get(
        "/api/library/page", params={"destination": destination}, headers=_auth(seeded["admin_token"])
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["narrowed"] is True
    assert {s["key"] for s in body["sections"]} <= sections
    assert body["destination"]["key"] == destination
    assert body["destination"]["empty"]["title"]
    assert body["add_menu"]["package"] is package and body["add_menu"]["upload"] is False
    if destination != "memory":
        assert body["destination"]["received_items"] is None


def test_destination_is_refused_when_unknown_or_switched_off(seeded, monkeypatch):
    def get(destination):
        return seeded["client"].get(
            "/api/library/page", params={"destination": destination}, headers=_auth(seeded["admin_token"])
        )

    monkeypatch.setattr("app.instance_config.get_named_browse_destinations_enabled", lambda: False)
    assert get("data_packages").status_code == 404
    monkeypatch.setattr("app.instance_config.get_named_browse_destinations_enabled", lambda: True)
    assert get("agents").status_code == 422


def test_knowledge_flag_is_false_by_default(seeded):
    assert _page(seeded)["knowledge"] is False


def test_knowledge_drops_memory_from_the_plain_page_only(seeded, monkeypatch):
    monkeypatch.setattr("app.instance_config.get_knowledge_enabled", lambda: True)
    body = _page(seeded, "admin_token")
    assert body["knowledge"] is True
    assert "memory_domain" not in {s["key"] for s in body["sections"]}
    r = seeded["client"].get(
        "/api/library/page", params={"destination": "memory"}, headers=_auth(seeded["admin_token"])
    )
    assert r.status_code == 200, r.text
    assert r.json()["destination"]["key"] == "memory"
    r = seeded["client"].get(
        "/api/library/page", params={"destination": "data_packages"}, headers=_auth(seeded["admin_token"])
    )
    assert r.status_code == 404


def test_knowledge_makes_tabs_counts_and_definitions_consistent(seeded, monkeypatch):
    before = _page(seeded, "admin_token")
    monkeypatch.setattr("app.instance_config.get_knowledge_enabled", lambda: True)
    body = _page(seeded, "admin_token")
    memory = sum(s["count"] for s in before["sections"] if s["key"] == "memory_domain")
    by_key = {t["key"]: t["count"] for t in before["tabs"]}
    assert {t["key"]: t["count"] for t in body["tabs"]}["knowledge"] == by_key["knowledge"] - memory
    assert body["counts"]["knowledge"] == before["counts"]["knowledge"] - memory
    assert body["definitions"] is None


def test_knowledge_keeps_the_narrowed_library_when_named_destinations_are_on(seeded, monkeypatch):
    monkeypatch.setattr("app.instance_config.get_knowledge_enabled", lambda: True)
    monkeypatch.setattr("app.instance_config.get_named_browse_destinations_enabled", lambda: True)
    body = _page(seeded, "admin_token")
    assert body["narrowed"] is True and body["knowledge"] is True
    assert {s["key"] for s in body["sections"]} <= {"files", "data_app"}


@pytest.mark.parametrize(
    ("key", "switch", "expected"),
    [
        ("data_packages_named", False, "/library?section=data_package"),
        ("memory_named", False, "/library?section=memory_domain"),
        ("data_packages_named", True, None),
        ("memory_named", True, None),
    ],
)
def test_destination_pages_fall_back_to_the_library_band(key, switch, expected, monkeypatch):
    from app.web.spa import REDIRECTS

    monkeypatch.setattr("app.instance_config.get_named_browse_destinations_enabled", lambda: switch)
    assert REDIRECTS[key](None, None) == expected


def test_mark_journey_fires(seeded, monkeypatch):
    calls = []
    monkeypatch.setattr("app.services.journey.mark_journey", lambda uid, **flags: calls.append((uid, flags)))
    _page(seeded)
    assert ("analyst1", {"explored_stack": True}) in calls


def test_folder_files_peek_and_search(seeded):
    tok = seeded["admin_token"]
    col = _folder(seeded, "Peek Folder", tok, 14)
    r = seeded["client"].get(f"/api/library/folders/{col['id']}/files", headers=_auth(tok))
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["files"]) == 10
    assert body["total"] == 14 and body["hidden"] == 4
    assert body["slug"] == col["slug"]
    for f in body["files"]:
        assert set(f["page"]) == set(PAGE_ROW_DEFAULTS)
        assert f["page"]["parent_id"] == col["id"]
        assert f["detail_path"].startswith(f"/library/{col['slug']}/f/")

    r = seeded["client"].get(f"/api/library/folders/{col['id']}/files", params={"q": "f-00"}, headers=_auth(tok))
    body = r.json()
    assert body["total"] == 10 and len(body["files"]) == 10
    assert all("f-00" in f["name"] for f in body["files"])

    r = seeded["client"].get(
        f"/api/library/folders/{col['id']}/files", params={"q": "f-", "limit": 500}, headers=_auth(tok)
    )
    assert len(r.json()["files"]) == 14


def test_folder_files_access_contract(seeded):
    admin, member = seeded["admin_token"], seeded["analyst_token"]
    col = _folder(seeded, "Locked Folder", admin, 3)
    c = seeded["client"]
    assert c.get("/api/library/folders/nope/files", headers=_auth(admin)).status_code == 404
    assert c.get(f"/api/library/folders/{col['id']}/files", headers=_auth(member)).status_code == 404
    assert c.get(f"/api/library/folders/{col['id']}/files", headers=_auth(admin)).status_code == 200


def test_a_per_file_grant_does_not_expose_siblings(seeded):
    from app.auth.group_sync import ensure_everyone_membership
    from app.resource_types import ResourceType

    admin, member = seeded["admin_token"], seeded["analyst_token"]
    col = _folder(seeded, "One Shared File", admin, 3)
    fid = (
        seeded["client"].get(f"/api/collections/{col['id']}/files", headers=_auth(admin)).json()["files"][0]["file_id"]
    )
    assert ensure_everyone_membership("analyst1", added_by="test")
    groups = seeded["client"].get("/api/sharing/groups", headers=_auth(admin)).json()
    everyone = next(g for g in groups if g["is_everyone"])
    r = seeded["client"].put(
        f"/api/sharing/{ResourceType.CORPUS_FILE.value}/{fid}",
        json={"group_ids": [everyone["id"]]},
        headers=_auth(admin),
    )
    assert r.status_code == 200, r.text
    assert seeded["client"].get(f"/library/{col['slug']}/f/{fid}", headers=_auth(member)).status_code == 200
    assert seeded["client"].get(f"/api/library/folders/{col['id']}/files", headers=_auth(member)).status_code == 404


def test_folders_route_is_not_shadowed_by_the_kind_route(seeded):
    admin = seeded["admin_token"]
    col = _folder(seeded, "Shadow Folder", admin, 1)
    r = seeded["client"].get(f"/api/library/folders/{col['id']}/files", headers=_auth(admin))
    assert r.status_code == 200
    assert "files" in r.json() and "row" not in r.json()


def test_facets_alias(seeded, monkeypatch):
    admin = seeded["admin_token"]
    c = seeded["client"]
    unknown_legacy = c.get("/library/facets/nonsense", headers=_auth(admin))
    unknown_alias = c.get("/api/library/facets/nonsense", headers=_auth(admin))
    assert unknown_alias.status_code == unknown_legacy.status_code
    legacy = c.get("/library/facets/client", headers=_auth(admin))
    alias = c.get("/api/library/facets/client", headers=_auth(admin))
    assert alias.status_code == legacy.status_code
    assert alias.json() == legacy.json()
    assert set(alias.json()) == {"values"}


@pytest.mark.parametrize(
    ("named", "plugins", "query", "expected"),
    [
        (False, True, "sel=mcp_source%3Alin", None),
        (False, False, "view=plugins&sel=plugin%3Ax", "/library?view=skills&sel=plugin%3Ax"),
        (True, True, "sel=mcp_source%3Alin&connected=lin", "/settings/connections?source=lin&connected=lin"),
        (True, False, "view=skills&q=lint", "/marketplace?view=skills&q=lint"),
    ],
)
def test_plugins_keeps_the_named_destinations_layout(named, plugins, query, expected, monkeypatch):
    from starlette.requests import Request

    from app.web.spa import REDIRECTS

    monkeypatch.setattr("app.instance_config.get_named_browse_destinations_enabled", lambda: named)
    monkeypatch.setattr("app.web.spa.get_plugins_destination_enabled", lambda: plugins)
    request = Request(
        {"type": "http", "method": "GET", "path": "/plugins", "query_string": query.encode(), "headers": []}
    )
    assert REDIRECTS["plugins_named"](request, None) == expected


@pytest.mark.parametrize(
    ("named", "plugins", "query", "expected"),
    [
        (True, False, "", None),
        (True, False, "tab=my", "/marketplace?stack=in_stack"),
        (True, False, "section=plugin&avail=Not+added", "/marketplace?view=plugins&avail=Not+added"),
        (False, True, "tab=my", "/plugins?avail=Added%2CAlways+on"),
        (False, False, "", "/library?scope=available"),
    ],
)
def test_marketplace_is_the_plugins_page_only_with_named_destinations(named, plugins, query, expected, monkeypatch):
    from starlette.requests import Request

    from app.web.spa import REDIRECTS

    monkeypatch.setattr("app.instance_config.get_named_browse_destinations_enabled", lambda: named)
    monkeypatch.setattr("app.web.spa.get_plugins_destination_enabled", lambda: plugins)
    request = Request(
        {"type": "http", "method": "GET", "path": "/marketplace", "query_string": query.encode(), "headers": []}
    )
    assert REDIRECTS["marketplace_named"](request, None) == expected


@pytest.mark.parametrize(
    ("query", "expected"),
    [("section=skill", "/plugins?view=skills"), ("view=apps", "/apps"), ("section=files", None)],
)
def test_old_library_links_open_plugins_when_it_is_on(query, expected, monkeypatch):
    from starlette.requests import Request

    from app.web.spa import REDIRECTS

    monkeypatch.setattr("app.instance_config.get_named_browse_destinations_enabled", lambda: False)
    monkeypatch.setattr("app.web.spa.get_plugins_destination_enabled", lambda: True)
    request = Request(
        {"type": "http", "method": "GET", "path": "/library", "query_string": query.encode(), "headers": []}
    )
    assert REDIRECTS["library_named"](request, None) == expected


@pytest.mark.parametrize(
    ("switch", "query", "expected"),
    [
        (True, "section=skill", "/marketplace?section=skill"),
        (True, "section=memory_domain", "/memory"),
        (True, "scope=available", "/marketplace"),
        (True, "section=files", None),
        (False, "section=skill", None),
    ],
)
def test_spa_request_redirect_reuses_the_named_destination_table(switch, query, expected, monkeypatch):
    from starlette.requests import Request

    from app.web.spa import REDIRECTS

    monkeypatch.setattr("app.instance_config.get_named_browse_destinations_enabled", lambda: switch)
    request = Request(
        {"type": "http", "method": "GET", "path": "/library", "query_string": query.encode(), "headers": []}
    )
    assert REDIRECTS["library_named"](request, None) == expected


def _agent(owner: str, name: str, scope: list[tuple[str, str]], **modes) -> str:
    from src.repositories import agents_repo

    agent_id = f"ag_{uuid.uuid4().hex[:8]}"
    selected = {f: "selected" for f in ("plugins_mode", "connections_mode", "tables_mode", "memory_mode")}
    agents_repo().create(
        id=agent_id, owner_user_id=owner, name=name, slug=agent_id, **{**selected, **modes}, status="ready"
    )
    agents_repo().set_scope(agent_id, scope)
    return agent_id


def _row(body: dict, row_id: str) -> dict:
    return next(r for r in _rows(body) if r["id"] == row_id)


def test_used_by_lists_only_the_callers_own_agents_that_attach_the_item(seeded, monkeypatch):
    monkeypatch.setattr("app.instance_config.get_agent_profiles_enabled", lambda: True)
    used = _collection(seeded, "Board pack", seeded["analyst_token"])
    unused = _collection(seeded, "Scratch notes", seeded["analyst_token"])
    _upload(seeded, used["id"], "a.md", seeded["analyst_token"])
    _upload(seeded, used["id"], "b.md", seeded["analyst_token"])
    _upload(seeded, unused["id"], "c.md", seeded["analyst_token"])
    _upload(seeded, unused["id"], "d.md", seeded["analyst_token"])
    finance = _agent("analyst1", "Finance helper", [("collection", used["id"])])
    _agent("analyst1", "Support triage", [("collection", "col_other")])
    _agent("admin1", "Someone else's agent", [("collection", used["id"])])

    body = _page(seeded)

    assert _row(body, used["id"])["used_by"] == [{"id": finance, "name": "Finance helper"}]
    assert _row(body, unused["id"])["used_by"] == []


def test_used_by_counts_an_agent_open_to_everything_in_that_area(seeded, monkeypatch):
    monkeypatch.setattr("app.instance_config.get_agent_profiles_enabled", lambda: True)
    col = _folder(seeded, "Everything folder", seeded["analyst_token"], 2)
    everything = _agent("analyst1", "Generalist", [], tables_mode="all")
    _agent("analyst1", "Skills only", [], plugins_mode="all")

    body = _page(seeded)

    assert _row(body, col["id"])["used_by"] == [{"id": everything, "name": "Generalist"}]


def test_used_by_matches_plugin_ids_in_either_spelling(seeded, monkeypatch):
    from app.library_page import agents_using

    a = _agent("analyst1", "Curated", [("plugin", "mkt/tool")])
    b = _agent("analyst1", "Store", [("plugin", "flea-abc123")])
    used_by = agents_using("analyst1", enabled=True)

    assert used_by({"type_key": "plugin", "id": "mkt/tool"}) == [{"id": a, "name": "Curated"}]
    assert used_by({"type_key": "skill", "id": "abc123"}) == [{"id": b, "name": "Store"}]
    assert used_by({"type_key": "data_app", "id": "app1"}) is None


def test_used_by_skips_the_default_agent_and_is_null_when_agents_are_off(seeded, monkeypatch):
    from app.library_page import agents_using
    from src.repositories import agents_repo

    default = agents_repo().get_or_create_default("analyst1")
    agents_repo().set_scope(default["id"], [("memory_domain", "md_x")])

    assert agents_using("analyst1", enabled=True)({"type_key": "memory_domain", "id": "md_x"}) == []
    assert agents_using("analyst1", enabled=False)({"type_key": "memory_domain", "id": "md_x"}) is None

    monkeypatch.setattr("app.instance_config.get_agent_profiles_enabled", lambda: False)
    assert all(r["used_by"] is None for r in _rows(_page(seeded)))

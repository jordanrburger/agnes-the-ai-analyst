from __future__ import annotations

import uuid

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from src.repositories import mcp_sources_repo, tool_registry_repo, user_group_members_repo, user_groups_repo
from src.repositories.tool_registry import PASSTHROUGH

SHARED = "src_lib_shared"
PERSONAL = "src_lib_personal"
HIDDEN = "src_lib_hidden"
WRITE_ONLY = "src_lib_writeonly"


def _seed(member_id: str = "analyst1") -> str:
    sources = mcp_sources_repo()
    tools = tool_registry_repo()
    group = user_groups_repo().create(name="lib-conn-grp", description=None)
    user_group_members_repo().add_member(member_id, group["id"], source="system_seed")

    sources.upsert(id=SHARED, name="Tracker", transport="http", url="https://tracker.example/mcp", scope="shared")
    tools.upsert(
        tool_id=f"{SHARED}.list_tasks",
        source_id=SHARED,
        original_name="list_tasks",
        exposed_name="tracker_list_tasks",
        mode=PASSTHROUGH,
        description="List the tasks in a project.",
        input_schema={"type": "object", "properties": {"project": {"type": "string"}}},
    )
    tools.upsert(
        tool_id=f"{SHARED}.create_task",
        source_id=SHARED,
        original_name="create_task",
        exposed_name="tracker_create_task",
        mode=PASSTHROUGH,
        description="Create a task.",
        mutating=True,
    )
    tools.add_grant(f"{SHARED}.list_tasks", group["id"])
    tools.add_grant(f"{SHARED}.create_task", group["id"])

    sources.upsert(id=PERSONAL, name="Mailbox", transport="http", url="https://mail.example/mcp", scope="per_user")
    tools.upsert(
        tool_id=f"{PERSONAL}.search",
        source_id=PERSONAL,
        original_name="search",
        exposed_name="mailbox_search",
        mode=PASSTHROUGH,
        description="Search your mail.",
    )
    tools.add_grant(f"{PERSONAL}.search", group["id"])

    sources.upsert(id=HIDDEN, name="Payroll", transport="http", url="https://pay.example/mcp", scope="shared")
    tools.upsert(
        tool_id=f"{HIDDEN}.salaries",
        source_id=HIDDEN,
        original_name="salaries",
        exposed_name="payroll_salaries",
        mode=PASSTHROUGH,
    )

    sources.upsert(id=WRITE_ONLY, name="Ledger", transport="http", url="https://ledger.example/mcp", scope="shared")
    tools.upsert(
        tool_id=f"{WRITE_ONLY}.post_entry",
        source_id=WRITE_ONLY,
        original_name="post_entry",
        exposed_name="ledger_post_entry",
        mode=PASSTHROUGH,
        description="Post a ledger entry.",
        mutating=True,
    )
    tools.add_grant(f"{WRITE_ONLY}.post_entry", group["id"])
    return group["id"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _listing(seeded_app, token_key: str = "analyst_token", **params) -> dict:
    r = seeded_app["client"].get("/api/library", params=params, headers=_auth(seeded_app[token_key]))
    assert r.status_code == 200, r.text
    return r.json()


def _connection_rows(listing: dict) -> dict[str, dict]:
    rows = {}
    for tab in listing["tabs"]:
        for section in tab["sections"]:
            for row in section["rows"]:
                if row["kind"] == "mcp_source":
                    rows[row["id"]] = row
    return rows


def _agent_session_token(owner_user_id: str, owner_email: str, connections: list[str]) -> str:
    from app.auth.access import mint_agent_session_jwt
    from app.chat.types import Surface
    from src.repositories import agents_repo, chat_session_repo

    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id,
        owner_user_id=owner_user_id,
        name="Scoped Connections Agent",
        slug=f"scoped-connections-{uuid.uuid4().hex[:8]}",
        plugins_mode="all",
        connections_mode="selected",
        tables_mode="all",
        memory_mode="all",
    )
    agents_repo().set_scope(agent_id, [("connection", source_id) for source_id in connections])
    session = chat_session_repo().create_session(user_email=owner_email, surface=Surface.WEB, agent_id=agent_id)
    return mint_agent_session_jwt(session.id)


def test_connections_section_sits_in_the_capabilities_tab(seeded_app):
    _seed()
    listing = _listing(seeded_app)
    capabilities = next(tab for tab in listing["tabs"] if tab["key"] == "capabilities")
    section = next(s for s in capabilities["sections"] if s["key"] == "mcp_source")
    assert section["label"] == "Connections"
    assert section["lede"] == "External systems your agents can use."
    assert {row["id"] for row in section["rows"]} == {SHARED, PERSONAL}
    other_tabs = [tab for tab in listing["tabs"] if tab["key"] != "capabilities"]
    assert all(s["key"] != "mcp_source" for tab in other_tabs for s in tab["sections"])


def test_a_reachable_shared_source_is_a_member_row_with_no_actions(seeded_app):
    _seed()
    row = _connection_rows(_listing(seeded_app))[SHARED]
    assert row["key"] == f"mcp_source:{SHARED}"
    assert row["name"] == "Tracker"
    assert row["description"] == "1 tool · Shared connection"
    assert row["backing"] == {"service": "mcp", "type": "mcp_source"}
    assert row["detail_path"] == f"/connections/{SHARED}"
    assert row["connection"] == {"scope": "shared", "state": None, "connect_path": None}
    access = row["access"]
    assert access["member"] is True
    assert access["requirement"] == "required"
    assert access["label"] == "Agents can use this"
    assert access["actions"]["add"] == {"available": False, "reason": "unsupported_kind", "label": None}
    assert access["actions"]["remove"] == {"available": False, "reason": "unsupported_kind", "label": None}


def test_a_source_with_no_granted_tool_is_not_listed(seeded_app):
    _seed()
    assert HIDDEN not in _connection_rows(_listing(seeded_app))


def test_a_personal_source_without_a_credential_asks_for_sign_in(seeded_app):
    _seed()
    row = _connection_rows(_listing(seeded_app))[PERSONAL]
    assert row["description"] == "1 tool · You sign in yourself"
    assert row["connection"] == {"scope": "per_user", "state": "sign_in_needed", "connect_path": "/me/connections"}


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ({"has_secret": True, "stored": True}, "connected"),
        ({"has_secret": False, "stored": True}, "expired"),
        ({"has_secret": False, "stored": False}, "sign_in_needed"),
    ],
)
def test_connection_state_follows_the_connections_page(monkeypatch, status, expected):
    from app.services import per_user_connections

    monkeypatch.setattr(
        per_user_connections,
        "connection_statuses",
        lambda user, is_admin=False: [{"id": PERSONAL, **status}],
    )
    assert per_user_connections.connection_state_by_source({"id": "analyst1"}) == {PERSONAL: expected}


def test_connection_state_is_unknown_for_a_restricted_principal():
    from app.services import per_user_connections

    assert per_user_connections.connection_state_by_source(object()) == {}


def test_connections_count_as_used_by_agents(seeded_app):
    before = _listing(seeded_app)["counts"]["in_stack"]
    _seed()
    listing = _listing(seeded_app, in_stack="true")
    assert set(_connection_rows(listing)) == {SHARED, PERSONAL}
    assert listing["counts"]["in_stack"] == before + 2


def test_query_finds_a_connection_by_name(seeded_app):
    _seed()
    rows = _connection_rows(_listing(seeded_app, query="tracker"))
    assert set(rows) == {SHARED}


def test_kind_filter_narrows_to_connections(seeded_app):
    _seed()
    listing = _listing(seeded_app, filter="kind=mcp_source")
    kinds = {row["kind"] for tab in listing["tabs"] for s in tab["sections"] for row in s["rows"]}
    assert kinds == {"mcp_source"}


def test_show_lists_the_tools_without_their_schemas(seeded_app):
    _seed()
    r = seeded_app["client"].get(f"/api/library/mcp_source/{SHARED}", headers=_auth(seeded_app["analyst_token"]))
    assert r.status_code == 200, r.text
    detail = r.json()["detail"]
    assert detail["id"] == SHARED
    assert detail["name"] == "Tracker"
    assert detail["scope"] == "shared"
    assert detail["state"] is None
    assert detail["tools"] == [
        {"name": "tracker_create_task", "description": "Create a task.", "mutating": True, "allowed": False},
        {
            "name": "tracker_list_tasks",
            "description": "List the tasks in a project.",
            "mutating": False,
            "allowed": True,
        },
    ]


def test_a_source_whose_only_tools_need_a_write_grant_is_listed_once_writes_are_allowed(seeded_app):
    group_id = _seed()
    headers = _auth(seeded_app["analyst_token"])
    assert WRITE_ONLY not in _connection_rows(_listing(seeded_app))
    hidden = seeded_app["client"].get(f"/api/library/mcp_source/{WRITE_ONLY}", headers=headers)
    assert hidden.status_code == 404

    tool_registry_repo().add_grant(f"{WRITE_ONLY}.post_entry", group_id, allow_mutating=True)

    row = _connection_rows(_listing(seeded_app))[WRITE_ONLY]
    assert row["description"] == "1 tool · Shared connection"
    shown = seeded_app["client"].get(f"/api/library/mcp_source/{WRITE_ONLY}", headers=headers)
    assert shown.json()["detail"]["tools"] == [
        {"name": "ledger_post_entry", "description": "Post a ledger entry.", "mutating": True, "allowed": True}
    ]


def test_an_admin_may_call_every_tool(seeded_app):
    _seed()
    rows = _connection_rows(_listing(seeded_app, token_key="admin_token"))
    assert {SHARED, PERSONAL, HIDDEN, WRITE_ONLY} <= set(rows)
    assert rows[SHARED]["description"] == "2 tools · Shared connection"
    shown = seeded_app["client"].get(f"/api/library/mcp_source/{SHARED}", headers=_auth(seeded_app["admin_token"]))
    assert all(tool["allowed"] for tool in shown.json()["detail"]["tools"])


def test_show_of_a_source_the_caller_cannot_reach_is_not_found(seeded_app):
    _seed()
    r = seeded_app["client"].get(f"/api/library/mcp_source/{HIDDEN}", headers=_auth(seeded_app["analyst_token"]))
    assert r.status_code == 404
    assert r.json()["detail"]["error"] == "not_found"


def test_membership_is_refused_as_an_unsupported_kind(seeded_app):
    _seed()
    r = seeded_app["client"].delete(
        f"/api/library/mcp_source/{SHARED}/membership", headers=_auth(seeded_app["analyst_token"])
    )
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["reason"] == "unsupported_kind"


def test_an_agent_session_sees_only_its_connection_scope(seeded_app):
    _seed()
    token = _agent_session_token("analyst1", "analyst@test.com", [SHARED])
    r = seeded_app["client"].get("/api/library", headers=_auth(token))
    assert r.status_code == 200, r.text
    rows = _connection_rows(r.json())
    assert set(rows) == {SHARED}
    assert rows[SHARED]["connection"]["state"] is None
    shown = seeded_app["client"].get(f"/api/library/mcp_source/{SHARED}", headers=_auth(token))
    assert shown.status_code == 200, shown.text
    assert [tool["name"] for tool in shown.json()["detail"]["tools"]] == ["tracker_create_task", "tracker_list_tasks"]
    out_of_scope = seeded_app["client"].get(f"/api/library/mcp_source/{PERSONAL}", headers=_auth(token))
    assert out_of_scope.status_code == 404


def test_a_failed_read_is_reported_and_the_rest_still_loads(seeded_app, monkeypatch):
    _seed()
    from app.api import mcp_passthrough

    def _boom(user):
        raise RuntimeError("registry unavailable")

    monkeypatch.setattr(mcp_passthrough, "visible_passthrough_sources", _boom)
    listing = _listing(seeded_app)
    assert {"section": "connections", "error": "could not be loaded"} in listing["load_errors"]
    assert _connection_rows(listing) == {}


def test_library_page_renders_the_connections_band(seeded_app):
    _seed()
    r = seeded_app["client"].get("/library", headers=_auth(seeded_app["analyst_token"]))
    assert r.status_code == 200
    body = r.text
    assert 'data-lib-sec="mcp_source"' in body
    assert ">Connections<" in body
    assert f'href="/connections/{SHARED}"' in body
    assert 'data-type="mcp_source"' in body
    assert "Sign in needed" in body
    assert "Payroll" not in body
    row_markup = body.split(f'data-href="/connections/{SHARED}"', 1)[1]
    search_text = row_markup.split('data-search="', 1)[1].split('"', 1)[0]
    assert "tracker_create_task" in search_text


def test_connection_page_lists_the_tools(seeded_app):
    _seed()
    r = seeded_app["client"].get(f"/_legacy/connections/{SHARED}", headers=_auth(seeded_app["analyst_token"]))
    assert r.status_code == 200, r.text
    body = r.text
    assert "Tracker" in body
    assert "tracker_create_task" in body
    assert "Create a task." in body
    assert "Writes not allowed" in body
    assert "Read-only" in body
    assert body.count("<div") == body.count("</div>")
    as_admin = seeded_app["client"].get(f"/_legacy/connections/{SHARED}", headers=_auth(seeded_app["admin_token"]))
    assert "Can change data" in as_admin.text
    assert "Writes not allowed" not in as_admin.text
    assert 'href="/library?section=mcp_source"' in body


def test_connection_page_links_to_sign_in_for_a_personal_source(seeded_app):
    _seed()
    r = seeded_app["client"].get(f"/_legacy/connections/{PERSONAL}", headers=_auth(seeded_app["analyst_token"]))
    assert r.status_code == 200, r.text
    assert "Sign in needed" in r.text
    assert 'href="/me/connections"' in r.text


def test_connection_page_is_not_found_for_an_unreachable_source(seeded_app):
    _seed()
    r = seeded_app["client"].get(f"/connections/{HIDDEN}", headers=_auth(seeded_app["analyst_token"]))
    assert r.status_code == 404


def test_the_canonical_path_serves_the_spa_shell_and_legacy_keeps_the_jinja_page(seeded_app):
    _seed()
    h = {**_auth(seeded_app["analyst_token"]), "Accept": "text/html"}
    spa = seeded_app["client"].get(f"/connections/{SHARED}", headers=h)
    legacy = seeded_app["client"].get(f"/_legacy/connections/{SHARED}", headers=h)
    assert spa.status_code == legacy.status_code == 200
    assert 'id="agnes-spa"' in spa.text and 'id="agnes-bootstrap"' in spa.text
    assert "tracker_create_task" not in spa.text
    assert "tracker_create_task" in legacy.text
    assert 'id="agnes-spa"' not in legacy.text


def test_the_spa_shell_is_not_found_for_an_unreachable_source(seeded_app):
    _seed()
    r = seeded_app["client"].get(
        f"/connections/{HIDDEN}", headers={**_auth(seeded_app["analyst_token"]), "Accept": "text/html"}
    )
    assert r.status_code == 404


def test_the_connection_glyph_is_the_same_drawing_in_both_sources():
    import re
    from pathlib import Path

    macro = Path("app/web/templates/macros/_catalog_card.html").read_text(encoding="utf-8")
    js = Path("app/web/static/js/kind_glyph.js").read_text(encoding="utf-8")
    branch = re.search(r"\{%- elif kind == 'connection' -%\}(.*?)\{%- (?:elif|else)", macro, re.DOTALL)
    entry = re.search(r"^  connection: '(<svg.*?</svg>)',$", js, re.MULTILINE)
    assert branch and entry
    assert re.search(r"<svg.*?</svg>", branch.group(1), re.DOTALL).group(0) == entry.group(1)


def test_named_destinations_put_connections_on_the_marketplace_verified_tab(seeded_app, monkeypatch):
    monkeypatch.setenv("AGNES_NAMED_BROWSE_DESTINATIONS", "1")
    _seed()
    client = seeded_app["client"]
    marketplace = client.get("/marketplace", headers=_auth(seeded_app["analyst_token"]))
    assert marketplace.status_code == 200, marketplace.text
    row = marketplace.text.split(f'data-href="/connections/{SHARED}"', 1)
    assert len(row) == 2
    assert 'data-tab="verified"' in row[1].split(">", 1)[0]
    library = client.get("/library", headers=_auth(seeded_app["analyst_token"]))
    assert f'data-href="/connections/{SHARED}"' not in library.text
    detail = client.get(f"/_legacy/connections/{SHARED}", headers=_auth(seeded_app["analyst_token"]))
    assert 'href="/marketplace"' in detail.text

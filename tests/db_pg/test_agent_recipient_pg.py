"""Recipient side of agent sharing on both app-state backends.

Covers the three read/notify pieces a person who was GIVEN an agent sees:
``card.ownership`` (who built it, which of their groups reach it),
``GET /api/v1/agents/{id}/reach`` (what it can reach, never naming what the
caller cannot see) and the ``agent_shared_with_you`` notification fan-out.
"""

from __future__ import annotations

import json

import pytest

from tests.db_pg.test_agent_share_approval_pg import _auth, _duckdb_client, _pg_client

BACKENDS = ["pg", "duckdb"]


def _client(backend, tmp_path, monkeypatch, pg_engine):
    return (_pg_client if backend == "pg" else _duckdb_client)(tmp_path, monkeypatch, pg_engine)


def _world():
    """Dana owns agents; Tomas is in Sales Ops and Finance; Olga in neither."""
    from app.auth.jwt import create_access_token
    from src.repositories import user_group_members_repo as members
    from src.repositories import user_groups_repo as groups
    from src.repositories import users_repo

    u = users_repo()
    for uid, name in (("dana", "Dana Novak"), ("tomas", "Tomas"), ("olga", "Olga"), ("sam", "Sam")):
        u.create(id=uid, email=f"{uid}@test.com", name=name)
    sales = groups().create(name="Sales Ops", created_by="admin1")
    fin = groups().create(name="Finance", created_by="admin1")
    for uid, gid in (("dana", sales["id"]), ("tomas", sales["id"]), ("tomas", fin["id"]), ("sam", sales["id"])):
        members().add_member(uid, gid, source="admin", added_by="admin1")
    from src.grant_scopes import carrier_group_id
    from src.repositories import use_pg

    if not use_pg():
        for uid in ("dana", "tomas", "olga", "sam"):
            members().add_member(uid, carrier_group_id(), source="system_seed")
    tok = {uid: create_access_token(uid, f"{uid}@test.com") for uid in ("dana", "tomas", "olga", "sam")}
    return {"sales": sales["id"], "fin": fin["id"], "tok": tok}


def _agent(agent_id="ag1", owner="dana", name="Pipeline digest", **kw):
    from src.repositories import agents_repo

    defaults = dict(
        tables_mode="selected", plugins_mode="selected", connections_mode="selected", memory_mode="selected"
    )
    defaults.update(kw)
    return agents_repo().create(id=agent_id, owner_user_id=owner, name=name, slug=agent_id, status="ready", **defaults)


def _grant(group_id, agent_id="ag1", **kw):
    from src.repositories import resource_grants_repo

    kw.setdefault("assigned_by", "admin1")
    return resource_grants_repo().ensure_grant(group_id, "agent", agent_id, **kw)


def _grant_everyone(agent_id="ag1"):
    from src.grant_scopes import EVERYONE, carrier_group_id

    return _grant(carrier_group_id(), agent_id, scope=EVERYONE)


@pytest.mark.parametrize("backend", BACKENDS)
def test_shared_card_names_the_owner_and_the_groups_it_came_through(tmp_path, monkeypatch, pg_engine, backend):
    client, _ = _client(backend, tmp_path, monkeypatch, pg_engine)
    w = _world()
    _agent("one")
    _agent("two", name="Two groups")
    _agent("evr", name="For everyone")
    _agent("both", name="Group and everyone")
    _grant(w["sales"], "one")
    _grant(w["fin"], "two")
    _grant(w["sales"], "two")
    _grant_everyone("evr")
    _grant(w["fin"], "both")
    _grant_everyone("both")
    _agent("mine", owner="tomas", name="Tomas own")

    rows = {r["id"]: r for r in client.get("/api/v1/agents", headers=_auth(w["tok"]["tomas"])).json()["data"]}
    assert rows["one"]["card"]["ownership"] == {
        "kind": "shared",
        "owner_name": "Dana Novak",
        "owner_active": True,
        "via_groups": [{"id": w["sales"], "name": "Sales Ops", "added_by": "Admin"}],
        "via_everyone": False,
        "via_everyone_added_by": None,
    }
    assert [g["name"] for g in rows["two"]["card"]["ownership"]["via_groups"]] == ["Finance", "Sales Ops"]
    assert rows["evr"]["card"]["ownership"]["via_groups"] == []
    assert rows["evr"]["card"]["ownership"]["via_everyone"] is True
    assert rows["both"]["card"]["ownership"]["via_everyone"] is True
    assert [g["name"] for g in rows["both"]["card"]["ownership"]["via_groups"]] == ["Finance"]
    assert rows["mine"]["card"]["ownership"] == {"kind": "mine", "owner_name": None}

    one = client.get("/api/v1/agents/one", headers=_auth(w["tok"]["tomas"])).json()
    assert one["card"]["ownership"] == rows["one"]["card"]["ownership"]


@pytest.mark.parametrize("backend", BACKENDS)
def test_deactivated_owner_reads_as_inactive_without_changing_access(tmp_path, monkeypatch, pg_engine, backend):
    from src.repositories import users_repo

    client, _ = _client(backend, tmp_path, monkeypatch, pg_engine)
    w = _world()
    _agent("ag1")
    _grant(w["sales"])
    users_repo().update("dana", active=False)

    got = client.get("/api/v1/agents/ag1", headers=_auth(w["tok"]["tomas"]))
    assert got.status_code == 200
    assert got.json()["card"]["ownership"]["owner_active"] is False


@pytest.mark.parametrize("backend", BACKENDS)
def test_a_group_an_admin_added_is_credited_to_the_admin_not_the_owner(tmp_path, monkeypatch, pg_engine, backend):
    from src.repositories import users_repo

    client, _ = _client(backend, tmp_path, monkeypatch, pg_engine)
    w = _world()
    users_repo().create(id="kris", email="kris@test.com", name="Kristina")
    _agent("own")
    _agent("adm", name="Added by an admin")
    _agent("req", name="Approved request")
    _grant(w["sales"], "own", assigned_by="dana")
    _grant(w["sales"], "adm", assigned_by="kris")
    _grant(w["sales"], "req", assigned_by="kris", **({"source": "share_request"} if backend == "pg" else {}))
    _agent("eml", name="Added on Access")
    _agent("oem", name="Owner by email")
    _grant(w["sales"], "eml", assigned_by="kris@test.com")
    _grant(w["sales"], "oem", assigned_by="dana@test.com")

    rows = {r["id"]: r for r in client.get("/api/v1/agents", headers=_auth(w["tok"]["tomas"])).json()["data"]}
    assert rows["own"]["card"]["ownership"]["via_groups"][0]["added_by"] is None
    assert rows["adm"]["card"]["ownership"]["via_groups"][0]["added_by"] == "Kristina"
    assert rows["eml"]["card"]["ownership"]["via_groups"][0]["added_by"] == "Kristina"
    assert rows["oem"]["card"]["ownership"]["via_groups"][0]["added_by"] is None
    if backend == "pg":
        assert rows["req"]["card"]["ownership"]["via_groups"][0]["added_by"] is None


@pytest.mark.parametrize("backend", BACKENDS)
def test_a_deactivated_owners_agent_is_paused_for_new_runs(tmp_path, monkeypatch, pg_engine, backend):
    from src.repositories import resource_grants_repo, users_repo

    client, _ = _client(backend, tmp_path, monkeypatch, pg_engine)
    w = _world()
    _agent("ag1")
    _grant(w["sales"])
    resource_grants_repo().create(w["sales"], "chat", "chat", assigned_by="test")
    tomas = _auth(w["tok"]["tomas"])

    live = client.post("/api/v1/agents/ag1/sessions", json={}, headers=tomas)
    assert live.json().get("detail", {}).get("code") != "agent_owner_deactivated"

    users_repo().update("dana", active=False)
    for path, body in (("/api/v1/agents/ag1/sessions", {}), ("/api/v1/agents/ag1/responses", {"input": "hi"})):
        got = client.post(path, json=body, headers=tomas)
        assert got.status_code == 403, (path, got.text)
        assert got.json()["detail"]["code"] == "agent_owner_deactivated"
    assert client.get("/api/v1/agents/ag1", headers=tomas).status_code == 200
    runs = client.get("/api/v1/agents/ag1/runs", headers=tomas)
    assert "agent_owner_deactivated" not in runs.text, runs.text

    _agent("orphan", owner="ghost", name="Owner deleted")
    _grant(w["sales"], "orphan")
    gone = client.post("/api/v1/agents/orphan/sessions", json={}, headers=tomas)
    assert gone.status_code == 403, gone.text
    assert gone.json()["detail"]["code"] == "agent_owner_deactivated"


def _reach_world(w):
    from src.repositories import agents_repo, data_packages_repo, resource_grants_repo, table_registry_repo

    table_registry_repo().register(id="t_a", name="alpha")
    pipeline = data_packages_repo().create(
        name="Sales pipeline", slug="pipeline", description=None, icon=None, color=None, created_by="dana"
    )
    payroll = data_packages_repo().create(
        name="Payroll secrets", slug="payroll", description=None, icon=None, color=None, created_by="dana"
    )
    for pkg in (pipeline, payroll):
        data_packages_repo().add_table(pkg, "t_a", added_by="dana")
    resource_grants_repo().create(w["sales"], "data_package", pipeline, assigned_by="admin1")
    from src.repositories import user_group_members_repo, user_groups_repo

    execs = user_groups_repo().create(name="Execs", created_by="admin1")
    user_group_members_repo().add_member("dana", execs["id"], source="admin", added_by="admin1")
    resource_grants_repo().create(execs["id"], "data_package", payroll, assigned_by="admin1")
    _agent("ag1")
    _grant(w["sales"])
    agents_repo().set_scope("ag1", [("data_package", pipeline), ("data_package", payroll)])
    return pipeline, payroll


@pytest.mark.parametrize("backend", BACKENDS)
def test_reach_names_only_what_the_caller_can_see(tmp_path, monkeypatch, pg_engine, backend):
    client, admin_token = _client(backend, tmp_path, monkeypatch, pg_engine)
    w = _world()
    pipeline, _ = _reach_world(w)

    r = client.get("/api/v1/agents/ag1/reach", headers=_auth(w["tok"]["tomas"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body == {
        "agent_id": "ag1",
        "owner_name": "Dana Novak",
        "areas": [
            {
                "area": "data",
                "open_ended": False,
                "access": "owner",
                "heading": "your access, within what Dana attached",
                "items": [
                    {"type": "data_package", "id": pipeline, "name": "Sales pipeline", "href": "/catalog/p/pipeline"}
                ],
                "hidden_count": 1,
                "hidden_label": "1 data package you can’t see",
                "hidden": [{"type": "data_package", "count": 1, "label": "1 data package you can’t see"}],
            }
        ],
        "acts_as_owner": [],
        "acts_as_owner_hidden": 0,
    }
    assert "Payroll" not in json.dumps(body)

    for token in (w["tok"]["dana"], admin_token):
        full = client.get("/api/v1/agents/ag1/reach", headers=_auth(token)).json()
        names = sorted(i["name"] for i in full["areas"][0]["items"])
        assert names == ["Payroll secrets", "Sales pipeline"]
        assert full["areas"][0]["hidden_count"] == 0


@pytest.mark.parametrize("backend", BACKENDS)
def test_reach_is_a_404_for_people_who_cannot_see_the_agent(tmp_path, monkeypatch, pg_engine, backend):
    client, _ = _client(backend, tmp_path, monkeypatch, pg_engine)
    w = _world()
    _reach_world(w)
    assert client.get("/api/v1/agents/ag1/reach", headers=_auth(w["tok"]["olga"])).status_code == 404
    assert client.get("/api/v1/agents/missing/reach", headers=_auth(w["tok"]["tomas"])).status_code == 404


@pytest.mark.parametrize("backend", BACKENDS)
def test_reach_open_ended_area_lists_visible_items_and_counts_the_rest(tmp_path, monkeypatch, pg_engine, backend):
    from src.repositories import agents_repo

    client, _ = _client(backend, tmp_path, monkeypatch, pg_engine)
    w = _world()
    _reach_world(w)
    agents_repo().update("ag1", tables_mode="all")
    body = client.get("/api/v1/agents/ag1/reach", headers=_auth(w["tok"]["tomas"])).json()
    data = body["areas"][0]
    assert data["open_ended"] is True
    assert [i["name"] for i in data["items"]] == ["Sales pipeline"]
    assert data["hidden_count"] == 0 or data["hidden_label"].endswith("you can’t see")
    assert "Payroll" not in json.dumps(body)


@pytest.mark.parametrize("backend", BACKENDS)
def test_reach_flags_connections_that_run_as_the_owner(tmp_path, monkeypatch, pg_engine, backend):
    import app.services.agent_recipient_reach as svc

    client, _ = _client(backend, tmp_path, monkeypatch, pg_engine)
    w = _world()
    _agent("ag1")
    _grant(w["sales"])
    fake = {
        "items": [
            {"type": "connection", "area": "connections", "id": "s1", "name": "Keboola", "acts_as_owner": True},
            {"type": "connection", "area": "connections", "id": "s2", "name": "Hidden CRM", "acts_as_owner": True},
        ],
        "everything_areas": [],
        "unresolved_areas": [],
    }
    monkeypatch.setattr(svc.preview_svc, "build_share_preview", lambda *a, **k: fake)
    monkeypatch.setattr("app.api.mcp_policy.visible_mcp_source_ids", lambda uid, ids: frozenset({"s1"}))

    body = client.get("/api/v1/agents/ag1/reach", headers=_auth(w["tok"]["tomas"])).json()
    assert body["acts_as_owner"] == [{"name": "Keboola"}]
    conn = body["areas"][0]
    assert conn["items"] == [
        {
            "type": "connection",
            "id": "s1",
            "name": "Keboola",
            "acts_as_owner": True,
            "owner_state": "not_connected",
            "acts_as_sentence": "Keboola isn’t connected on Dana’s side, so runs that need it fail.",
        }
    ]
    assert conn["hidden_count"] == 1 and "Hidden CRM" not in json.dumps(body)
    assert body["acts_as_owner_hidden"] == 1
    owner_view = client.get("/api/v1/agents/ag1/reach", headers=_auth(w["tok"]["dana"])).json()
    assert owner_view["acts_as_owner"] == []
    assert owner_view["acts_as_owner_hidden"] == 0


@pytest.mark.parametrize("backend", BACKENDS)
def test_reach_links_only_what_the_caller_can_open_and_flags_their_own_sign_in(
    tmp_path, monkeypatch, pg_engine, backend
):
    import app.services.agent_recipient_reach as svc
    from src.repositories import data_packages_repo, resource_grants_repo

    client, _ = _client(backend, tmp_path, monkeypatch, pg_engine)
    w = _world()
    _agent("ag1")
    _grant(w["sales"])
    p_open = data_packages_repo().create(
        name="Pipeline", slug="open", description=None, icon=None, color=None, created_by="dana"
    )
    resource_grants_repo().create(w["sales"], "data_package", p_open, assigned_by="admin1")
    fake = {
        "items": [
            {"type": "data_package", "area": "data", "id": p_open, "name": "Pipeline", "href": "/catalog/p/open"},
            {"type": "data_package", "area": "data", "id": "p_closed", "name": "Payroll", "href": "/catalog/p/closed"},
            {
                "type": "connection",
                "area": "connections",
                "id": "s1",
                "name": "Linear",
                "href": "/connections/s1",
                "acts_as_owner": False,
            },
            {
                "type": "connection",
                "area": "connections",
                "id": "s2",
                "name": "CRM",
                "href": "/connections/s2",
                "acts_as_owner": True,
            },
        ],
        "everything_areas": [],
        "unresolved_areas": [],
    }
    monkeypatch.setattr(svc.preview_svc, "build_share_preview", lambda *a, **k: fake)
    monkeypatch.setattr("app.api.mcp_policy.visible_mcp_source_ids", lambda uid, ids: frozenset({"s1", "s2"}))
    monkeypatch.setattr("app.api.mcp_passthrough.visible_passthrough_sources", lambda user: [{"id": "s1"}])
    monkeypatch.setattr(
        "app.services.per_user_connections.connection_state_by_source",
        lambda user: {"s1": "sign_in_needed", "s2": "sign_in_needed"} if user["id"] == "tomas" else {},
    )

    tomas = client.get("/api/v1/agents/ag1/reach", headers=_auth(w["tok"]["tomas"])).json()
    data, conns = tomas["areas"]
    assert data["items"] == [{"type": "data_package", "id": p_open, "name": "Pipeline", "href": "/catalog/p/open"}]
    assert data["hidden"] == [{"type": "data_package", "count": 1, "label": "1 data package you can’t see"}]
    assert conns["items"] == [
        {
            "type": "connection",
            "id": "s1",
            "name": "Linear",
            "href": "/connections/s1",
            "state": "not_connected",
            "fix_href": "/library?view=connections&sel=mcp_source%3As1",
        },
        {
            "type": "connection",
            "id": "s2",
            "name": "CRM",
            "acts_as_owner": True,
            "owner_state": "not_connected",
            "acts_as_sentence": "CRM isn’t connected on Dana’s side, so runs that need it fail.",
        },
    ]

    dana = client.get("/api/v1/agents/ag1/reach", headers=_auth(w["tok"]["dana"])).json()
    owner_data, owner_conns = dana["areas"]
    assert owner_data["items"] == [
        {"type": "data_package", "id": p_open, "name": "Pipeline", "href": "/catalog/p/open"},
        {"type": "data_package", "id": "p_closed", "name": "Payroll"},
    ]
    assert owner_conns["items"] == [
        {"type": "connection", "id": "s1", "name": "Linear", "href": "/connections/s1"},
        {"type": "connection", "id": "s2", "name": "CRM"},
    ]


@pytest.mark.parametrize("backend", BACKENDS)
def test_reach_degrades_instead_of_failing(tmp_path, monkeypatch, pg_engine, backend):
    import app.services.agent_recipient_reach as svc

    client, _ = _client(backend, tmp_path, monkeypatch, pg_engine)
    w = _world()
    _agent("ag1")
    _grant(w["sales"])

    def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(svc.preview_svc, "build_share_preview", boom)
    r = client.get("/api/v1/agents/ag1/reach", headers=_auth(w["tok"]["tomas"]))
    assert r.status_code == 200
    assert r.json()["areas"] == []


@pytest.fixture
def sent(monkeypatch):
    calls: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        "app.notifications.publish_notification", lambda user, payload, **kw: calls.append((user, payload))
    )
    return calls


@pytest.mark.parametrize("backend", BACKENDS)
def test_instant_share_notifies_group_members_but_not_owner_or_actor(tmp_path, monkeypatch, pg_engine, backend, sent):
    from app.services.library_sharing import record_agent_share_added

    _client(backend, tmp_path, monkeypatch, pg_engine)
    w = _world()
    _agent("ag1")
    _grant(w["sales"])
    record_agent_share_added("ag1", w["sales"], actor_id="sam", via="admin")

    recipients = sorted(u for u, p in sent if p["kind"] == "agent_shared_with_you")
    assert recipients == ["tomas"]
    payload = next(p for u, p in sent if p["kind"] == "agent_shared_with_you")
    assert payload == {
        "kind": "agent_shared_with_you",
        "title": "Pipeline digest",
        "body": "Shared with you via Sales Ops · added by Sam",
        "url": "/agents?open=ag1",
        "event_key": f"agent_shared_with_you:ag1:{w['sales']}:tomas",
        "target_type": "agent",
        "target_id": "ag1",
    }


@pytest.mark.parametrize("backend", BACKENDS)
def test_inbox_body_never_shows_an_email_address(tmp_path, monkeypatch, pg_engine, backend, sent):
    from app.services.agent_share_notify import notify_agent_shared_with_you
    from src.repositories import users_repo

    _client(backend, tmp_path, monkeypatch, pg_engine)
    w = _world()
    users_repo().create(id="nameless", email="nameless@test.com", name="")
    _agent("ag1")
    _grant(w["sales"])
    notify_agent_shared_with_you("ag1", w["sales"], actor_id="nameless")
    bodies = [p["body"] for _, p in sent]
    assert bodies and all("@" not in b for b in bodies)
    assert bodies[0] == "Shared with you via Sales Ops · added by an admin"


@pytest.mark.parametrize("backend", BACKENDS)
def test_people_who_already_had_access_or_everyone_grants_are_not_notified(
    tmp_path, monkeypatch, pg_engine, backend, sent
):
    from app.services.agent_share_notify import notify_agent_shared_with_you

    _client(backend, tmp_path, monkeypatch, pg_engine)
    w = _world()
    _agent("ag1")
    _grant(w["fin"])
    _grant(w["sales"])
    notify_agent_shared_with_you("ag1", w["sales"], actor_id="admin1")
    assert sorted(u for u, _ in sent) == ["sam"]

    sent.clear()
    _grant_everyone("ag1")
    notify_agent_shared_with_you("ag1", w["sales"], actor_id="admin1")
    assert sent == []

    from src.grant_scopes import carrier_group_id

    notify_agent_shared_with_you("ag1", carrier_group_id(), actor_id="admin1")
    assert sent == []


@pytest.mark.parametrize("backend", BACKENDS)
def test_no_notice_for_a_deleted_agent_or_deactivated_owner(tmp_path, monkeypatch, pg_engine, backend, sent):
    from app.services.agent_share_notify import notify_agent_shared_with_you
    from src.repositories import users_repo

    _client(backend, tmp_path, monkeypatch, pg_engine)
    w = _world()
    _agent("ag1")
    _grant(w["sales"])
    users_repo().update("dana", active=False)
    notify_agent_shared_with_you("ag1", w["sales"], actor_id="admin1", from_request=True)
    assert sent == []
    notify_agent_shared_with_you("nope", w["sales"], actor_id="admin1")
    assert sent == []


@pytest.mark.parametrize("backend", BACKENDS)
def test_an_approved_request_names_the_owner_and_an_admin_add_names_the_admin(
    tmp_path, monkeypatch, pg_engine, backend, sent
):
    from app.services.agent_share_notify import notify_agent_shared_with_you

    _client(backend, tmp_path, monkeypatch, pg_engine)
    w = _world()
    _agent("ag1")
    _grant(w["sales"])
    notify_agent_shared_with_you("ag1", w["sales"], actor_id="admin1", from_request=True)
    assert {p["title"] for _, p in sent} == {"Pipeline digest"}
    assert {p["body"] for _, p in sent} == {"Shared with you via Sales Ops · Dana Novak"}


@pytest.mark.parametrize("backend", BACKENDS)
def test_a_failing_publish_never_raises_into_the_caller(tmp_path, monkeypatch, pg_engine, backend):
    from app.services.agent_share_notify import notify_agent_shared_with_you

    _client(backend, tmp_path, monkeypatch, pg_engine)
    w = _world()
    _agent("ag1")
    _grant(w["sales"])

    def boom(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr("app.notifications.publish_notification", boom)
    notify_agent_shared_with_you("ag1", w["sales"], actor_id="admin1")


@pytest.mark.parametrize("backend", BACKENDS)
def test_admin_grant_on_the_access_page_notifies_the_group(tmp_path, monkeypatch, pg_engine, backend, sent):
    client, admin_token = _client(backend, tmp_path, monkeypatch, pg_engine)
    w = _world()
    _agent("ag1")
    r = client.post(
        "/api/admin/grants",
        json={"group_id": w["sales"], "resource_type": "agent", "resource_id": "ag1"},
        headers=_auth(admin_token),
    )
    assert r.status_code in (200, 201), r.text
    assert sorted(u for u, p in sent if p["kind"] == "agent_shared_with_you") == ["sam", "tomas"]


def test_approving_a_share_request_notifies_once(tmp_path, monkeypatch, pg_engine, sent):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    w = _world()
    _agent("ag1")
    r = client.put("/api/sharing/agent/ag1", json={"group_ids": [w["sales"]]}, headers=_auth(w["tok"]["dana"]))
    assert r.status_code == 202, r.text
    assert [p for _, p in sent if p["kind"] == "agent_shared_with_you"] == []
    request_id = client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token)).json()["data"][0][
        "id"
    ]
    ok = client.patch(
        f"/api/admin/share-requests/{request_id}", json={"decision": "approve"}, headers=_auth(admin_token)
    )
    assert ok.status_code == 200, ok.text
    shared = [(u, p) for u, p in sent if p["kind"] == "agent_shared_with_you"]
    assert sorted(u for u, _ in shared) == ["sam", "tomas"]
    assert all(u != "dana" for u, _ in shared)
    assert {p["body"] for _, p in shared} == {"Shared with you via Sales Ops · Dana Novak"}


def test_removal_and_late_joiners_do_not_notify(tmp_path, monkeypatch, pg_engine, sent):
    from src.repositories import user_group_members_repo

    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    w = _world()
    _agent("ag1")
    _grant(w["sales"])
    user_group_members_repo().add_member("olga", w["sales"], source="admin", added_by="admin1")
    client.put("/api/sharing/agent/ag1", json={"group_ids": []}, headers=_auth(admin_token))
    assert [p for _, p in sent if p["kind"] == "agent_shared_with_you"] == []


@pytest.mark.parametrize("backend", BACKENDS)
def test_one_put_sharing_with_two_groups_notifies_a_member_of_both_once(
    tmp_path, monkeypatch, pg_engine, backend, sent
):
    client, admin_token = _client(backend, tmp_path, monkeypatch, pg_engine)
    w = _world()
    _agent("ag1")
    r = client.put("/api/sharing/agent/ag1", json={"group_ids": [w["sales"], w["fin"]]}, headers=_auth(admin_token))
    assert r.status_code == 200, r.text
    shared = [(u, p) for u, p in sent if p["kind"] == "agent_shared_with_you"]
    by_user: dict[str, int] = {}
    for u, _ in shared:
        by_user[u] = by_user.get(u, 0) + 1
    assert by_user == {"tomas": 1, "sam": 1}


@pytest.mark.parametrize("backend", BACKENDS)
def test_reach_names_a_table_through_a_package_but_not_on_a_stale_raw_grant(tmp_path, monkeypatch, pg_engine, backend):
    from src.repositories import agents_repo, data_packages_repo, resource_grants_repo, table_registry_repo

    client, _ = _client(backend, tmp_path, monkeypatch, pg_engine)
    w = _world()
    table_registry_repo().register(id="t_pkg", name="via_package")
    table_registry_repo().register(id="t_stale", name="stale_grant")
    pkg = data_packages_repo().create(
        name="Pipeline", slug="pipeline", description=None, icon=None, color=None, created_by="dana"
    )
    data_packages_repo().add_table(pkg, "t_pkg", added_by="dana")
    resource_grants_repo().create(w["sales"], "data_package", pkg, assigned_by="admin1")
    resource_grants_repo().create(w["sales"], "table", "t_stale", assigned_by="admin1")
    _agent("ag1")
    _grant(w["sales"])
    agents_repo().set_scope("ag1", [("table", "t_pkg"), ("table", "t_stale")])

    body = client.get("/api/v1/agents/ag1/reach", headers=_auth(w["tok"]["tomas"])).json()
    data = body["areas"][0]
    assert [i["name"] for i in data["items"]] == ["via_package"]
    assert data["hidden_count"] == 1
    assert "stale_grant" not in json.dumps(body)


@pytest.mark.parametrize("backend", BACKENDS)
def test_reach_counts_hidden_connections_that_act_as_the_owner(tmp_path, monkeypatch, pg_engine, backend):
    import app.services.agent_recipient_reach as svc

    client, admin_token = _client(backend, tmp_path, monkeypatch, pg_engine)
    w = _world()
    _agent("ag1")
    _grant(w["sales"])
    fake = {
        "items": [
            {"type": "connection", "area": "connections", "id": "s2", "name": "Hidden CRM", "acts_as_owner": True},
            {"type": "connection", "area": "connections", "id": "s3", "name": "Hidden ERP", "acts_as_owner": True},
        ],
        "everything_areas": [],
        "unresolved_areas": [],
    }
    monkeypatch.setattr(svc.preview_svc, "build_share_preview", lambda *a, **k: fake)
    monkeypatch.setattr("app.api.mcp_policy.visible_mcp_source_ids", lambda uid, ids: frozenset())
    body = client.get("/api/v1/agents/ag1/reach", headers=_auth(w["tok"]["tomas"])).json()
    assert body["acts_as_owner"] == [] and body["acts_as_owner_hidden"] == 2
    assert "Hidden" not in json.dumps(body)
    admin = client.get("/api/v1/agents/ag1/reach", headers=_auth(admin_token)).json()
    assert admin["acts_as_owner_hidden"] == 0


@pytest.mark.parametrize("backend", BACKENDS)
def test_recipients_do_not_receive_attachment_ids_but_owner_and_admin_do(tmp_path, monkeypatch, pg_engine, backend):
    client, admin_token = _client(backend, tmp_path, monkeypatch, pg_engine)
    w = _world()
    pipeline, _payroll = _reach_world(w)

    def rows(token):
        got = client.get("/api/v1/agents", headers=_auth(token)).json()["data"]
        return next(r for r in got if r["id"] == "ag1")

    for token in (w["tok"]["dana"], admin_token):
        assert pipeline in json.dumps(client.get("/api/v1/agents/ag1", headers=_auth(token)).json()["scope"])
    detail = client.get("/api/v1/agents/ag1", headers=_auth(w["tok"]["tomas"])).json()
    assert "scope" not in detail
    for body in (detail, rows(w["tok"]["tomas"])):
        assert body["knowledge"] == [] and body["plugins"] == [] and body["connections"] == []
        assert body["sign_in_modes"] == {}
        assert body["attachments_withheld"] is True
        assert pipeline not in json.dumps(body)
    assert pipeline in json.dumps(client.get("/api/v1/agents/ag1", headers=_auth(w["tok"]["dana"])).json())


@pytest.mark.parametrize("backend", BACKENDS)
def test_recipients_keep_the_sign_in_modes_of_connections_they_can_see(tmp_path, monkeypatch, pg_engine, backend):
    """Whose login a connection uses must never read as "each person" to a
    recipient when the owner lends theirs — but a hidden connection's id
    still isn't sent."""
    client, admin_token = _client(backend, tmp_path, monkeypatch, pg_engine)
    w = _world()
    _agent("ag1")
    _grant(w["sales"])
    monkeypatch.setattr(
        "app.api.agents_admin._sign_in_modes_by_agent",
        lambda ids: {i: {"src_visible": "owner", "src_hidden": "owner"} for i in ids},
    )
    monkeypatch.setattr(
        "app.api.mcp_policy.visible_mcp_source_ids",
        lambda uid, ids: frozenset(i for i in ids if i == "src_visible"),
    )
    detail = client.get("/api/v1/agents/ag1", headers=_auth(w["tok"]["tomas"])).json()
    listed = next(
        r for r in client.get("/api/v1/agents", headers=_auth(w["tok"]["tomas"])).json()["data"] if r["id"] == "ag1"
    )
    for body in (detail, listed):
        assert body["sign_in_modes"] == {"src_visible": "owner"}
        assert "src_hidden" not in json.dumps(body)
    owner = client.get("/api/v1/agents/ag1", headers=_auth(w["tok"]["dana"])).json()
    assert owner["sign_in_modes"] == {"src_visible": "owner", "src_hidden": "owner"}
    assert "attachments_withheld" not in owner


@pytest.mark.parametrize("backend", BACKENDS)
def test_my_effective_access_names_what_the_caller_can_see(tmp_path, monkeypatch, pg_engine, backend):
    client, _ = _client(backend, tmp_path, monkeypatch, pg_engine)
    w = _world()
    _agent("ag1")
    _grant(w["sales"])
    _agent("ag2", name="Secret agent")
    got = client.get("/api/me/effective-access", headers=_auth(w["tok"]["tomas"])).json()
    agents = [i for i in got["items"] if i["resource_type"] == "agent"]
    assert [(i["resource_id"], i["name"], i["unresolved"]) for i in agents] == [("ag1", "Pipeline digest", False)]
    assert "Secret agent" not in json.dumps(got)


@pytest.mark.parametrize("backend", BACKENDS)
def test_reach_names_a_memory_domain_only_when_the_caller_is_granted_it(tmp_path, monkeypatch, pg_engine, backend):
    from src.repositories import (
        agents_repo,
        memory_domains_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
    )

    client, _ = _client(backend, tmp_path, monkeypatch, pg_engine)
    w = _world()
    domains = memory_domains_repo()

    def domain(slug, name):
        return domains.create(name=name, slug=slug, description=None, icon=None, color=None, created_by="dana")

    open_d, closed_d, granted_d = (
        domain("open", "Open notes"),
        domain("closed", "Board notes"),
        domain("grant", "Granted"),
    )
    resource_grants_repo().create(w["sales"], "memory_domain", granted_d, assigned_by="admin1")
    execs = user_groups_repo().create(name="Execs", created_by="admin1")
    user_group_members_repo().add_member("dana", execs["id"], source="admin", added_by="admin1")
    for d in (open_d, closed_d):
        resource_grants_repo().create(execs["id"], "memory_domain", d, assigned_by="admin1")
    _agent("ag1")
    _grant(w["sales"])
    agents_repo().set_scope(
        "ag1", [("memory_domain", open_d), ("memory_domain", closed_d), ("memory_domain", granted_d)]
    )

    body = client.get("/api/v1/agents/ag1/reach", headers=_auth(w["tok"]["tomas"])).json()
    area = next(a for a in body["areas"] if a["area"] == "memory")
    assert [i["name"] for i in area["items"]] == ["Granted"]
    assert area["hidden_count"] == 2
    assert "Board notes" not in json.dumps(body)
    assert "Open notes" not in json.dumps(body)

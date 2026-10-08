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
        # DuckDB has no scope column: an Everyone grant reaches the carrier group's members.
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

    return resource_grants_repo().ensure_grant(group_id, "agent", agent_id, assigned_by="admin1", **kw)


def _grant_everyone(agent_id="ag1"):
    from src.grant_scopes import EVERYONE, carrier_group_id

    return _grant(carrier_group_id(), agent_id, scope=EVERYONE)


# ---------------------------------------------------------------------------
# card.ownership
# ---------------------------------------------------------------------------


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
        "via_groups": [{"id": w["sales"], "name": "Sales Ops"}],
        "via_everyone": False,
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


# ---------------------------------------------------------------------------
# /reach
# ---------------------------------------------------------------------------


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
    # Tomas's groups see the pipeline package only.
    resource_grants_repo().create(w["sales"], "data_package", pipeline, assigned_by="admin1")
    # Only Dana (the owner) reaches payroll, through a group Tomas is not in.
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
    _reach_world(w)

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
                "items": [{"type": "data_package", "name": "Sales pipeline"}],
                "hidden_count": 1,
                "hidden_label": "1 data package you can't see",
            }
        ],
        "acts_as_owner": [],
    }
    assert "Payroll" not in json.dumps(body)

    # The owner and an admin see every name.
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
    assert data["hidden_count"] == 0 or data["hidden_label"].endswith("you can't see")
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
    assert conn["items"] == [{"type": "connection", "name": "Keboola"}]
    assert conn["hidden_count"] == 1 and "Hidden CRM" not in json.dumps(body)
    owner_view = client.get("/api/v1/agents/ag1/reach", headers=_auth(w["tok"]["dana"])).json()
    assert owner_view["acts_as_owner"] == []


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


# ---------------------------------------------------------------------------
# agent_shared_with_you
# ---------------------------------------------------------------------------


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
    assert recipients == ["tomas"]  # dana owns it, sam is the actor
    payload = next(p for u, p in sent if p["kind"] == "agent_shared_with_you")
    assert payload == {
        "kind": "agent_shared_with_you",
        "title": "Dana Novak shared “Pipeline digest” with Sales Ops",
        "body": "You can chat with it now.",
        "url": "/agents?open=ag1",
        "event_key": f"agent_shared_with_you:ag1:{w['sales']}:tomas",
        "target_type": "agent",
        "target_id": "ag1",
    }


@pytest.mark.parametrize("backend", BACKENDS)
def test_people_who_already_had_access_or_everyone_grants_are_not_notified(
    tmp_path, monkeypatch, pg_engine, backend, sent
):
    from app.services.agent_share_notify import notify_agent_shared_with_you

    _client(backend, tmp_path, monkeypatch, pg_engine)
    w = _world()
    _agent("ag1")
    _grant(w["fin"])  # Tomas already reaches it through Finance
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
    notify_agent_shared_with_you("ag1", w["sales"], actor_id="admin1")
    assert sent == []
    notify_agent_shared_with_you("nope", w["sales"], actor_id="admin1")
    assert sent == []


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
    assert [p for _, p in sent if p["kind"] == "agent_shared_with_you"] == []  # nothing before approval
    request_id = client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token)).json()["data"][0][
        "id"
    ]
    ok = client.patch(
        f"/api/admin/share-requests/{request_id}", json={"decision": "approve"}, headers=_auth(admin_token)
    )
    assert ok.status_code == 200, ok.text
    shared = [(u, p) for u, p in sent if p["kind"] == "agent_shared_with_you"]
    assert sorted(u for u, _ in shared) == ["sam", "tomas"]
    # The requester is the owner: the owner gets the decision notice, not this one.
    assert all(u != "dana" for u, _ in shared)


def test_removal_and_late_joiners_do_not_notify(tmp_path, monkeypatch, pg_engine, sent):
    from src.repositories import user_group_members_repo

    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    w = _world()
    _agent("ag1")
    _grant(w["sales"])
    user_group_members_repo().add_member("olga", w["sales"], source="admin", added_by="admin1")
    client.put("/api/sharing/agent/ag1", json={"group_ids": []}, headers=_auth(admin_token))
    assert [p for _, p in sent if p["kind"] == "agent_shared_with_you"] == []

"""Four product decisions on artifact sharing (PR #2969).

1. An ``audience_exceeded`` refusal explains itself: it names the groups
   (and, to the owner/an Admin, the people) the live-data service account
   does not cover, and its ``hint`` lists the three ways out.
2. An owner may REMOVE any group grant on their own artifact — also one an
   Admin or a previous owner added, outside the owner's shareable set
   (``remove_group_ids``). Adding stays limited to the shareable set.
3. The generic admin grant API refuses ``resource_type=artifact``; artifact
   sharing has one writer, the sharing API.
4. A trashed artifact is invisible to everyone but its owner and Admins.
"""

from __future__ import annotations

import pytest

from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    monkeypatch.setattr("app.api.sharing.notify_new_grantees", lambda *a, **k: None)


@pytest.fixture
def env(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("artifact sharing is Postgres-only (A3 ratchet)")
    from app.auth.jwt import create_access_token
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    users_repo().create(id="bob1", email="bob@test.com", name="Bob")
    users_repo().create(id="carol1", email="carol@test.com", name="Carol")
    group = user_groups_repo().create(name="team-a")
    group_b = user_groups_repo().create(name="team-b")
    group_c = user_groups_repo().create(name="team-c")  # the owner is NOT a member
    for g in (group, group_b):
        user_group_members_repo().add_member("analyst1", g["id"], source="test")
    user_group_members_repo().add_member("carol1", group_c["id"], source="test")
    c = seeded_app_both["client"]
    tok = _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# Doc", "title": "Decisions"}, headers=tok).json()
    return {
        "c": c,
        "tok": tok,
        "admin": _auth(seeded_app_both["admin_token"]),
        "bob": _auth(create_access_token("bob1", "bob@test.com")),
        "carol": _auth(create_access_token("carol1", "carol@test.com")),
        "pub": pub,
        "group": group["id"],
        "group_b": group_b["id"],
        "group_c": group_c["id"],
    }


def _url(env) -> str:
    return f"/api/sharing/artifact/{env['pub']['id']}"


def _shared_mode(env, audience: list[str]) -> str:
    c, admin, tok = env["c"], env["admin"], env["tok"]
    r = c.post("/api/admin/service-accounts", json={"name": "svc", "slug": "svc-decisions"}, headers=admin)
    assert r.status_code == 201, r.text
    account_id = r.json()["id"]
    _set_audience(env, account_id, audience)
    r3 = c.put(
        f"/api/artifacts/{env['pub']['id']}/data-settings",
        json={"data_mode": "shared", "data_identity_user_id": account_id},
        headers=tok,
    )
    assert r3.status_code == 200, r3.text
    return account_id


def _set_audience(env, account_id: str, audience: list[str]) -> None:
    r = env["c"].put(
        f"/api/admin/service-accounts/{account_id}/artifact-audience",
        json={"group_ids": audience},
        headers=env["admin"],
    )
    assert r.status_code == 200, r.text


def _everyone() -> str:
    from src.grant_scopes import carrier_group_id

    return carrier_group_id()


def _assert_three_options(hint: str) -> None:
    low = hint.lower()
    assert "remove" in low
    assert "admin" in low and "audience" in low
    assert "per-reader" in low or "viewer" in low


# ---------------------------------------------------------------------------
# 1. audience_exceeded explains itself
# ---------------------------------------------------------------------------


def test_narrowing_the_link_is_refused_and_names_the_uncovered_group(env):
    c, tok, pid = env["c"], env["tok"], env["pub"]["id"]
    account = _shared_mode(env, [env["group"], env["group_b"], _everyone()])
    assert c.put(f"/api/artifacts/{pid}/visibility", json={"visibility": "public"}, headers=tok).status_code == 200
    assert c.put(_url(env), json={"group_ids": [env["group_b"]]}, headers=tok).status_code == 200
    _set_audience(env, account, [env["group"]])

    r = c.put(f"/api/artifacts/{pid}/visibility", json={"visibility": "instance"}, headers=tok)
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "audience_exceeded"
    assert {g["name"] for g in detail["uncovered_groups"]} == {"team-b"}
    assert all("group_id" in g for g in detail["uncovered_groups"])
    assert detail["owner_uncovered"] is False
    _assert_three_options(detail["hint"])
    # The message says the artifact is ALREADY shared too widely — not that
    # this change would open it further.
    assert "already" in detail["message"].lower()


def test_instance_audience_refusal_counts_people_for_an_editor(env):
    """People are named to the owner and Admins only; an Editor who changes
    who can open the link learns how many, as on the detail page."""
    from src.repositories import artifacts_repo

    c, tok, pid = env["c"], env["tok"], env["pub"]["id"]
    account = _shared_mode(env, [env["group"], env["group_b"]])
    repo = artifacts_repo()
    with repo.engine.begin() as conn:  # carol (team-c only) is outside the audience
        repo.replace_user_grants(conn, pid, {"bob1": "manage", "carol1": "read"}, actor_id="analyst1")
    from src.repositories import user_group_members_repo

    user_group_members_repo().add_member("bob1", env["group"], source="test")
    _set_audience(env, account, [env["group"]])

    r = c.patch(f"/api/artifacts/{pid}", json={"instance_audience": "shared"}, headers=env["bob"])
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "audience_exceeded"
    assert "uncovered_people" not in detail
    assert detail["uncovered_people_count"] == 1

    r2 = c.patch(f"/api/artifacts/{pid}", json={"instance_audience": "shared"}, headers=tok)
    assert r2.status_code == 409, r2.text
    assert r2.json()["detail"]["uncovered_people"] == [{"user_id": "carol1", "name": "Carol"}]


def test_sharing_put_refusal_names_the_group(env):
    _shared_mode(env, [env["group"]])
    r = env["c"].put(_url(env), json={"group_ids": [env["group_b"]]}, headers=env["tok"])
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert [g["name"] for g in detail["uncovered_groups"]] == ["team-b"]
    _assert_three_options(detail["hint"])


def test_data_settings_refusal_names_the_group(env):
    c, tok, pid = env["c"], env["tok"], env["pub"]["id"]
    assert c.put(_url(env), json={"group_ids": [env["group_b"]]}, headers=tok).status_code == 200
    r = c.post("/api/admin/service-accounts", json={"name": "svc", "slug": "svc-ds"}, headers=env["admin"])
    account = r.json()["id"]
    _set_audience(env, account, [env["group"]])
    r = c.put(
        f"/api/artifacts/{pid}/data-settings",
        json={"data_mode": "shared", "data_identity_user_id": account},
        headers=tok,
    )
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert [g["name"] for g in detail["uncovered_groups"]] == ["team-b"]
    _assert_three_options(detail["hint"])


def test_transfer_refusal_says_the_new_owner_is_uncovered(env):
    _shared_mode(env, [env["group"]])
    r = env["c"].post(
        f"/api/admin/artifacts/{env['pub']['id']}/transfer-ownership",
        json={"new_owner_user_id": "carol1"},
        headers=env["admin"],
    )
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["owner_uncovered"] is True
    assert detail["uncovered_groups"] == []
    _assert_three_options(detail["hint"])


# ---------------------------------------------------------------------------
# 2. an owner may remove any group grant
# ---------------------------------------------------------------------------


def _admin_shares_group_c(env, level: str = "manage") -> None:
    r = env["c"].put(
        _url(env), json={"group_ids": [env["group_c"]], "levels": {env["group_c"]: level}}, headers=env["admin"]
    )
    assert r.status_code == 200, r.text


def test_owner_removes_a_group_an_admin_added(env):
    from src.repositories import artifacts_repo

    _admin_shares_group_c(env)
    r = env["c"].put(_url(env), json={"remove_group_ids": [env["group_c"]]}, headers=env["tok"])
    assert r.status_code == 200, r.text
    assert r.json()["group_ids"] == []
    assert artifacts_repo().grants_for(env["pub"]["id"]) == []
    # Carol, reaching it only through team-c, no longer opens it.
    assert env["c"].get(f"/api/artifacts/{env['pub']['id']}", headers=env["carol"]).status_code == 404


def test_owner_removes_a_level_only_group_an_admin_added(env):
    from src.repositories import artifacts_repo

    r = env["c"].put(_url(env), json={"levels": {env["group_c"]: "contribute"}}, headers=env["admin"])
    assert r.status_code == 200, r.text
    r = env["c"].put(_url(env), json={"remove_group_ids": [env["group_c"]]}, headers=env["tok"])
    assert r.status_code == 200, r.text
    assert artifacts_repo().grants_for(env["pub"]["id"]) == []


def test_removal_is_not_refused_by_the_audience_rule(env):
    account = _shared_mode(env, [env["group"], env["group_c"]])
    _admin_shares_group_c(env, "read")
    _set_audience(env, account, [env["group"]])  # team-c is now outside the audience
    r = env["c"].put(_url(env), json={"remove_group_ids": [env["group_c"]]}, headers=env["tok"])
    assert r.status_code == 200, r.text
    assert r.json()["group_ids"] == []


def test_sending_back_a_stored_foreign_group_keeps_it(env):
    """The CLI and MCP tools send the full stored set back: a group the owner
    cannot share into but which is already there is kept, not a 403."""
    _admin_shares_group_c(env)
    g, gc = env["group"], env["group_c"]
    r = env["c"].put(_url(env), json={"group_ids": [g, gc], "levels": {gc: "manage"}}, headers=env["tok"])
    assert r.status_code == 200, r.text
    assert set(r.json()["group_ids"]) == {g, gc}
    assert r.json()["levels"] == {gc: "manage"}


def test_owner_may_lower_but_not_raise_a_foreign_groups_role(env):
    _admin_shares_group_c(env, "contribute")
    gc = env["group_c"]
    raised = env["c"].put(_url(env), json={"group_ids": [gc], "levels": {gc: "manage"}}, headers=env["tok"])
    assert raised.status_code == 403, raised.text
    assert raised.json()["detail"] == "group_not_shareable"
    lowered = env["c"].put(_url(env), json={"group_ids": [gc], "levels": {gc: "read"}}, headers=env["tok"])
    assert lowered.status_code == 200, lowered.text
    assert lowered.json()["group_ids"] == [gc]
    assert lowered.json()["levels"] == {}


def test_levels_only_update_keeps_a_foreign_groups_read_grant(env):
    """A levels-only PUT (no ``group_ids``) that names a foreign group must
    not drop its plain read grant just because the group sits outside the
    caller's shareable set — that used to make ``group_ids`` for the write
    ``stored_read & shareable``, so a foreign group named only to lower its
    role fell out of the new read-grant set and lost read outright, even
    though only ``remove_group_ids`` is supposed to take read away from a
    foreign group (review finding)."""
    _admin_shares_group_c(env, "manage")
    gc = env["group_c"]
    r = env["c"].put(_url(env), json={"levels": {gc: "contribute"}}, headers=env["tok"])
    assert r.status_code == 200, r.text
    assert gc in r.json()["group_ids"]
    assert r.json()["levels"] == {gc: "contribute"}
    # Carol (reachable only through team-c) still opens it — read was kept.
    assert env["c"].get(f"/api/artifacts/{env['pub']['id']}", headers=env["carol"]).status_code == 200
    # Removing the role entirely (another levels-only request) leaves the
    # group at plain read, not gone.
    r2 = env["c"].put(_url(env), json={"levels": {gc: "read"}}, headers=env["tok"])
    assert r2.status_code == 200, r2.text
    assert gc in r2.json()["group_ids"]
    assert r2.json()["levels"] == {}
    assert env["c"].get(f"/api/artifacts/{env['pub']['id']}", headers=env["carol"]).status_code == 200


def test_owner_still_cannot_add_a_foreign_group(env):
    r = env["c"].put(_url(env), json={"group_ids": [env["group_c"]]}, headers=env["tok"])
    assert r.status_code == 403, r.text
    assert r.json()["detail"] == "group_not_shareable"


def test_removing_and_keeping_the_same_group_is_a_422(env):
    g = env["group"]
    r = env["c"].put(_url(env), json={"group_ids": [g], "remove_group_ids": [g]}, headers=env["tok"])
    assert r.status_code == 422, r.text
    assert r.json()["detail"]["error"] == "conflicting_group"


# ---------------------------------------------------------------------------
# 3. the generic admin grant API refuses artifacts
# ---------------------------------------------------------------------------


def test_admin_grant_api_refuses_an_artifact(env):
    r = env["c"].post(
        "/api/admin/grants",
        json={"group_id": env["group"], "resource_type": "artifact", "resource_id": env["pub"]["id"]},
        headers=env["admin"],
    )
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "use_artifact_sharing"
    assert "/api/sharing/artifact/" in detail["message"]
    assert "agnes artifact share" in detail["message"]


def test_existing_artifact_grant_rows_keep_working(env):
    """A pre-existing ``resource_grants`` artifact row (written before the
    refusal) still grants read and is listed/deletable by an Admin."""
    from src.repositories import resource_grants_repo

    gid = resource_grants_repo().create(
        group_id=env["group_c"], resource_type="artifact", resource_id=env["pub"]["id"], assigned_by="admin"
    )
    assert env["c"].get(f"/api/artifacts/{env['pub']['id']}", headers=env["carol"]).status_code == 200
    r = env["c"].delete(f"/api/admin/grants/{gid}", headers=env["admin"])
    assert r.status_code in (200, 204), r.text
    assert env["c"].get(f"/api/artifacts/{env['pub']['id']}", headers=env["carol"]).status_code == 404


# ---------------------------------------------------------------------------
# 4. trash is invisible to everyone but the owner and Admins
# ---------------------------------------------------------------------------


def test_trashed_artifact_is_gone_for_a_grantee(env):
    c, tok, pid = env["c"], env["tok"], env["pub"]["id"]
    r = c.put(_url(env), json={"users": [{"email": "bob@test.com", "level": "manage"}]}, headers=tok)
    assert r.status_code == 200, r.text
    assert c.get(f"/api/artifacts/{pid}", headers=env["bob"]).status_code == 200
    assert c.delete(f"/api/artifacts/{pid}", headers=tok).status_code == 204

    for path in ("", "/comments", "/data", "/versions", "/watches"):
        got = c.get(f"/api/artifacts/{pid}{path}", headers=env["bob"])
        assert got.status_code == 404, (path, got.status_code, got.text)
    for params in ({}, {"status": "trashed"}, {"view": "shared"}):
        rows = c.get("/api/artifacts", params=params, headers=env["bob"]).json()["data"]
        assert pid not in {row["id"] for row in rows}, params
    # An Editor can no longer restore it: it is not there for them.
    assert c.post(f"/api/artifacts/{pid}/restore", headers=env["bob"]).status_code == 404

    # The owner and an Admin still see it, in the trash view too.
    assert c.get(f"/api/artifacts/{pid}", headers=tok).status_code == 200
    assert c.get(f"/api/artifacts/{pid}", headers=env["admin"]).status_code == 200
    mine = c.get("/api/artifacts", params={"status": "trashed"}, headers=tok).json()["data"]
    assert pid in {row["id"] for row in mine}
    everything = c.get("/api/artifacts", params={"view": "instance", "status": "trashed"}, headers=env["admin"])
    assert pid in {row["id"] for row in everything.json()["data"]}

    assert c.post(f"/api/artifacts/{pid}/restore", headers=tok).status_code == 200
    assert c.get(f"/api/artifacts/{pid}", headers=env["bob"]).status_code == 200

"""HTTP round-trip tests for the agent-sharing approval queue (Track C6).

"A user can build their own agents freely, but SHARING an agent needs ADMIN
APPROVAL." Only ``resource_type == 'agent'`` is gated, and only when the
ACTOR (not the agent's owner) is not an admin — every other combination
stays the pre-existing instant path. PG-only (A3 ratchet): the DuckDB half
of this file asserts that the queue ENHANCEMENT is unavailable there (the
admin ``/api/admin/share-requests*`` surface fails clean with a 501) while
sharing ITSELF never regresses — a non-admin owner's share falls back to
the pre-C6 instant grant rather than a 501.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _pg_client(tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    return build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)


def _duckdb_client(tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    return build_seeded_client("duckdb", tmp_path, monkeypatch, pg_engine)


def _make_owner_and_group(owner_id="owner1", owner_email="owner@test.com", group_name="c6-group"):
    """A non-admin owner (a member of the group, so it's within their
    shareable set — see ``library_sharing.shareable_group_ids``) sharing to
    a group that also holds a grantee who is NOT the owner."""
    from app.auth.jwt import create_access_token
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    users_repo().create(id=owner_id, email=owner_email, name="Owner")
    users_repo().create(id="grantee1", email="grantee@test.com", name="Grantee")
    group = user_groups_repo().create(name=group_name, created_by="admin1")
    user_group_members_repo().add_member(owner_id, group["id"], source="admin", added_by="admin1")
    user_group_members_repo().add_member("grantee1", group["id"], source="admin", added_by="admin1")
    return {
        "owner_token": create_access_token(owner_id, owner_email),
        "grantee_token": create_access_token("grantee1", "grantee@test.com"),
        "group_id": group["id"],
    }


class _InlineThread:
    def __init__(self, target, args=(), daemon=None):
        self._target, self._args = target, args

    def start(self):
        self._target(*self._args)


def _make_outsider(user_id="outsider1", email="outsider@test.com") -> str:
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    users_repo().create(id=user_id, email=email, name="Outsider")
    return create_access_token(user_id, email)


def _create_agent(client, token, name="My Agent") -> str:
    r = client.post("/api/v1/agents", json={"name": name}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ---------------------------------------------------------------------------
# Non-admin owner shares an agent -> queued, not granted
# ---------------------------------------------------------------------------


def test_non_admin_owner_share_queues_a_pending_request_no_grant_yet(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _create_agent(client, env["owner_token"])

    r = client.put(
        f"/api/sharing/agent/{agent_id}",
        json={"group_ids": [env["group_id"]]},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["group_ids"] == []
    assert body["pending_group_ids"] == [env["group_id"]]
    assert body["visibility"] == "private"

    # GET reflects the same pending state.
    got = client.get(f"/api/sharing/agent/{agent_id}", headers=_auth(env["owner_token"]))
    assert got.status_code == 200
    assert got.json()["pending_group_ids"] == [env["group_id"]]
    assert got.json()["group_ids"] == []

    # C2.3 runtime: the grantee is NOT granted yet.
    runtime = client.get(f"/api/v1/agents/{agent_id}", headers=_auth(env["grantee_token"]))
    assert runtime.status_code == 404

    # The admin queue shows it.
    listed = client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token))
    assert listed.status_code == 200
    rows = listed.json()["data"]
    assert len(rows) == 1
    assert rows[0]["resource_type"] == "agent"
    assert rows[0]["resource_id"] == agent_id
    assert rows[0]["requested_group_id"] == env["group_id"]
    assert rows[0]["status"] == "pending"


def test_non_admin_owner_share_with_everyone_queues_a_pending_request(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _create_agent(client, env["owner_token"])

    r = client.put(
        f"/api/sharing/agent/{agent_id}",
        json={"group_ids": ["everyone"]},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["group_ids"] == []
    assert body["pending_group_ids"] == ["everyone"]
    assert body["visibility"] == "private"

    got = client.get(f"/api/sharing/agent/{agent_id}", headers=_auth(env["owner_token"]))
    assert got.json()["pending_group_ids"] == ["everyone"]

    again = client.put(
        f"/api/sharing/agent/{agent_id}",
        json={"group_ids": ["everyone"]},
        headers=_auth(env["owner_token"]),
    )
    assert again.status_code == 200
    assert again.json()["pending_group_ids"] == ["everyone"]
    listed = client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token))
    assert listed.json()["total"] == 1


def test_admin_approving_an_everyone_request_writes_an_everyone_scoped_grant(tmp_path, monkeypatch, pg_engine):
    from src.grant_scopes import EVERYONE, carrier_group_id
    from src.repositories import resource_grants_repo

    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    outsider_token = _make_outsider()
    agent_id = _create_agent(client, env["owner_token"])
    client.put(
        f"/api/sharing/agent/{agent_id}",
        json={"group_ids": ["everyone"]},
        headers=_auth(env["owner_token"]),
    )
    request_id = client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token)).json()["data"][0][
        "id"
    ]
    assert client.get(f"/api/v1/agents/{agent_id}", headers=_auth(outsider_token)).status_code == 404

    r = client.patch(
        f"/api/admin/share-requests/{request_id}",
        json={"decision": "approve"},
        headers=_auth(admin_token),
    )
    assert r.status_code == 200, r.text

    grants = [
        g
        for g in resource_grants_repo().list_all(resource_type="agent")
        if g["resource_id"] == agent_id and g["group_id"] == carrier_group_id()
    ]
    assert len(grants) == 1
    assert grants[0]["scope"] == EVERYONE

    got = client.get(f"/api/sharing/agent/{agent_id}", headers=_auth(env["owner_token"]))
    assert got.json()["group_ids"] == ["everyone"]
    assert got.json()["visibility"] == "workspace"
    assert got.json()["pending_group_ids"] == []
    assert client.get(f"/api/v1/agents/{agent_id}", headers=_auth(outsider_token)).status_code == 200


def test_approving_an_everyone_request_widens_a_plain_grant_already_on_the_carrier_group(
    tmp_path, monkeypatch, pg_engine
):
    from src.grant_scopes import EVERYONE, carrier_group_id
    from src.repositories import resource_grants_repo

    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    outsider_token = _make_outsider()
    agent_id = _create_agent(client, env["owner_token"])
    client.put(
        f"/api/sharing/agent/{agent_id}",
        json={"group_ids": ["everyone"]},
        headers=_auth(env["owner_token"]),
    )
    request_id = client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token)).json()["data"][0][
        "id"
    ]
    resource_grants_repo().create(carrier_group_id(), "agent", agent_id, assigned_by="admin1")

    r = client.patch(
        f"/api/admin/share-requests/{request_id}",
        json={"decision": "approve"},
        headers=_auth(admin_token),
    )
    assert r.status_code == 200, r.text

    grants = [
        g
        for g in resource_grants_repo().list_all(resource_type="agent")
        if g["resource_id"] == agent_id and g["group_id"] == carrier_group_id()
    ]
    assert len(grants) == 1
    assert grants[0]["scope"] == EVERYONE
    assert client.get(f"/api/v1/agents/{agent_id}", headers=_auth(outsider_token)).status_code == 200


def test_double_submitted_put_does_not_duplicate_the_pending_request(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _create_agent(client, env["owner_token"])

    for expected in (202, 200):
        r = client.put(
            f"/api/sharing/agent/{agent_id}",
            json={"group_ids": [env["group_id"]]},
            headers=_auth(env["owner_token"]),
        )
        assert r.status_code == expected, r.text
        assert r.json()["pending_group_ids"] == [env["group_id"]]

    listed = client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token))
    assert listed.json()["total"] == 1


# ---------------------------------------------------------------------------
# Admin approves -> grant lands, C2.3 runtime honors it
# ---------------------------------------------------------------------------


def test_admin_approve_grants_access_and_marks_decided(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _create_agent(client, env["owner_token"])
    client.put(
        f"/api/sharing/agent/{agent_id}",
        json={"group_ids": [env["group_id"]]},
        headers=_auth(env["owner_token"]),
    )
    request_id = client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token)).json()["data"][0][
        "id"
    ]

    r = client.patch(
        f"/api/admin/share-requests/{request_id}",
        json={"decision": "approve"},
        headers=_auth(admin_token),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "approved"
    assert body["decided_by"] == "admin1"
    assert body["decided_at"] is not None

    # The grant now exists — GET reflects it, and the pending queue clears.
    got = client.get(f"/api/sharing/agent/{agent_id}", headers=_auth(env["owner_token"]))
    assert got.json()["group_ids"] == [env["group_id"]]
    assert got.json()["pending_group_ids"] == []

    # C2.3 runtime honors the ResourceType.AGENT grant end to end.
    runtime = client.get(f"/api/v1/agents/{agent_id}", headers=_auth(env["grantee_token"]))
    assert runtime.status_code == 200
    assert runtime.json()["id"] == agent_id

    # Re-approving the same (now-decided) request is a clean 404, not a
    # double grant / double audit entry.
    again = client.patch(
        f"/api/admin/share-requests/{request_id}",
        json={"decision": "approve"},
        headers=_auth(admin_token),
    )
    assert again.status_code == 404


def _queue_request(client, env, group_id):
    agent_id = _create_agent(client, env["owner_token"])
    r = client.put(
        f"/api/sharing/agent/{agent_id}",
        json={"group_ids": [group_id]},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 202, r.text
    return agent_id


def _pending_request_id(client, admin_token):
    return client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token)).json()["data"][0]["id"]


def _approve(client, admin_token, request_id):
    return client.patch(
        f"/api/admin/share-requests/{request_id}",
        json={"decision": "approve"},
        headers=_auth(admin_token),
    )


def _assert_refused_and_still_pending(client, admin_token, request_id, agent_id):
    from src.repositories import resource_grants_repo

    r = _approve(client, admin_token, request_id)
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail and not detail.endswith(".")
    assert not [g for g in resource_grants_repo().list_all(resource_type="agent") if g["resource_id"] == agent_id]
    pending = client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token)).json()
    assert [x["id"] for x in pending["data"]] == [request_id]
    # Decline still works on a refused request.
    rej = client.patch(
        f"/api/admin/share-requests/{request_id}",
        json={"decision": "reject"},
        headers=_auth(admin_token),
    )
    assert rej.status_code == 200
    return detail


def test_approve_refused_when_agent_was_deleted(tmp_path, monkeypatch, pg_engine):
    from src.repositories import agents_repo

    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _queue_request(client, env, env["group_id"])
    request_id = _pending_request_id(client, admin_token)
    # Soft-delete directly: the API delete would withdraw the request.
    agents_repo().soft_delete(agent_id)
    detail = _assert_refused_and_still_pending(client, admin_token, request_id, agent_id)
    assert "deleted" in detail


def test_approve_refused_when_ownership_moved(tmp_path, monkeypatch, pg_engine):
    import sqlalchemy as sa

    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _queue_request(client, env, env["group_id"])
    request_id = _pending_request_id(client, admin_token)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE agents SET owner_user_id = 'grantee1' WHERE id = :i"), {"i": agent_id})
    detail = _assert_refused_and_still_pending(client, admin_token, request_id, agent_id)
    assert "no longer owns" in detail


def test_approve_refused_when_requester_left_the_group(tmp_path, monkeypatch, pg_engine):
    from src.repositories import user_group_members_repo

    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _queue_request(client, env, env["group_id"])
    request_id = _pending_request_id(client, admin_token)
    user_group_members_repo().remove_member("owner1", env["group_id"])
    detail = _assert_refused_and_still_pending(client, admin_token, request_id, agent_id)
    assert "no longer a member" in detail


def test_approve_refused_when_owner_is_deactivated(tmp_path, monkeypatch, pg_engine):
    from src.repositories import users_repo

    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _queue_request(client, env, env["group_id"])
    request_id = _pending_request_id(client, admin_token)
    users_repo().update("owner1", active=False)
    detail = _assert_refused_and_still_pending(client, admin_token, request_id, agent_id)
    assert "Owner's account is deactivated" in detail


def test_approve_refused_when_owner_row_is_missing(tmp_path, monkeypatch, pg_engine):
    import app.api.share_requests_admin as mod

    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _queue_request(client, env, env["group_id"])
    request_id = _pending_request_id(client, admin_token)
    real = mod.users_repo

    class _NoOwner:
        def __init__(self, inner):
            self._inner = inner

        def get_by_id(self, uid):
            return None if uid == "owner1" else self._inner.get_by_id(uid)

        def __getattr__(self, name):
            return getattr(self._inner, name)

    monkeypatch.setattr(mod, "users_repo", lambda: _NoOwner(real()))
    detail = _assert_refused_and_still_pending(client, admin_token, request_id, agent_id)
    assert "has no owner" in detail


def test_approve_refused_when_the_group_no_longer_exists(tmp_path, monkeypatch, pg_engine):
    import app.api.share_requests_admin as mod

    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _queue_request(client, env, env["group_id"])
    request_id = _pending_request_id(client, admin_token)
    real = mod.user_groups_repo

    class _NoGroup:
        def __init__(self, inner):
            self._inner = inner

        def get(self, gid):
            return None if gid == env["group_id"] else self._inner.get(gid)

        def __getattr__(self, name):
            return getattr(self._inner, name)

    monkeypatch.setattr(mod, "user_groups_repo", lambda: _NoGroup(real()))
    detail = _assert_refused_and_still_pending(client, admin_token, request_id, agent_id)
    assert "no longer exists" in detail


def test_approve_everyone_is_exempt_from_the_membership_check(tmp_path, monkeypatch, pg_engine):
    from src.grant_scopes import carrier_group_id
    from src.repositories import user_group_members_repo

    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    _queue_request(client, env, "everyone")
    request_id = _pending_request_id(client, admin_token)
    carrier = carrier_group_id()
    if user_group_members_repo().has_membership("owner1", carrier):
        user_group_members_repo().remove_member("owner1", carrier)
    assert _approve(client, admin_token, request_id).status_code == 200


def test_admin_reject_leaves_no_grant(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _create_agent(client, env["owner_token"])
    client.put(
        f"/api/sharing/agent/{agent_id}",
        json={"group_ids": [env["group_id"]]},
        headers=_auth(env["owner_token"]),
    )
    request_id = client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token)).json()["data"][0][
        "id"
    ]

    r = client.patch(
        f"/api/admin/share-requests/{request_id}",
        json={"decision": "reject"},
        headers=_auth(admin_token),
    )
    assert r.status_code == 200
    assert r.json()["status"] == "rejected"

    got = client.get(f"/api/sharing/agent/{agent_id}", headers=_auth(env["owner_token"]))
    assert got.json()["group_ids"] == []
    assert got.json()["pending_group_ids"] == []

    runtime = client.get(f"/api/v1/agents/{agent_id}", headers=_auth(env["grantee_token"]))
    assert runtime.status_code == 404


def test_admin_decide_rejects_unknown_decision_value(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _create_agent(client, env["owner_token"])
    client.put(
        f"/api/sharing/agent/{agent_id}",
        json={"group_ids": [env["group_id"]]},
        headers=_auth(env["owner_token"]),
    )
    request_id = client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token)).json()["data"][0][
        "id"
    ]

    r = client.patch(
        f"/api/admin/share-requests/{request_id}",
        json={"decision": "maybe"},
        headers=_auth(admin_token),
    )
    assert r.status_code == 400

    # Still pending — the bad request never touched the row.
    still_pending = client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token)).json()
    assert still_pending["total"] == 1


def test_owner_unticking_a_pending_group_withdraws_the_request(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _create_agent(client, env["owner_token"])
    client.put(
        f"/api/sharing/agent/{agent_id}", json={"group_ids": [env["group_id"]]}, headers=_auth(env["owner_token"])
    )

    r = client.put(f"/api/sharing/agent/{agent_id}", json={"group_ids": []}, headers=_auth(env["owner_token"]))
    assert r.status_code == 200, r.text
    assert r.json()["pending_group_ids"] == []
    assert r.json()["group_ids"] == []

    listed = client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token))
    assert listed.json()["total"] == 0
    rows = client.get("/api/admin/share-requests", headers=_auth(admin_token)).json()["data"]
    assert [(row["status"], row["decided_by"]) for row in rows] == [("withdrawn", "owner1")]


def test_owner_agent_list_carries_sharing_summary_grantee_list_does_not(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _create_agent(client, env["owner_token"], name="Summary Agent")

    def owner_card():
        rows = client.get("/api/v1/agents", headers=_auth(env["owner_token"])).json()["data"]
        return next(r for r in rows if r["id"] == agent_id)["card"]

    assert owner_card()["sharing"] == {
        "visibility": "private",
        "groups": [],
        "pending": [],
        "rejected": [],
        "rejected_notes": {},
        "approval_required": True,
    }

    client.put(
        f"/api/sharing/agent/{agent_id}", json={"group_ids": [env["group_id"]]}, headers=_auth(env["owner_token"])
    )
    sharing = owner_card()["sharing"]
    assert sharing["pending"] == ["c6-group"]
    assert sharing["groups"] == []
    assert sharing["visibility"] == "private"

    request_id = client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token)).json()["data"][0][
        "id"
    ]
    client.patch(f"/api/admin/share-requests/{request_id}", json={"decision": "approve"}, headers=_auth(admin_token))
    sharing = owner_card()["sharing"]
    assert sharing == {
        "visibility": "shared",
        "groups": ["c6-group"],
        "pending": [],
        "rejected": [],
        "rejected_notes": {},
        "approval_required": True,
    }

    grantee_rows = client.get("/api/v1/agents", headers=_auth(env["grantee_token"])).json()["data"]
    shared_row = next(r for r in grantee_rows if r["id"] == agent_id)
    assert "sharing" not in shared_row["card"]


def test_owner_card_names_a_rejected_share_until_it_is_requested_again(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _create_agent(client, env["owner_token"])
    client.put(
        f"/api/sharing/agent/{agent_id}", json={"group_ids": [env["group_id"]]}, headers=_auth(env["owner_token"])
    )
    request_id = client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token)).json()["data"][0][
        "id"
    ]
    client.patch(
        f"/api/admin/share-requests/{request_id}",
        json={"decision": "reject", "note": "Too broad for this group"},
        headers=_auth(admin_token),
    )

    def owner_sharing():
        rows = client.get("/api/v1/agents", headers=_auth(env["owner_token"])).json()["data"]
        return next(r for r in rows if r["id"] == agent_id)["card"]["sharing"]

    assert owner_sharing()["rejected"] == ["c6-group"]
    assert owner_sharing()["rejected_notes"] == {"c6-group": "Too broad for this group"}
    assert owner_sharing()["pending"] == []

    again = client.put(
        f"/api/sharing/agent/{agent_id}", json={"group_ids": [env["group_id"]]}, headers=_auth(env["owner_token"])
    )
    assert again.status_code == 202
    assert owner_sharing()["rejected"] == []
    assert owner_sharing()["pending"] == ["c6-group"]


def test_admin_owner_unticking_or_granting_a_pending_group_closes_the_request(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    from src.repositories import user_groups_repo

    other = user_groups_repo().create(name="c6-other", created_by="admin1")
    agent_id = _create_agent(client, env["owner_token"])
    client.put(
        f"/api/sharing/agent/{agent_id}",
        json={"group_ids": [env["group_id"]]},
        headers=_auth(env["owner_token"]),
    )

    granted = client.put(
        f"/api/sharing/agent/{agent_id}", json={"group_ids": [env["group_id"]]}, headers=_auth(admin_token)
    )
    assert granted.status_code == 200
    assert granted.json()["group_ids"] == [env["group_id"]]
    assert granted.json()["pending_group_ids"] == []
    statuses = [r["status"] for r in client.get("/api/admin/share-requests", headers=_auth(admin_token)).json()["data"]]
    assert statuses == ["approved"]

    client.put(
        f"/api/sharing/agent/{agent_id}",
        json={"group_ids": [env["group_id"], other["id"]]},
        headers=_auth(admin_token),
    )
    client.put(f"/api/sharing/agent/{agent_id}", json={"group_ids": [env["group_id"]]}, headers=_auth(admin_token))
    assert client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token)).json()["total"] == 0


def test_deleting_an_agent_withdraws_its_pending_shares(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _create_agent(client, env["owner_token"])
    client.put(
        f"/api/sharing/agent/{agent_id}", json={"group_ids": [env["group_id"]]}, headers=_auth(env["owner_token"])
    )

    assert client.delete(f"/api/v1/agents/{agent_id}", headers=_auth(env["owner_token"])).status_code == 204

    assert client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token)).json()["total"] == 0
    withdrawn = client.get("/api/admin/share-requests?status=withdrawn", headers=_auth(admin_token)).json()["data"]
    assert [r["resource_id"] for r in withdrawn] == [agent_id]

    from app.web.admin_signals import _resolve_agent_share_requests

    assert _resolve_agent_share_requests() is None


def test_decline_reason_reaches_the_owner_once_and_clears_when_seen(tmp_path, monkeypatch, pg_engine):
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr("app.services.agent_share_notify.threading", SimpleNamespace(Thread=_InlineThread))
    monkeypatch.setattr(
        "src.artifacts.share_notify.send_user_email", lambda user, subject, text, html: sent.append(("email", text))
    )
    monkeypatch.setattr(
        "src.artifacts.share_notify.send_user_chat", lambda uid, text, **kw: sent.append(("chat", text))
    )
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _create_agent(client, env["owner_token"], name="Reasoned Agent")
    client.put(
        f"/api/sharing/agent/{agent_id}", json={"group_ids": [env["group_id"]]}, headers=_auth(env["owner_token"])
    )
    request_id = client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token)).json()["data"][0][
        "id"
    ]

    declined = client.patch(
        f"/api/admin/share-requests/{request_id}",
        json={"decision": "reject", "note": "  Finance data stays with finance  "},
        headers=_auth(admin_token),
    )
    assert declined.status_code == 200
    assert declined.json()["note"] == "Finance data stays with finance"
    assert [channel for channel, _ in sent] == ["email", "chat"]
    assert "declined sharing “Reasoned Agent” with c6-group" in sent[0][1]
    assert "Admin:\nFinance data stays with finance" in sent[0][1]

    state = client.get(f"/api/sharing/agent/{agent_id}", headers=_auth(env["owner_token"])).json()
    assert [(d["group_id"], d["note"]) for d in state["declined"]] == [
        (env["group_id"], "Finance data stays with finance")
    ]

    assert client.post(f"/api/sharing/agent/{agent_id}/declines/seen", headers=_auth(admin_token)).json() == {
        "acknowledged": 0
    }
    seen = client.post(f"/api/sharing/agent/{agent_id}/declines/seen", headers=_auth(env["owner_token"]))
    assert seen.json() == {"acknowledged": 1}
    assert client.get(f"/api/sharing/agent/{agent_id}", headers=_auth(env["owner_token"])).json()["declined"] == []
    rows = client.get("/api/v1/agents", headers=_auth(env["owner_token"])).json()["data"]
    assert next(r for r in rows if r["id"] == agent_id)["card"]["sharing"]["rejected"] == []

    history = client.get(
        f"/api/admin/share-requests?resource_type=agent&resource_id={agent_id}", headers=_auth(admin_token)
    ).json()["data"]
    assert [(h["status"], h["note"]) for h in history] == [("rejected", "Finance data stays with finance")]

    outsider = _make_outsider()
    assert client.post(f"/api/sharing/agent/{agent_id}/declines/seen", headers=_auth(outsider)).status_code == 404


def test_access_page_grant_closes_the_waiting_request(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _create_agent(client, env["owner_token"])
    client.put(
        f"/api/sharing/agent/{agent_id}", json={"group_ids": [env["group_id"]]}, headers=_auth(env["owner_token"])
    )

    granted = client.post(
        "/api/admin/grants",
        json={"group_id": env["group_id"], "resource_type": "agent", "resource_id": agent_id},
        headers=_auth(admin_token),
    )
    assert granted.status_code in (200, 201), granted.text

    history = client.get(
        f"/api/admin/share-requests?resource_type=agent&resource_id={agent_id}", headers=_auth(admin_token)
    ).json()["data"]
    assert [(h["status"], h["note"]) for h in history] == [("approved", None)]
    events = client.get(f"/api/admin/agents/{agent_id}/sharing-history", headers=_auth(admin_token)).json()["events"]
    approved = next(e for e in events if e["kind"] == "approved")
    assert approved["via"] == "access_page" and approved["note"] is None
    assert not [e for e in events if e["kind"] == "added"], "the approval already says who granted it"
    inventory = client.get("/api/admin/agents", headers=_auth(admin_token)).json()
    row = next(r for r in inventory["rows"] if r["id"] == agent_id)
    assert row["pending_shares"] == []
    assert [(s["group"], s["source"]) for s in row["shares"]] == [("c6-group", "access_page")]
    assert inventory["pending_total"] == 0


def test_admin_sharing_history_shows_requests_decisions_and_removals(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _create_agent(client, env["owner_token"])
    client.put(
        f"/api/sharing/agent/{agent_id}", json={"group_ids": [env["group_id"]]}, headers=_auth(env["owner_token"])
    )
    request_id = client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token)).json()["data"][0][
        "id"
    ]
    client.patch(f"/api/admin/share-requests/{request_id}", json={"decision": "approve"}, headers=_auth(admin_token))
    client.put(f"/api/sharing/agent/{agent_id}", json={"group_ids": []}, headers=_auth(env["owner_token"]))
    grant = client.post(
        "/api/admin/grants",
        json={"group_id": env["group_id"], "resource_type": "agent", "resource_id": agent_id},
        headers=_auth(admin_token),
    ).json()
    client.delete(f"/api/admin/grants/{grant['id']}", headers=_auth(admin_token))

    history = client.get(f"/api/admin/agents/{agent_id}/sharing-history", headers=_auth(admin_token))
    assert history.status_code == 200
    events = history.json()["events"]
    kinds = [(e["kind"], e.get("via")) for e in events]
    assert ("requested", None) in kinds
    assert ("approved", None) in kinds
    assert ("removed", "owner") in kinds
    assert ("removed", "access_page") in kinds
    assert all(e["group"] == "c6-group" for e in events)
    assert next(e for e in events if e["kind"] == "requested")["actor"] == "Owner"

    assert (
        client.get(f"/api/admin/agents/{agent_id}/sharing-history", headers=_auth(env["owner_token"])).status_code
        == 403
    )
    assert client.get("/api/admin/agents/nope/sharing-history", headers=_auth(admin_token)).status_code == 404


def test_admin_unticking_an_owners_waiting_group_declines_it(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _create_agent(client, env["owner_token"])
    client.put(
        f"/api/sharing/agent/{agent_id}", json={"group_ids": [env["group_id"]]}, headers=_auth(env["owner_token"])
    )

    client.put(f"/api/sharing/agent/{agent_id}", json={"group_ids": []}, headers=_auth(admin_token))

    rows = client.get("/api/admin/share-requests", headers=_auth(admin_token)).json()["data"]
    assert [r["status"] for r in rows] == ["rejected"]
    owner_rows = client.get("/api/v1/agents", headers=_auth(env["owner_token"])).json()["data"]
    assert next(r for r in owner_rows if r["id"] == agent_id)["card"]["sharing"]["rejected"] == ["c6-group"]


def test_seen_cutoff_keeps_a_decline_the_owner_was_not_shown(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _create_agent(client, env["owner_token"])
    client.put(
        f"/api/sharing/agent/{agent_id}", json={"group_ids": [env["group_id"]]}, headers=_auth(env["owner_token"])
    )
    request_id = client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token)).json()["data"][0][
        "id"
    ]
    client.patch(f"/api/admin/share-requests/{request_id}", json={"decision": "reject"}, headers=_auth(admin_token))

    too_early = client.post(
        f"/api/sharing/agent/{agent_id}/declines/seen",
        json={"until": "2000-01-01T00:00:00+00:00"},
        headers=_auth(env["owner_token"]),
    )
    assert too_early.json() == {"acknowledged": 0}
    shown = client.get(f"/api/sharing/agent/{agent_id}", headers=_auth(env["owner_token"])).json()["declined"]
    assert len(shown) == 1
    seen = client.post(
        f"/api/sharing/agent/{agent_id}/declines/seen",
        json={"until": shown[0]["decided_at"]},
        headers=_auth(env["owner_token"]),
    )
    assert seen.json() == {"acknowledged": 1}


def test_deleting_a_group_records_its_agent_removals(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _create_agent(client, env["owner_token"])
    client.post(
        "/api/admin/grants",
        json={"group_id": env["group_id"], "resource_type": "agent", "resource_id": agent_id},
        headers=_auth(admin_token),
    )

    assert client.delete(f"/api/admin/groups/{env['group_id']}", headers=_auth(admin_token)).status_code == 204

    events = client.get(f"/api/admin/agents/{agent_id}/sharing-history", headers=_auth(admin_token)).json()["events"]
    assert sorted((e["kind"], e["via"], e["group"]) for e in events) == [
        ("added", "access_page", "a deleted group"),
        ("removed", "group_deleted", "a deleted group"),
    ]


def test_admin_agents_inventory_lists_pending_share_and_approves_in_place(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _create_agent(client, env["owner_token"], name="Inventory Agent")
    client.put(
        f"/api/sharing/agent/{agent_id}", json={"group_ids": [env["group_id"]]}, headers=_auth(env["owner_token"])
    )

    inventory = client.get("/api/admin/agents", headers=_auth(admin_token)).json()
    assert inventory["approvals_enabled"] is True
    assert inventory["pending_total"] == 1
    row = next(r for r in inventory["rows"] if r["id"] == agent_id)
    assert [(p["group"], p["requested_by_email"]) for p in row["pending_shares"]] == [("c6-group", "owner@test.com")]
    # Group size rides along so the Requests page can say how many people a yes
    # reaches: active members, without the owner who already has the agent.
    assert [p["member_count"] for p in row["pending_shares"]] == [1]
    # The list's chips: nothing attached yet, so nothing new and nothing risky.
    pending = row["pending_shares"][0]
    assert (pending["new_count"], pending["total_count"]) == (None, 0)
    assert (pending["acts_as_owner"], pending["can_change_data"]) == (False, False)

    from app.web.admin_signals import _resolve_agent_share_requests

    signal = _resolve_agent_share_requests()
    assert signal is not None and signal.count == 1
    assert signal.href == "/admin/agents/requests"

    approved = client.patch(
        f"/api/admin/share-requests/{row['pending_shares'][0]['request_id']}",
        json={"decision": "approve"},
        headers=_auth(admin_token),
    )
    assert approved.status_code == 200
    after = client.get("/api/admin/agents", headers=_auth(admin_token)).json()
    row_after = next(r for r in after["rows"] if r["id"] == agent_id)
    assert row_after["pending_shares"] == []
    assert [s["group"] for s in row_after["shares"]] == ["c6-group"]
    assert after["pending_total"] == 0
    assert _resolve_agent_share_requests() is None


def test_pending_agent_share_is_listed_and_approve_clears_it(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _create_agent(client, env["owner_token"], name="Hub Agent")
    client.put(
        f"/api/sharing/agent/{agent_id}",
        json={"group_ids": [env["group_id"]]},
        headers=_auth(env["owner_token"]),
    )

    pending = client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token)).json()
    assert pending["total"] == 1
    assert pending["data"][0]["resource_name"] == "Hub Agent"

    request_id = pending["data"][0]["id"]
    approved = client.patch(
        f"/api/admin/share-requests/{request_id}",
        json={"decision": "approve"},
        headers=_auth(admin_token),
    )
    assert approved.status_code == 200

    after = client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token)).json()
    assert after["total"] == 0


# ---------------------------------------------------------------------------
# Admin (or owner-who-is-admin) actor sharing an agent stays instant
# ---------------------------------------------------------------------------


def test_admin_actor_sharing_an_agent_is_instant_no_queue(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    # admin1 owns and shares its own agent here — the admin-actor path,
    # unaffected by the approval gate regardless of ownership.
    agent_id = _create_agent(client, admin_token, name="Admin Agent")

    r = client.put(
        f"/api/sharing/agent/{agent_id}",
        json={"group_ids": [env["group_id"]]},
        headers=_auth(admin_token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["group_ids"] == [env["group_id"]]
    assert r.json()["pending_group_ids"] == []

    runtime = client.get(f"/api/v1/agents/{agent_id}", headers=_auth(env["grantee_token"]))
    assert runtime.status_code == 200

    listed = client.get("/api/admin/share-requests", headers=_auth(admin_token))
    assert listed.json()["total"] == 0


def test_unsharing_an_agent_by_a_non_admin_owner_stays_instant(tmp_path, monkeypatch, pg_engine):
    """Revoking access only narrows reach — never gated, even for a
    non-admin owner. The grant answers the owner's own request, so it is
    the owner's to remove; a group an admin added directly is locked
    (tests/test_agent_admin_added_shares.py)."""
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _create_agent(client, env["owner_token"])

    queued = client.put(
        f"/api/sharing/agent/{agent_id}",
        json={"group_ids": [env["group_id"]]},
        headers=_auth(env["owner_token"]),
    )
    assert queued.status_code == 202, queued.text
    request_id = client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token)).json()["data"][0][
        "id"
    ]
    approved = client.patch(
        f"/api/admin/share-requests/{request_id}", json={"decision": "approve"}, headers=_auth(admin_token)
    )
    assert approved.status_code == 200, approved.text

    # The (non-admin) owner un-shares — instant removal, no queue involved.
    r = client.put(
        f"/api/sharing/agent/{agent_id}",
        json={"group_ids": []},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200
    assert r.json()["group_ids"] == []
    assert r.json()["pending_group_ids"] == []


# ---------------------------------------------------------------------------
# Non-agent shares are unaffected
# ---------------------------------------------------------------------------


def test_non_agent_share_stays_instant_and_unqueued(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()

    from src.repositories import file_corpora_repo

    corpus_id = file_corpora_repo().create(
        name="Owner's folder", slug="owners-folder", description=None, created_by="owner1"
    )

    r = client.put(
        f"/api/sharing/collection/{corpus_id}",
        json={"group_ids": [env["group_id"]]},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200, r.text
    assert r.json()["group_ids"] == [env["group_id"]]
    assert r.json()["pending_group_ids"] == []

    listed = client.get("/api/admin/share-requests", headers=_auth(admin_token))
    assert listed.json()["total"] == 0


# ---------------------------------------------------------------------------
# RBAC on the admin endpoints
# ---------------------------------------------------------------------------


def test_admin_endpoints_403_for_non_admin(tmp_path, monkeypatch, pg_engine):
    client, _admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()

    assert client.get("/api/admin/share-requests", headers=_auth(env["owner_token"])).status_code == 403
    assert (
        client.patch(
            "/api/admin/share-requests/does-not-exist",
            json={"decision": "approve"},
            headers=_auth(env["owner_token"]),
        ).status_code
        == 403
    )
    assert (
        client.patch(
            "/api/admin/share-requests/does-not-exist",
            json={"decision": "reject"},
            headers=_auth(env["owner_token"]),
        ).status_code
        == 403
    )


# ---------------------------------------------------------------------------
# DuckDB-backed instance: the approval QUEUE is unavailable (PG-only), but
# sharing itself must never regress — it falls back to the pre-C6 instant
# grant rather than failing clean with a 501. The 501 stays reserved for the
# genuinely PG-only admin queue surface below, which has no old-behavior
# equivalent to fall back to.
# ---------------------------------------------------------------------------


def test_duckdb_backend_non_admin_agent_share_falls_back_to_instant_grant(tmp_path, monkeypatch, pg_engine):
    """The approval queue doesn't exist on DuckDB (A3 ratchet), so a
    non-admin owner's share must behave exactly as it did before C6 —
    instant grant, not a 501 regression (see CI catch on PR #1710:
    tests/test_v1_builder_parity.py's DuckDB-backend agent-sharing tests
    broke against the first cut of this gate)."""
    client, admin_token = _duckdb_client(tmp_path, monkeypatch, pg_engine)

    from app.auth.jwt import create_access_token
    from src.db import get_system_db
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository
    from src.repositories.users import UserRepository

    conn = get_system_db()
    UserRepository(conn).create(id="owner1", email="owner@test.com", name="Owner")
    UserRepository(conn).create(id="grantee1", email="grantee@test.com", name="Grantee")
    group = UserGroupsRepository(conn).create(name="c6-duckdb-group", created_by="admin1")
    UserGroupMembersRepository(conn).add_member("owner1", group["id"], source="admin", added_by="admin1")
    UserGroupMembersRepository(conn).add_member("grantee1", group["id"], source="admin", added_by="admin1")
    owner_token = create_access_token("owner1", "owner@test.com")
    grantee_token = create_access_token("grantee1", "grantee@test.com")

    agent_id = _create_agent(client, owner_token)

    r = client.put(
        f"/api/sharing/agent/{agent_id}",
        json={"group_ids": [group["id"]]},
        headers=_auth(owner_token),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["group_ids"] == [group["id"]]
    assert body["pending_group_ids"] == []

    # The grant is real and instant — no queue, no admin step, no 501.
    got = client.get(f"/api/sharing/agent/{agent_id}", headers=_auth(owner_token))
    assert got.json()["group_ids"] == [group["id"]]

    runtime = client.get(f"/api/v1/agents/{agent_id}", headers=_auth(grantee_token))
    assert runtime.status_code == 200

    # The (unreachable) admin queue never saw this share.
    queue = client.get("/api/admin/share-requests", headers=_auth(admin_token))
    assert queue.status_code == 501

    rows = client.get("/api/v1/agents", headers=_auth(owner_token)).json()["data"]
    sharing = next(row for row in rows if row["id"] == agent_id)["card"]["sharing"]
    assert sharing == {
        "visibility": "shared",
        "groups": ["c6-duckdb-group"],
        "pending": [],
        "rejected": [],
        "rejected_notes": {},
        "approval_required": False,
    }
    inventory = client.get("/api/admin/agents", headers=_auth(admin_token)).json()
    assert inventory["approvals_enabled"] is False
    assert (
        '<input type="checkbox" data-facet="pending"'
        not in client.get("/admin/agents", headers=_auth(admin_token)).text
    )


def test_duckdb_backend_admin_agent_share_still_works(tmp_path, monkeypatch, pg_engine):
    """The approval gate is scoped to the non-admin-actor case — an admin
    sharing an agent must keep working on DuckDB exactly as before."""
    client, admin_token = _duckdb_client(tmp_path, monkeypatch, pg_engine)

    from src.db import get_system_db
    from src.repositories.user_groups import UserGroupsRepository

    conn = get_system_db()
    group = UserGroupsRepository(conn).create(name="c6-duckdb-admin-group", created_by="admin1")

    agent_id = _create_agent(client, admin_token, name="Admin DuckDB Agent")
    r = client.put(
        f"/api/sharing/agent/{agent_id}",
        json={"group_ids": [group["id"]]},
        headers=_auth(admin_token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["group_ids"] == [group["id"]]


def test_duckdb_backend_share_requests_admin_endpoint_fails_clean_501(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _duckdb_client(tmp_path, monkeypatch, pg_engine)
    r = client.get("/api/admin/share-requests", headers=_auth(admin_token))
    assert r.status_code == 501
    assert r.json()["error"] == "requires_postgres_backend"


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__])


def _inbox(user_id, kind):
    from src.repositories import notifications_inbox_repo

    return [r for r in notifications_inbox_repo().list_for_user(user_id) if r["kind"] == kind]


def _share_and_get_request(client, env, admin_token, agent_id):
    client.put(
        f"/api/sharing/agent/{agent_id}", json={"group_ids": [env["group_id"]]}, headers=_auth(env["owner_token"])
    )
    return client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token)).json()["data"][0]["id"]


def test_queued_request_sends_no_per_request_admin_notification(tmp_path, monkeypatch, pg_engine):
    # Admins find waiting requests on /admin/agents/requests (and the overview card);
    # a notification per request would duplicate that queue.
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _create_agent(client, env["owner_token"], name="Monthly close checker")
    _share_and_get_request(client, env, admin_token, agent_id)

    assert _inbox("admin1", "agent_share_request") == []


def test_a_decline_lands_in_the_owners_needs_you_once_per_agent_with_the_reason(tmp_path, monkeypatch, pg_engine):
    from app.notifications import needs_you

    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _create_agent(client, env["owner_token"], name="Monthly close checker")
    request_id = _share_and_get_request(client, env, admin_token, agent_id)

    client.patch(
        f"/api/admin/share-requests/{request_id}",
        json={"decision": "reject", "note": "Finance data stays with finance"},
        headers=_auth(admin_token),
    )
    assert _inbox("owner1", "agent_share_decision") == []
    [item] = _inbox("owner1", "agent_share_declined")
    assert needs_you(item)
    assert item["title"] == "Monthly close checker"
    assert item["body"].startswith("Share with c6-group declined · ")
    assert item["body"].endswith(" · \u201cFinance data stays with finance\u201d")
    assert item["url"] == f"/agents?open={agent_id}&share=1"
    assert item["event_key"] == f"agent_share_declined:{agent_id}"


def test_an_unchanged_declines_item_is_not_announced_again(tmp_path, monkeypatch, pg_engine):
    from src.repositories import notifications_inbox_repo

    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _create_agent(client, env["owner_token"], name="Monthly close checker")
    request_id = _share_and_get_request(client, env, admin_token, agent_id)
    client.patch(f"/api/admin/share-requests/{request_id}", json={"decision": "reject"}, headers=_auth(admin_token))
    [item] = _inbox("owner1", "agent_share_declined")
    notifications_inbox_repo().mark_read("owner1", item["id"])

    from app.services.agent_share_notify import sync_owner_declines

    sync_owner_declines(agent_id)
    [again] = _inbox("owner1", "agent_share_declined")
    assert again["read_at"] is not None


def test_the_declines_item_counts_groups_and_clears_on_dismiss_or_asking_again(tmp_path, monkeypatch, pg_engine):
    from app.notifications import needs_you
    from src.repositories import user_group_members_repo, user_groups_repo

    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    other = user_groups_repo().create(name="c6-other", created_by="admin1")
    user_group_members_repo().add_member("owner1", other["id"], source="admin", added_by="admin1")
    agent_id = _create_agent(client, env["owner_token"], name="Monthly close checker")
    client.put(
        f"/api/sharing/agent/{agent_id}",
        json={"group_ids": [env["group_id"], other["id"]]},
        headers=_auth(env["owner_token"]),
    )
    for req in client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token)).json()["data"]:
        client.patch(f"/api/admin/share-requests/{req['id']}", json={"decision": "reject"}, headers=_auth(admin_token))

    [item] = _inbox("owner1", "agent_share_declined")
    assert item["body"] == "Share with 2 groups declined · c6-group, c6-other"
    assert needs_you(item)

    client.post(
        f"/api/sharing/agent/{agent_id}/declines/seen",
        json={"group_id": other["id"]},
        headers=_auth(env["owner_token"]),
    )
    [item] = _inbox("owner1", "agent_share_declined")
    assert item["body"].startswith("Share with c6-group declined · ")
    assert needs_you(item)

    client.put(
        f"/api/sharing/agent/{agent_id}", json={"group_ids": [env["group_id"]]}, headers=_auth(env["owner_token"])
    )
    [item] = _inbox("owner1", "agent_share_declined")
    assert not needs_you(item)

    [req] = client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token)).json()["data"]
    client.patch(f"/api/admin/share-requests/{req['id']}", json={"decision": "reject"}, headers=_auth(admin_token))
    [item] = _inbox("owner1", "agent_share_declined")
    assert needs_you(item)


def test_approval_via_access_page_and_admin_unticking_notify_the_owner(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    from src.repositories import user_groups_repo

    other = user_groups_repo().create(name="c6-other", created_by="admin1")
    from src.repositories import user_group_members_repo

    user_group_members_repo().add_member("owner1", other["id"], source="admin", added_by="admin1")
    agent_id = _create_agent(client, env["owner_token"], name="Monthly close checker")
    client.put(
        f"/api/sharing/agent/{agent_id}",
        json={"group_ids": [env["group_id"], other["id"]]},
        headers=_auth(env["owner_token"]),
    )
    client.post(
        "/api/admin/grants",
        json={"group_id": env["group_id"], "resource_type": "agent", "resource_id": agent_id},
        headers=_auth(admin_token),
    )
    client.put(f"/api/sharing/agent/{agent_id}", json={"group_ids": [env["group_id"]]}, headers=_auth(admin_token))

    [approved] = _inbox("owner1", "agent_share_decision")
    assert (approved["title"], approved["body"]) == ("Monthly close checker", "Shared with c6-group")
    [declined] = _inbox("owner1", "agent_share_declined")
    assert declined["title"] == "Monthly close checker"
    assert declined["body"].startswith("Share with c6-other declined · ")


def test_owner_is_told_when_an_admin_adds_or_removes_a_group_on_access(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _create_agent(client, env["owner_token"], name="Monthly close checker")
    grant = client.post(
        "/api/admin/grants",
        json={"group_id": env["group_id"], "resource_type": "agent", "resource_id": agent_id},
        headers=_auth(admin_token),
    ).json()
    client.delete(f"/api/admin/grants/{grant['id']}", headers=_auth(admin_token))

    items = _inbox("owner1", "agent_share_changed")
    assert {i["title"] for i in items} == {"Monthly close checker"}
    bodies = sorted(i["body"] for i in items)
    assert bodies[0].startswith("Removed from c6-group · ")
    assert bodies[1].startswith("Shared with c6-group · ")
    assert not any("@" in body for body in bodies)
    assert all(i["url"] == f"/agents?open={agent_id}" for i in items)
    # The owner's own changes never notify the owner.
    client.put(f"/api/sharing/agent/{agent_id}", json={"group_ids": []}, headers=_auth(env["owner_token"]))
    assert len(_inbox("owner1", "agent_share_changed")) == 2


def test_decline_stays_until_asked_again_and_dismisses_per_group(tmp_path, monkeypatch, pg_engine):
    from src.repositories import share_requests_repo, user_group_members_repo, user_groups_repo

    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    other = user_groups_repo().create(name="c6-other", created_by="admin1")
    user_group_members_repo().add_member("owner1", other["id"], source="admin", added_by="admin1")
    agent_id = _create_agent(client, env["owner_token"])
    client.put(
        f"/api/sharing/agent/{agent_id}",
        json={"group_ids": [env["group_id"], other["id"]]},
        headers=_auth(env["owner_token"]),
    )
    for r in client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token)).json()["data"]:
        client.patch(f"/api/admin/share-requests/{r['id']}", json={"decision": "reject"}, headers=_auth(admin_token))
    # Age the declines far past the old 14-day window: they must still show.
    import sqlalchemy as sa

    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE share_requests SET decided_at = decided_at - interval '90 days'"))

    def declined():
        state = client.get(f"/api/sharing/agent/{agent_id}", headers=_auth(env["owner_token"])).json()
        return sorted(d["group_id"] for d in state["declined"])

    assert declined() == sorted([env["group_id"], other["id"]])
    seen = client.post(
        f"/api/sharing/agent/{agent_id}/declines/seen",
        json={"group_id": other["id"]},
        headers=_auth(env["owner_token"]),
    )
    assert seen.json() == {"acknowledged": 1}
    assert declined() == [env["group_id"]]
    # Asking again for the remaining group supersedes its decline.
    client.put(
        f"/api/sharing/agent/{agent_id}", json={"group_ids": [env["group_id"]]}, headers=_auth(env["owner_token"])
    )
    assert declined() == []
    assert share_requests_repo().get_pending("agent", agent_id, env["group_id"]) is not None


def test_direct_and_access_grants_record_added_history_events(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _create_agent(client, admin_token, name="Admin agent")
    client.put(f"/api/sharing/agent/{agent_id}", json={"group_ids": [env["group_id"]]}, headers=_auth(admin_token))
    client.put(f"/api/sharing/agent/{agent_id}", json={"group_ids": []}, headers=_auth(admin_token))
    client.post(
        "/api/admin/grants",
        json={"group_id": env["group_id"], "resource_type": "agent", "resource_id": agent_id},
        headers=_auth(admin_token),
    )

    events = client.get(f"/api/admin/agents/{agent_id}/sharing-history", headers=_auth(admin_token)).json()["events"]
    assert sorted((e["kind"], e["via"]) for e in events) == [
        ("added", "access_page"),
        ("added", "admin"),
        ("removed", "admin"),
    ]


def test_inventory_names_attachments_and_resolves_granted_by_like_history(
    tmp_path, monkeypatch, pg_engine, chat_setup_off
):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _create_agent(client, env["owner_token"])
    client.post(
        "/api/admin/grants",
        json={"group_id": env["group_id"], "resource_type": "agent", "resource_id": agent_id},
        headers=_auth(admin_token),
    )
    inventory = client.get("/api/admin/agents", headers=_auth(admin_token)).json()
    row = next(r for r in inventory["rows"] if r["id"] == agent_id)
    history = client.get(f"/api/admin/agents/{agent_id}/sharing-history", headers=_auth(admin_token)).json()["events"]
    assert row["shares"][0]["granted_by"] == history[0]["actor"]
    assert row["reach"]["knowledge_names"] == [] and row["reach"]["plugin_names"] == []

    saved = client.put(
        f"/api/v1/agents/{agent_id}", json={"plugins": ["market/ticketing"]}, headers=_auth(env["owner_token"])
    )
    assert saved.status_code == 200, saved.text
    row = next(
        r for r in client.get("/api/admin/agents", headers=_auth(admin_token)).json()["rows"] if r["id"] == agent_id
    )
    assert row["reach"]["plugin_names"] == ["ticketing"]


def test_owner_single_agent_get_and_put_keep_the_sharing_summary(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _create_agent(client, env["owner_token"])
    client.put(
        f"/api/sharing/agent/{agent_id}", json={"group_ids": [env["group_id"]]}, headers=_auth(env["owner_token"])
    )
    got = client.get(f"/api/v1/agents/{agent_id}", headers=_auth(env["owner_token"])).json()
    assert got["card"]["sharing"]["pending"] == ["c6-group"]
    saved = client.put(f"/api/v1/agents/{agent_id}", json={"role": "Closer"}, headers=_auth(env["owner_token"])).json()
    assert saved["card"]["sharing"]["pending"] == ["c6-group"]
    grantee = client.get(f"/api/v1/agents/{agent_id}", headers=_auth(admin_token)).json()
    assert grantee["card"].get("sharing", {}) is not None


def test_access_page_grant_does_not_approve_a_stale_request(tmp_path, monkeypatch, pg_engine):
    from src.repositories import user_group_members_repo

    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _queue_request(client, env, env["group_id"])
    user_group_members_repo().remove_member("owner1", env["group_id"])

    granted = client.post(
        "/api/admin/grants",
        json={"group_id": env["group_id"], "resource_type": "agent", "resource_id": agent_id},
        headers=_auth(admin_token),
    )
    assert granted.status_code in (200, 201), granted.text

    history = client.get(
        f"/api/admin/share-requests?resource_type=agent&resource_id={agent_id}", headers=_auth(admin_token)
    ).json()["data"]
    assert [h["status"] for h in history] == ["rejected"]
    assert "approved" not in [h["status"] for h in history]
    [item] = _inbox("owner1", "agent_share_declined")
    assert item["event_key"] == f"agent_share_declined:{agent_id}"


def test_access_page_grant_stands_when_the_request_cannot_be_closed(tmp_path, monkeypatch, pg_engine):
    from src.repositories import resource_grants_repo

    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _queue_request(client, env, env["group_id"])

    def _boom(*_a, **_k):
        raise RuntimeError("db down")

    monkeypatch.setattr("app.api.share_requests_admin._stale_reason", _boom)
    recorded = []
    monkeypatch.setattr("app.api.access.record_agent_share_added", lambda *a, **k: recorded.append(a), raising=False)
    granted = client.post(
        "/api/admin/grants",
        json={"group_id": env["group_id"], "resource_type": "agent", "resource_id": agent_id},
        headers=_auth(admin_token),
    )
    assert granted.status_code in (200, 201), granted.text
    assert [g for g in resource_grants_repo().list_all(resource_type="agent") if g["resource_id"] == agent_id]
    assert recorded == [(agent_id, env["group_id"])]


def _granted_with_request_still_pending(client, env, admin_token):
    from src.repositories import resource_grants_repo

    agent_id = _queue_request(client, env, env["group_id"])
    resource_grants_repo().ensure_grant(env["group_id"], "agent", agent_id, assigned_by="admin1", source="access_page")
    inventory = client.get("/api/admin/agents", headers=_auth(admin_token)).json()
    row = next(r for r in inventory["rows"] if r["id"] == agent_id)
    assert len(row["pending_shares"]) == 1
    return agent_id, row["pending_shares"][0]["request_id"]


def test_a_waiting_request_whose_group_already_holds_the_grant_can_be_approved(tmp_path, monkeypatch, pg_engine):
    from src.repositories import resource_grants_repo

    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id, request_id = _granted_with_request_still_pending(client, env, admin_token)

    assert _approve(client, admin_token, request_id).status_code == 200
    grants = [g for g in resource_grants_repo().list_all(resource_type="agent") if g["resource_id"] == agent_id]
    assert len(grants) == 1
    pending = client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token)).json()
    assert pending["data"] == []


def test_a_waiting_request_whose_group_already_holds_the_grant_can_be_declined(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    _agent_id, request_id = _granted_with_request_still_pending(client, env, admin_token)

    rej = client.patch(
        f"/api/admin/share-requests/{request_id}", json={"decision": "reject"}, headers=_auth(admin_token)
    )
    assert rej.status_code == 200


def test_inventory_lists_every_pending_request_beyond_one_page(tmp_path, monkeypatch, pg_engine):
    import app.services.admin_agents_inventory as inv

    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _queue_request(client, env, env["group_id"])
    other_id = _queue_request(client, env, env["group_id"])
    monkeypatch.setattr(inv, "_PENDING_PAGE", 1)
    inventory = client.get("/api/admin/agents", headers=_auth(admin_token)).json()
    listed = {s["request_id"] for r in inventory["rows"] for s in r["pending_shares"]}
    assert len(listed) == 2 == inventory["pending_total"]
    assert {agent_id, other_id} == {r["id"] for r in inventory["rows"] if r["pending_shares"]}


def test_an_approved_request_credits_the_owner_until_an_admin_regrants_later(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _create_agent(client, env["owner_token"], name="Monthly close checker")
    _share_and_get_request(client, env, admin_token, agent_id)
    granted = client.post(
        "/api/admin/grants",
        json={"group_id": env["group_id"], "resource_type": "agent", "resource_id": agent_id},
        headers=_auth(admin_token),
    )
    assert granted.status_code in (200, 201), granted.text

    row = client.get(f"/api/v1/agents/{agent_id}", headers=_auth(env["grantee_token"])).json()
    [via] = row["card"]["ownership"]["via_groups"]
    assert via["added_by"] is None

    import sqlalchemy as sa

    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE share_requests SET decided_at = decided_at - interval '1 day' WHERE resource_id = :a"),
            {"a": agent_id},
        )
    client.delete(f"/api/admin/grants/{granted.json()['id']}", headers=_auth(admin_token))
    client.post(
        "/api/admin/grants",
        json={"group_id": env["group_id"], "resource_type": "agent", "resource_id": agent_id},
        headers=_auth(admin_token),
    )
    row = client.get(f"/api/v1/agents/{agent_id}", headers=_auth(env["grantee_token"])).json()
    [via] = row["card"]["ownership"]["via_groups"]
    assert via["added_by"] is not None


def test_admin_saving_a_legacy_draft_leaves_its_waiting_request_pending(tmp_path, monkeypatch, pg_engine):
    from src.repositories import agents_repo

    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _create_agent(client, env["owner_token"])
    queued = client.put(
        f"/api/sharing/agent/{agent_id}",
        json={"group_ids": [env["group_id"]]},
        headers=_auth(env["owner_token"]),
    )
    assert queued.status_code == 202, queued.text
    agents_repo().update(agent_id, status="draft")

    r = client.put(
        f"/api/sharing/agent/{agent_id}",
        json={"group_ids": [env["group_id"]]},
        headers=_auth(admin_token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["group_ids"] == []
    assert r.json()["pending_group_ids"] == [env["group_id"]]


def test_approving_everyone_for_an_agent_closes_its_group_requests(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    agent_id = _create_agent(client, env["owner_token"])
    r = client.put(
        f"/api/sharing/agent/{agent_id}",
        json={"group_ids": [env["group_id"], "everyone"]},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 202, r.text
    rows = client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token)).json()["data"]
    everyone = next(row for row in rows if row["is_everyone"])

    assert _approve(client, admin_token, everyone["id"]).status_code == 200

    assert client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token)).json()["data"] == []
    state = client.get(f"/api/sharing/agent/{agent_id}", headers=_auth(env["owner_token"])).json()
    assert state["pending_group_ids"] == [] and state["group_ids"] == ["everyone"]

    from app.services.admin_agents_inventory import build_share_history
    from app.services.admin_queue_notify import _OUTCOMES, outcome_text
    from src.repositories import admin_queue_items_repo

    [closed] = [e for e in build_share_history(agent_id)["events"] if e["kind"] == "withdrawn"]
    assert closed["via"] == "covered_by_everyone"
    assert not closed.get("actor")
    group_request = next(row for row in rows if not row["is_everyone"])
    state = admin_queue_items_repo().states("agent_share_requests", [group_request["id"]])[group_request["id"]]
    assert state["state"] == "covered"
    assert outcome_text("agent_share_requests", state) == _OUTCOMES["agent_share_requests"]["covered"](None)


def test_search_narrows_the_queue_without_reaching_decided_requests(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    weather = _create_agent(client, env["owner_token"], name="Počasí Praha")
    client.put(f"/api/sharing/agent/{weather}", json={"group_ids": [env["group_id"]]}, headers=_auth(env["owner_token"]))
    decided = _queue_request(client, env, env["group_id"])
    rows = client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token)).json()["data"]
    decided_id = next(r["id"] for r in rows if r["resource_id"] == decided)
    client.patch(f"/api/admin/share-requests/{decided_id}", json={"decision": "reject"}, headers=_auth(admin_token))

    def searched(q: str) -> list[str]:
        r = client.get("/api/admin/share-requests", params={"status": "pending", "q": q}, headers=_auth(admin_token))
        assert r.status_code == 200, r.text
        return [row["resource_id"] for row in r.json()["data"]]

    assert searched("praha POCASI") == [weather]
    assert searched("owner@test.com") == [weather]
    assert searched("my agent") == []
    outsider = _make_outsider()
    assert client.get("/api/admin/share-requests", params={"q": "praha"}, headers=_auth(outsider)).status_code == 403

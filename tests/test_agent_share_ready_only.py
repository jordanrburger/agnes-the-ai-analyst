from __future__ import annotations

from tests.test_web_library_sharing import _auth, _create_agent, _group_with_member


def _share(seeded_app, agent_id: str, group_ids: list[str]):
    return seeded_app["client"].put(
        f"/api/sharing/agent/{agent_id}",
        json={"group_ids": group_ids},
        headers=_auth(seeded_app["admin_token"]),
    )


def test_a_draft_cannot_be_shared_until_it_is_ready(seeded_app):
    draft = _create_agent(seeded_app, seeded_app["admin_token"], name="Half Built", status="draft")
    gid = _group_with_member("analyst1", "ready-only-grp")

    refused = _share(seeded_app, draft["id"], [gid])
    assert refused.status_code == 409
    assert refused.json()["detail"] == "agent_not_ready"

    ready = seeded_app["client"].put(
        f"/api/v1/agents/{draft['id']}",
        json={"status": "ready", "role": "Answers revenue questions"},
        headers=_auth(seeded_app["admin_token"]),
    )
    assert ready.status_code == 200, ready.text
    assert _share(seeded_app, draft["id"], [gid]).status_code == 200


def test_a_draft_already_shared_can_still_be_unshared(seeded_app):
    from src.repositories import resource_grants_repo

    draft = _create_agent(seeded_app, seeded_app["admin_token"], name="Old Draft", status="draft")
    gid = _group_with_member("analyst1", "ready-only-legacy-grp")
    resource_grants_repo().ensure_grant(gid, "agent", draft["id"], assigned_by="test")

    removed = _share(seeded_app, draft["id"], [])
    assert removed.status_code == 200, removed.text
    assert removed.json()["group_ids"] == []


def test_ready_needs_a_role_and_a_shared_agent_stays_ready(seeded_app):
    c = seeded_app["client"]
    token = _auth(seeded_app["admin_token"])
    draft = _create_agent(seeded_app, seeded_app["admin_token"], name="No Role Yet", status="draft")

    no_role = c.put(f"/api/v1/agents/{draft['id']}", json={"status": "ready"}, headers=token)
    assert no_role.status_code == 400
    assert no_role.json()["detail"]["code"] == "agent_not_ready_to_publish"

    shared = _create_agent(seeded_app, seeded_app["admin_token"], name="Team Ready", role="Answers pipeline questions")
    gid = _group_with_member("analyst1", "ready-only-back-grp")
    assert _share(seeded_app, shared["id"], [gid]).status_code == 200
    back = c.put(f"/api/v1/agents/{shared['id']}", json={"status": "draft"}, headers=token)
    assert back.status_code == 409
    assert back.json()["detail"]["code"] == "agent_is_shared"

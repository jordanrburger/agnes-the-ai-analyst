from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _register_table(table_id: str) -> None:
    from src.repositories import table_registry_repo

    table_registry_repo().register(
        id=table_id,
        name=table_id,
        description=table_id,
        source_type="keboola",
        query_mode="materialized",
    )


def _grant_chat(seeded_app, *, users: list[str]) -> None:
    import uuid

    from src.db import get_system_db
    from src.repositories.user_group_members import UserGroupMembersRepository

    conn = get_system_db()
    try:
        gid = conn.execute("SELECT id FROM user_groups WHERE name = 'Everyone'").fetchone()[0]
        members = UserGroupMembersRepository(conn)
        for u in users:
            try:
                members.add_member(u, gid, source="test")
            except Exception:
                pass
        conn.execute(
            "INSERT INTO resource_grants(id, group_id, resource_type, resource_id, "
            "requirement, assigned_at, assigned_by) "
            "VALUES (?, ?, 'chat', 'chat', 'available', CURRENT_TIMESTAMP, 'test')",
            [str(uuid.uuid4()), gid],
        )
    finally:
        conn.close()


def test_admin_gets_the_admin_starters(seeded_app):
    _register_table("sugg_ep_admin")
    c = seeded_app["client"]
    resp = c.get("/api/chat/suggestions", headers=_auth(seeded_app["admin_token"]))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert [i["id"] for i in body["items"]] == [
        "admin-who-sees-what",
        "admin-unreachable",
        "admin-definitions",
        "admin-try-as-analyst",
    ]
    for item in body["items"]:
        assert set(item) == {"id", "label", "icon", "description", "action", "sources"}


def test_member_with_no_reachable_tables_gets_the_zero_set(seeded_app):
    _grant_chat(seeded_app, users=["analyst1"])
    c = seeded_app["client"]
    resp = c.get("/api/chat/suggestions", headers=_auth(seeded_app["analyst_token"]))
    assert resp.status_code == 200, resp.text
    assert [i["id"] for i in resp.json()["items"]] == ["zero-what-is-here", "zero-get-access"]


def test_requires_chat_access(seeded_app):
    c = seeded_app["client"]
    resp = c.get("/api/chat/suggestions", headers=_auth(seeded_app["analyst_token"]))
    assert resp.status_code == 403


def test_landing_reports_the_member_empty_state_and_the_plain_chat_block(seeded_app):
    _grant_chat(seeded_app, users=["analyst1"])
    c = seeded_app["client"]
    resp = c.get("/api/chat/landing", headers=_auth(seeded_app["analyst_token"]))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["admin_notice"] is None
    assert body["home_no_reach"] is True
    assert body["chat_capabilities"]["is_admin"] is False
    assert "__default__" in body["chat_agent_reach"]

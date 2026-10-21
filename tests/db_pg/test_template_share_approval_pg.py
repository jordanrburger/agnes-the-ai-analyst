from __future__ import annotations

import io
import zipfile

import pytest

from tests.db_pg.test_agent_share_approval_pg import _auth, _inbox, _make_owner_and_group, _pg_client

_DESC = (
    "Checks the month-end close for unreconciled accounts, missing entries and unusual balances "
    "before the books are final."
)
_BODY = (
    "You check the month-end close.\n\nHow to work:\n"
    "1. Confirm the month and the entities in scope before you query anything.\n"
    "2. List accounts where the ledger and the supporting balance do not match.\n"
    "3. Look for recurring entries that posted in earlier months but not this one.\n"
    "4. Flag balances that moved far more than their recent history.\n"
    "Cite the table and query behind every number and mark gaps as missing."
)


def _template(client, token: str, name: str = "Month-end close check") -> str:
    agent = client.post(
        "/api/v1/agents",
        json={"name": name, "description": _DESC, "instructions": _BODY, "role": "Close reviewer"},
        headers=_auth(token),
    )
    assert agent.status_code == 201, agent.text
    saved = client.post(f"/api/v1/agents/{agent.json()['id']}/template", json={}, headers=_auth(token))
    assert saved.status_code == 201, saved.text
    return saved.json()["id"]


def _sections(client, token: str) -> dict[str, list[dict]]:
    r = client.get("/api/v1/agent-templates", headers=_auth(token))
    assert r.status_code == 200, r.text
    return {s["key"]: s["templates"] for s in r.json()["sections"]}


def _pending(client, admin_token: str) -> list[dict]:
    r = client.get("/api/admin/share-requests?status=pending", headers=_auth(admin_token))
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _inline_threads(monkeypatch):
    from tests.db_pg.test_agent_share_approval_pg import _InlineThread

    import types

    monkeypatch.setattr("app.services.agent_share_notify.threading", types.SimpleNamespace(Thread=_InlineThread))


def test_sharing_a_template_waits_for_an_admin_like_an_agent(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group(group_name="Sales Ops")
    template_id = _template(client, env["owner_token"])

    r = client.put(
        f"/api/sharing/store_entity/{template_id}",
        json={"group_ids": [env["group_id"]]},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 202, r.text
    assert r.json()["group_ids"] == []
    assert r.json()["pending_group_ids"] == [env["group_id"]]

    own = next(t for t in _sections(client, env["owner_token"])["mine"] if t["id"] == template_id)
    assert own["access"] == "in_review"
    assert own["waiting_for"] == ["Sales Ops"]
    assert template_id not in {t["id"] for t in _sections(client, env["grantee_token"])["team"]}
    assert client.get(f"/api/v1/agent-templates/{template_id}", headers=_auth(env["grantee_token"])).status_code == 404

    [request] = _pending(client, admin_token)
    assert request["resource_type"] == "store_entity"
    assert request["resource_kind"] == "template"
    assert request["resource_name"] == "Month-end close check"
    assert request["resource_description"] == _DESC

    from src.repositories import store_submissions_repo

    latest = store_submissions_repo().latest_for_entity(template_id)
    assert latest is None or latest["status"] not in ("pending_llm", "pending_inline")


def test_approving_a_template_share_reaches_the_group_and_tells_them(tmp_path, monkeypatch, pg_engine):
    _inline_threads(monkeypatch)
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group(group_name="Sales Ops")
    template_id = _template(client, env["owner_token"])
    client.put(
        f"/api/sharing/store_entity/{template_id}",
        json={"group_ids": [env["group_id"]]},
        headers=_auth(env["owner_token"]),
    )
    [request] = _pending(client, admin_token)

    r = client.patch(
        f"/api/admin/share-requests/{request['id']}", json={"decision": "approve"}, headers=_auth(admin_token)
    )
    assert r.status_code == 200, r.text

    team = _sections(client, env["grantee_token"])["team"]
    assert template_id in {t["id"] for t in team}
    detail = client.get(f"/api/v1/agent-templates/{template_id}", headers=_auth(env["grantee_token"]))
    assert detail.status_code == 200 and detail.json()["section"] == "team"
    assert detail.json()["shared_with"] == [] and detail.json()["access"] == "groups"
    own = next(t for t in _sections(client, env["owner_token"])["mine"] if t["id"] == template_id)
    assert own["access"] == "groups" and own["shared_with"] == ["Sales Ops"] and own["waiting_for"] == []

    [notice] = _inbox("grantee1", "template_shared_with_you")
    assert notice["title"] == "Month-end close check"
    assert notice["body"] == "Owner shared the template Month-end close check with Sales Ops"
    assert notice["url"] == f"/agents?view=templates&tpl={template_id}"
    [decision] = _inbox("owner1", "template_share_decision")
    assert decision["body"] == "Shared with Sales Ops"


def test_a_declined_template_share_comes_back_with_the_reason(tmp_path, monkeypatch, pg_engine):
    from app.notifications import needs_you

    _inline_threads(monkeypatch)
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group(group_name="Sales Ops")
    template_id = _template(client, env["owner_token"])
    client.put(
        f"/api/sharing/store_entity/{template_id}",
        json={"group_ids": [env["group_id"]]},
        headers=_auth(env["owner_token"]),
    )
    [request] = _pending(client, admin_token)
    client.patch(
        f"/api/admin/share-requests/{request['id']}",
        json={"decision": "reject", "note": "Finance only"},
        headers=_auth(admin_token),
    )

    state = client.get(f"/api/sharing/store_entity/{template_id}", headers=_auth(env["owner_token"])).json()
    assert state["group_ids"] == [] and state["pending_group_ids"] == []
    assert [d["note"] for d in state["declined"]] == ["Finance only"]
    own = next(t for t in _sections(client, env["owner_token"])["mine"] if t["id"] == template_id)
    assert own["access"] == "private" and own["declined_for"] == ["Sales Ops"]
    assert template_id not in {t["id"] for t in _sections(client, env["grantee_token"])["team"]}
    [item] = _inbox("owner1", "template_share_declined")
    assert needs_you(item)
    assert item["body"].endswith("“Finance only”")

    seen = client.post(
        f"/api/sharing/store_entity/{template_id}/declines/seen", json={}, headers=_auth(env["owner_token"])
    )
    assert seen.json()["acknowledged"] == 1
    assert (
        next(t for t in _sections(client, env["owner_token"])["mine"] if t["id"] == template_id)["declined_for"] == []
    )


def test_everyone_for_a_template_also_waits_and_store_access_takes_the_same_path(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    template_id = _template(client, env["owner_token"])

    r = client.put(f"/api/store/entities/{template_id}", data={"access": "everyone"}, headers=_auth(env["owner_token"]))
    assert r.status_code == 200, r.text
    state = client.get(f"/api/sharing/store_entity/{template_id}", headers=_auth(env["owner_token"])).json()
    assert state["pending_group_ids"] == ["everyone"]
    assert state["group_ids"] == []
    [request] = _pending(client, admin_token)
    assert request["resource_kind"] == "template"

    from src.repositories import store_entities_repo

    assert store_entities_repo().get(template_id)["visibility_status"] == "hidden"
    client.patch(f"/api/admin/share-requests/{request['id']}", json={"decision": "approve"}, headers=_auth(admin_token))
    outsider_view = _sections(client, env["grantee_token"])["team"]
    assert template_id in {t["id"] for t in outsider_view}


def test_deleting_a_template_withdraws_its_waiting_shares(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    template_id = _template(client, env["owner_token"])
    client.put(
        f"/api/sharing/store_entity/{template_id}",
        json={"group_ids": [env["group_id"]]},
        headers=_auth(env["owner_token"]),
    )
    assert len(_pending(client, admin_token)) == 1
    assert client.delete(f"/api/v1/agent-templates/{template_id}", headers=_auth(env["owner_token"])).status_code == 204
    assert _pending(client, admin_token) == []


def test_admin_queue_counts_template_requests(tmp_path, monkeypatch, pg_engine):
    client, _admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    template_id = _template(client, env["owner_token"])
    client.put(
        f"/api/sharing/store_entity/{template_id}",
        json={"group_ids": [env["group_id"]]},
        headers=_auth(env["owner_token"]),
    )
    from app.web.admin_signals import _resolve_agent_share_requests
    from src.repositories import admin_queue_items_repo

    signal = _resolve_agent_share_requests()
    assert signal is not None and signal.count == 1
    rows = admin_queue_items_repo().waiting_items("agent_share_requests", limit=10, exclude_ids=[])
    assert [r["resource_type"] for r in rows] == ["store_entity"]


def test_sharing_a_skill_stays_instant(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()
    md = f"---\nname: close-notes\ndescription: {_DESC}\n---\n\n{_BODY}\n"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("close-notes/SKILL.md", md)
    created = client.post(
        "/api/store/entities",
        files={"file": ("s.zip", buf.getvalue(), "application/zip")},
        data={"type": "skill", "description": _DESC, "access": "private"},
        headers=_auth(env["owner_token"]),
    )
    assert created.status_code == 201, created.text
    skill_id = created.json()["id"]
    r = client.put(
        f"/api/sharing/store_entity/{skill_id}",
        json={"group_ids": [env["group_id"]]},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200, r.text
    assert r.json()["group_ids"] == [env["group_id"]]
    assert _pending(client, admin_token) == []


def _agent_md(name: str) -> str:
    return f"---\nname: {name}\ndescription: {_DESC}\n---\n\n{_BODY}\n"


def _publish_from_markdown(client, token: str, name: str):
    return client.post(
        "/api/store/entities/from-markdown",
        json={"type": "agent", "name": name, "skill_md": _agent_md(name), "description": _DESC},
        headers=_auth(token),
    )


def _publish_upload(client, token: str, name: str):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(f"{name}.md", _agent_md(name))
    return client.post(
        "/api/store/entities",
        files={"file": ("a.zip", buf.getvalue(), "application/zip")},
        data={"type": "agent", "description": _DESC},
        headers=_auth(token),
    )


@pytest.mark.parametrize("publish", [_publish_from_markdown, _publish_upload])
def test_a_template_published_through_the_store_waits_for_an_admin(tmp_path, monkeypatch, pg_engine, publish):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group()

    created = publish(client, env["owner_token"], "close-checker")
    assert created.status_code == 201, created.text
    template_id = created.json()["id"]
    state = client.get(f"/api/sharing/store_entity/{template_id}", headers=_auth(env["owner_token"])).json()
    assert state["group_ids"] == [] and state["pending_group_ids"] == ["everyone"]
    assert template_id not in {t["id"] for t in _sections(client, env["grantee_token"])["team"]}

    admin_created = publish(client, admin_token, "admin-close-checker")
    assert admin_created.status_code == 201, admin_created.text
    admin_state = client.get(f"/api/sharing/store_entity/{admin_created.json()['id']}", headers=_auth(admin_token))
    assert admin_state.json()["group_ids"] == ["everyone"]
    assert [r["resource_id"] for r in _pending(client, admin_token)] == [template_id]


def test_approving_a_template_share_releases_the_store_review(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    monkeypatch.setattr("app.instance_config.get_guardrails_enabled", lambda: True)
    monkeypatch.setattr("app.instance_config.get_guardrails_llm_provider_ready", lambda: False)
    monkeypatch.setattr("app.api.store.get_guardrails_enabled", lambda: True)
    monkeypatch.setattr("app.api.store.get_guardrails_llm_provider_ready", lambda: False)
    env = _make_owner_and_group()
    template_id = _template(client, env["owner_token"])
    client.put(
        f"/api/sharing/store_entity/{template_id}",
        json={"group_ids": [env["group_id"]]},
        headers=_auth(env["owner_token"]),
    )
    from src.repositories import store_submissions_repo

    assert store_submissions_repo().latest_for_entity(template_id)["status"] == "unpublished"
    [request] = _pending(client, admin_token)
    client.patch(f"/api/admin/share-requests/{request['id']}", json={"decision": "approve"}, headers=_auth(admin_token))
    assert store_submissions_repo().latest_for_entity(template_id)["status"] == "pending_llm"


def _ask_for(client, env, template_id: str, group_ids: list[str]):
    r = client.put(
        f"/api/sharing/store_entity/{template_id}",
        json={"group_ids": group_ids},
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code in (200, 202), r.text
    return r


def _assert_nothing_waits(client, env, admin_token: str, template_id: str) -> None:
    from app.web.admin_signals import _resolve_agent_share_requests
    from src.repositories import admin_queue_items_repo

    assert _pending(client, admin_token) == []
    assert _resolve_agent_share_requests() is None
    assert admin_queue_items_repo().waiting_items("agent_share_requests", limit=10, exclude_ids=[]) == []
    state = client.get(f"/api/sharing/store_entity/{template_id}", headers=_auth(env["owner_token"])).json()
    assert state["pending_group_ids"] == []
    assert "everyone" in state["group_ids"]
    own = next(t for t in _sections(client, env["owner_token"])["mine"] if t["id"] == template_id)
    assert own["waiting_for"] == [] and own["declined_for"] == []


def test_approving_everyone_closes_the_group_requests_it_covers(tmp_path, monkeypatch, pg_engine):
    _inline_threads(monkeypatch)
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group(group_name="Finance")
    template_id = _template(client, env["owner_token"])
    _ask_for(client, env, template_id, [env["group_id"], "everyone"])
    waiting = _pending(client, admin_token)
    assert len(waiting) == 2
    everyone = next(r for r in waiting if r["is_everyone"])
    group = next(r for r in waiting if not r["is_everyone"])

    r = client.patch(
        f"/api/admin/share-requests/{everyone['id']}", json={"decision": "approve"}, headers=_auth(admin_token)
    )
    assert r.status_code == 200, r.text

    _assert_nothing_waits(client, env, admin_token, template_id)
    closed = client.get(
        f"/api/admin/share-requests?resource_id={template_id}&status=withdrawn", headers=_auth(admin_token)
    ).json()["data"]
    assert [c["id"] for c in closed] == [group["id"]]
    from app.services.library_sharing import closed_as_covered

    assert closed_as_covered(closed[0])
    assert closed[0]["decided_by"] is None
    assert not [n for n in _inbox("owner1", "template_share_decision") if "Finance" in (n["body"] or "")]


def test_group_requests_close_once_the_store_publishes_the_template(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group(group_name="Sales Ops")
    template_id = _template(client, env["owner_token"])
    _ask_for(client, env, template_id, [env["group_id"]])
    assert len(_pending(client, admin_token)) == 1

    from app.services.admin_queue_notify import run_admin_queue_notifications
    from src.repositories import store_entities_repo

    store_entities_repo().set_visibility(template_id, "approved")
    run_admin_queue_notifications()

    _assert_nothing_waits(client, env, admin_token, template_id)


def test_asking_for_a_group_on_a_template_everyone_has_queues_nothing(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group(group_name="Finance")
    template_id = _template(client, env["owner_token"])

    from src.repositories import store_entities_repo

    store_entities_repo().set_visibility(template_id, "approved")
    r = _ask_for(client, env, template_id, ["everyone", env["group_id"]])

    assert r.status_code == 200
    _assert_nothing_waits(client, env, admin_token, template_id)


def test_a_group_request_stays_while_only_another_group_has_the_template(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _pg_client(tmp_path, monkeypatch, pg_engine)
    env = _make_owner_and_group(group_name="Finance")
    template_id = _template(client, env["owner_token"])
    _ask_for(client, env, template_id, [env["group_id"]])

    from app.services.admin_queue_notify import run_admin_queue_notifications
    from src.repositories import resource_grants_repo, user_groups_repo

    other = user_groups_repo().create(name="Sales Ops", created_by="admin1")
    resource_grants_repo().ensure_grant(other["id"], "store_entity", template_id, assigned_by="admin1")
    run_admin_queue_notifications()

    assert [r["requested_group_id"] for r in _pending(client, admin_token)] == [env["group_id"]]

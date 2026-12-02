from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

from cli.main import app as cli_app
from tests._cli import CliRunner

_BODY = "You are a release-notes writer. Group entries by audience impact."


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_agent(app, token: str, **extra) -> dict:
    r = app["client"].post(
        "/api/v1/agents",
        json={
            "name": "Release Notes",
            "description": "Writes notes",
            "instructions": _BODY,
            "role": "Writer",
            "tone": "friendly",
            "greeting": "Hello",
            **extra,
        },
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    return r.json()


def _share_with_viewer(agent_id: str) -> None:
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name="dup-readers", description="", created_by="admin1")
    user_group_members_repo().add_member("viewer1", group["id"], source="admin")
    resource_grants_repo().create(group["id"], "agent", agent_id, assigned_by="admin1")


def test_owner_duplicates_agent(seeded_app):
    token = seeded_app["analyst_token"]
    source = _make_agent(seeded_app, token, status="draft")

    r = seeded_app["client"].post(f"/api/v1/agents/{source['id']}/duplicate", headers=_auth(token))
    assert r.status_code == 201, r.text
    body = r.json()
    assert set(body) == {"id", "slug", "name", "status", "dropped_items", "dropped"}
    assert body["id"] != source["id"]
    assert body["name"] == "Release Notes (copy)"
    assert body["status"] == "draft"
    assert body["dropped_items"] == 0
    assert body["dropped"] == []

    from src.repositories import agent_schedules_repo, agents_repo, resource_grants_repo

    copy = agents_repo().get_by_id(body["id"])
    assert copy["owner_user_id"] == "analyst1"
    assert copy["system_prompt"] == _BODY
    assert (copy["role"], copy["tone"], copy["greeting"]) == ("Writer", "friendly", "Hello")
    assert copy["slug"] == body["slug"] != source["slug"]
    assert agent_schedules_repo().list_for_agent(body["id"]) == []
    assert resource_grants_repo().list_resource_ids_for_user("viewer1", "agent") == []


def _package_for_analyst(seeded_app) -> str:
    from src.db import get_system_db
    from src.repositories.table_registry import TableRegistryRepository
    from tests.conftest import grant_table_via_package

    r = seeded_app["client"].post(
        "/api/admin/register-table",
        json={"name": "dup_reports", "source_type": "keboola", "query_mode": "local", "description": "r"},
        headers=_auth(seeded_app["admin_token"]),
    )
    assert r.status_code == 201, r.text
    conn = get_system_db()
    table_id = TableRegistryRepository(conn).get_by_name("dup_reports")["id"]
    return grant_table_via_package(conn, table_id, "analyst1", group_name="dup-analyst-pkg")


def test_owner_copy_keeps_accessible_data(seeded_app):
    from src.repositories import agents_repo

    package_id = _package_for_analyst(seeded_app)
    source = _make_agent(seeded_app, seeded_app["analyst_token"], knowledge=[package_id])
    r = seeded_app["client"].post(
        f"/api/v1/agents/{source['id']}/duplicate", headers=_auth(seeded_app["analyst_token"])
    )
    assert r.status_code == 201, r.text
    assert r.json()["dropped_items"] == 0
    scope = agents_repo().get_scope(r.json()["id"])
    assert [(x["item_type"], x["item_id"]) for x in scope] == [("data_package", package_id)]


def test_grantee_duplicates_and_inaccessible_data_is_dropped(seeded_app):
    from src.repositories import agents_repo

    package_id = _package_for_analyst(seeded_app)
    source = _make_agent(seeded_app, seeded_app["analyst_token"], status="draft", knowledge=[package_id])
    _share_with_viewer(source["id"])

    r = seeded_app["client"].post(f"/api/v1/agents/{source['id']}/duplicate", headers=_auth(seeded_app["viewer_token"]))
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["status"] == "ready"
    assert body["dropped_items"] == 1
    assert body["dropped"] == [{"type": "data_package", "count": 1}]
    copy = agents_repo().get_by_id(body["id"])
    assert copy["owner_user_id"] == "viewer1"
    assert agents_repo().get_scope(body["id"]) == []


def test_grantee_copy_leaves_out_memories_and_plugins_they_cannot_see(seeded_app, chat_setup_off):
    from src.repositories import agents_repo, memory_domains_repo

    domain_id = memory_domains_repo().create(
        name="Pricing notes", slug="pricing-notes", description=None, icon=None, color=None, created_by="admin1"
    )
    source = _make_agent(
        seeded_app, seeded_app["analyst_token"], knowledge=[domain_id], plugins=["curated-tools/pricing-helper"]
    )
    _share_with_viewer(source["id"])

    r = seeded_app["client"].post(f"/api/v1/agents/{source['id']}/duplicate", headers=_auth(seeded_app["viewer_token"]))
    assert r.status_code == 201, r.text
    assert r.json()["dropped_items"] == 2
    assert sorted(r.json()["dropped"], key=lambda d: d["type"]) == [
        {"type": "memory_domain", "count": 1},
        {"type": "skill", "count": 1},
    ]
    copy = agents_repo().get_by_id(r.json()["id"])
    assert json.loads(copy["plugins"] or "[]") == []
    assert agents_repo().get_scope(r.json()["id"]) == []


def test_copy_counts_attached_data_that_no_longer_exists(seeded_app):
    source = _make_agent(seeded_app, seeded_app["analyst_token"])
    from src.repositories import agents_repo

    agents_repo().update(source["id"], knowledge=json.dumps(["pkg_gone_long_ago"]))
    r = seeded_app["client"].post(
        f"/api/v1/agents/{source['id']}/duplicate", headers=_auth(seeded_app["analyst_token"])
    )
    assert r.status_code == 201, r.text
    assert r.json()["dropped_items"] == 1
    assert r.json()["dropped"] == [{"type": "missing", "count": 1}]


_MODES = ("plugins_mode", "connections_mode", "tables_mode", "memory_mode")


def test_copy_keeps_each_scope_mode(seeded_app):
    from src.repositories import agents_repo

    every_all = _make_agent(seeded_app, seeded_app["analyst_token"])
    agents_repo().update(every_all["id"], **{m: "all" for m in _MODES})
    _share_with_viewer(every_all["id"])
    r = seeded_app["client"].post(
        f"/api/v1/agents/{every_all['id']}/duplicate", headers=_auth(seeded_app["viewer_token"])
    )
    assert r.status_code == 201, r.text
    assert (r.json()["dropped_items"], r.json()["dropped"]) == (0, [])
    copy = agents_repo().get_by_id(r.json()["id"])
    assert copy["owner_user_id"] == "viewer1"
    assert tuple(copy[m] for m in _MODES) == ("all", "all", "all", "all")

    mixed = _make_agent(seeded_app, seeded_app["analyst_token"])
    agents_repo().update(mixed["id"], tables_mode="all", memory_mode="all")
    r = seeded_app["client"].post(f"/api/v1/agents/{mixed['id']}/duplicate", headers=_auth(seeded_app["analyst_token"]))
    assert r.status_code == 201, r.text
    assert r.json()["dropped_items"] == 0
    copy = agents_repo().get_by_id(r.json()["id"])
    assert tuple(copy[m] for m in _MODES) == ("selected", "selected", "all", "all")


def test_stranger_gets_404(seeded_app):
    source = _make_agent(seeded_app, seeded_app["analyst_token"])
    r = seeded_app["client"].post(f"/api/v1/agents/{source['id']}/duplicate", headers=_auth(seeded_app["viewer_token"]))
    assert r.status_code == 404


def test_default_agent_is_refused(seeded_app):
    from src.repositories import agents_repo

    agents_repo().create(
        id="default-dup-test", owner_user_id="admin1", name="Default", slug="default-dup-test", is_default=True
    )
    default = {"id": "default-dup-test"}
    r = seeded_app["client"].post(f"/api/v1/agents/{default['id']}/duplicate", headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "default_agent_not_duplicable"


def _resp(status_code, payload):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = payload
    r.text = json.dumps(payload)
    return r


def test_cli_duplicate_posts_and_reports_dropped(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    listing = _resp(200, {"data": [{"id": "ag1", "slug": "notes", "mine": False}], "has_more": False})
    created = _resp(
        201,
        {
            "id": "ag2",
            "slug": "notes-copy",
            "name": "Notes (copy)",
            "status": "ready",
            "dropped_items": 2,
            "dropped": [{"type": "data_package", "count": 1}, {"type": "missing", "count": 1}],
        },
    )
    with (
        patch("cli.commands.agent.api_get", return_value=listing),
        patch("cli.commands.agent.api_post", return_value=created) as post,
    ):
        result = CliRunner().invoke(cli_app, ["agent", "duplicate", "notes"])
    assert result.exit_code == 0, result.output
    assert post.call_args.args[0] == "/api/v1/agents/ag1/duplicate"
    assert "Duplicated as Notes (copy) (notes-copy)" in result.output
    assert "Left out: 1 data package you can't access, 1 attached item that no longer exists." in result.output


def test_cli_duplicate_resolves_your_own_agent_slug_to_its_id(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    listing = _resp(200, {"data": [{"id": "ag7", "slug": "notes", "mine": True}], "has_more": False})
    created = _resp(
        201, {"id": "ag8", "slug": "notes-copy", "name": "Notes (copy)", "status": "ready", "dropped_items": 0}
    )
    with (
        patch("cli.commands.agent.api_get", return_value=listing),
        patch("cli.commands.agent.api_post", return_value=created) as post,
    ):
        result = CliRunner().invoke(cli_app, ["agent", "duplicate", "notes"])
    assert result.exit_code == 0, result.output
    assert post.call_args.args[0] == "/api/v1/agents/ag7/duplicate"
    assert "left out" not in result.output

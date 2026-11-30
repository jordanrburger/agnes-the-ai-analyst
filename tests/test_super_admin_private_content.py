from __future__ import annotations

import pytest

from app.auth.jwt import create_access_token
from app.resource_types import ResourceType
from tests._page_refusal import refused_with

PRIVATE_CONTENT_SUPER_ADMIN_ROUTES: list[tuple[str, str]] = [
    ("POST", "/api/admin/agents/{agent_id}/transfer-ownership"),
    ("POST", "/api/admin/data-apps/{slug}/transfer-ownership"),
    ("POST", "/api/admin/ops-export/setup"),
    ("PUT", "/api/admin/ops-export/token"),
    ("DELETE", "/api/admin/ops-export/token"),
]

PRIVATE_CONTENT_TRANSCRIPT_ROUTES: list[tuple[str, str]] = [
    ("GET", "/api/memory/open-questions"),
    ("GET", "/api/memory/open-questions/{question_id}"),
    ("POST", "/api/memory/open-questions/{question_id}/answer"),
    ("PUT", "/api/memory/open-questions/{question_id}/dismissal"),
    ("DELETE", "/api/memory/open-questions/{question_id}/dismissal"),
    ("POST", "/api/memory/open-questions/merge"),
    ("PUT", "/api/memory/open-questions/{question_id}/split"),
    ("DELETE", "/api/memory/open-questions/{question_id}/split"),
    ("PUT", "/api/memory/open-questions/{question_id}/domain"),
]

ROOT_ID, ROOT_EMAIL = "root1", "root@test.com"
ADMIN = {"Authorization": f"Bearer {create_access_token('admin1', 'admin@test.com')}"}
ROOT = {"Authorization": f"Bearer {create_access_token(ROOT_ID, ROOT_EMAIL)}"}


@pytest.fixture
def mode(seeded_app, super_admin_on):
    from src.repositories import users_repo

    users_repo().create(id=ROOT_ID, email=ROOT_EMAIL, name="Root")
    return lambda: super_admin_on([ROOT_EMAIL])


def _give_transcript_access(user_id: str) -> None:
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name=f"Compliance {user_id}", description="test", created_by="test")
    user_group_members_repo().add_member(user_id=user_id, group_id=group["id"], source="admin", added_by="test")
    right = ResourceType.TRANSCRIPT_ACCESS.value
    resource_grants_repo().create(group_id=group["id"], resource_type=right, resource_id=right, assigned_by="test")


def test_job_payloads_hide_conversation_content_without_transcript_access(seeded_app, mode):
    from src.repositories import jobs_repo

    client = seeded_app["client"]
    payload = {"mode": "fresh", "owner_email": "analyst@test.com", "prompt": "salary talk", "result": {"answer": "x"}}
    job = jobs_repo().enqueue("agent_response", payload)
    assert client.get(f"/api/jobs/{job['id']}", headers=ADMIN).json()["job"]["payload"]["prompt"] == "salary talk"

    mode()
    shown = client.get(f"/api/jobs/{job['id']}", headers=ADMIN).json()["job"]["payload"]
    assert (shown["prompt"], shown["result"], shown["owner_email"]) == ("withheld", "withheld", "analyst@test.com")
    listed = client.get("/api/jobs", headers=ADMIN).json()["jobs"]
    assert all(row["payload"].get("prompt") in (None, "withheld") for row in listed)
    assert client.get(f"/api/jobs/{job['id']}", headers=ROOT).json()["job"]["payload"]["prompt"] == "salary talk"
    _give_transcript_access("admin1")
    assert client.get(f"/api/jobs/{job['id']}", headers=ADMIN).json()["job"]["payload"]["prompt"] == "salary talk"


def test_a_content_admin_cannot_run_or_follow_another_persons_agent(seeded_app, mode, monkeypatch):
    from app.worker.registry import JOB_KINDS, LIGHT_LANE, JobKind

    monkeypatch.setitem(
        JOB_KINDS, "agent_response", JobKind(name="agent_response", handler=lambda p: None, lane=LIGHT_LANE)
    )
    client = seeded_app["client"]
    theirs = {"mode": "fresh", "owner_email": "analyst@test.com", "owner_user_id": "analyst1", "prompt": "x"}
    mine = {"mode": "fresh", "owner_email": "admin@test.com", "owner_user_id": "admin1", "prompt": "x"}
    follow = {"mode": "continue", "chat_id": "chat-of-someone"}

    def enqueue(headers, body):
        return client.post("/api/jobs", headers=headers, json={"kind": "agent_response", "payload": body})

    assert enqueue(ADMIN, theirs).status_code == 202
    mode()
    assert enqueue(ADMIN, theirs).status_code == 403
    assert enqueue(ADMIN, follow).status_code == 403
    assert enqueue(ADMIN, mine).status_code == 202
    assert enqueue(ROOT, theirs).status_code == 202


def test_admin_pass_through_to_a_private_artifact_needs_a_super_admin(seeded_app, mode, monkeypatch):
    from app.artifacts import access

    monkeypatch.setattr(access, "_level_for_groups", lambda *args: None)
    monkeypatch.setattr(access, "_read_grant_matches", lambda *args, **kw: False)
    monkeypatch.setattr(access, "_level_for_user", lambda *args: None)
    private = {"id": "art1", "owner_user_id": "analyst1", "visibility": "private", "instance_audience": None}
    everyone = {**private, "visibility": "instance", "instance_audience": "everyone"}
    admin, root = {"id": "admin1", "is_admin": True}, {"id": ROOT_ID, "is_admin": True}

    assert access.effective_level(admin, private) == "admin"
    mode()
    assert access.effective_level(admin, private) is None
    assert access.effective_level(admin, everyone) == "read"
    assert not access.admin_sees_every_artifact(admin)
    assert access.effective_level(root, private) == "admin"


def test_admin_pass_through_to_a_private_collection_needs_a_super_admin(seeded_app, mode):
    from app.auth.access import accessible_collection_ids, can_access_collection
    from src.rbac import can_access_table, get_accessible_tables
    from src.repositories import file_corpora_repo, table_registry_repo

    collection = file_corpora_repo().create(name="Mine", slug="mine", description=None, created_by="analyst1")
    table_registry_repo().register(id="col_table", name="col_table", source_type="collection", bucket=collection)
    admin, root = {"id": "admin1", "email": "admin@test.com"}, {"id": ROOT_ID, "email": ROOT_EMAIL}
    assert not can_access_collection("admin1", collection) and not can_access_table(admin, "col_table")

    mode()
    assert not can_access_collection("admin1", collection)
    assert collection not in (accessible_collection_ids(admin) or ())
    assert not can_access_table(admin, "col_table")
    assert "col_table" not in (get_accessible_tables(admin) or ())
    assert can_access_collection(ROOT_ID, collection) and can_access_table(root, "col_table")
    from src.repositories import data_packages_repo

    package = data_packages_repo().create(
        name="Pkg", slug="pkg", description=None, icon=None, color=None, created_by="admin1"
    )
    package_id = package["id"] if isinstance(package, dict) else package
    added = seeded_app["client"].post(
        f"/api/admin/data-packages/{package_id}/tables", headers=ADMIN, json={"table_id": "col_table"}
    )
    assert added.status_code == 403 and added.json()["detail"] == "super_admin_required", added.text
    response = seeded_app["client"].get(f"/api/collections/{collection}", headers=ADMIN)
    assert response.status_code in (403, 404), response.text


def test_a_content_admin_cannot_rename_or_delete_another_persons_collection(seeded_app, mode):
    from src.repositories import file_corpora_repo, resource_grants_repo, user_group_members_repo, user_groups_repo

    client = seeded_app["client"]
    private = file_corpora_repo().create(name="Private", slug="private", description=None, created_by="analyst1")
    shared = file_corpora_repo().create(name="Shared", slug="shared", description=None, created_by="analyst1")
    group = user_groups_repo().create(name="Readers", description="test", created_by="test")
    user_group_members_repo().add_member(user_id="admin1", group_id=group["id"], source="admin", added_by="test")
    resource_grants_repo().create(
        group_id=group["id"], resource_type=ResourceType.COLLECTION.value, resource_id=shared, assigned_by="test"
    )
    assert client.patch(f"/api/collections/{private}", headers=ADMIN, json={"name": "Renamed"}).status_code == 200
    mode()

    rename = client.patch(f"/api/collections/{private}", headers=ADMIN, json={"name": "Taken"})
    assert rename.status_code == 404, rename.text
    assert client.delete(f"/api/collections/{private}", headers=ADMIN).status_code == 404
    assert refused_with(client, "/library/private", headers=ADMIN) == 404
    rename = client.patch(f"/api/collections/{shared}", headers=ADMIN, json={"name": "Taken"})
    assert rename.status_code == 403 and rename.json()["detail"] == "collection_not_owned", rename.text
    assert client.delete(f"/api/collections/{shared}", headers=ADMIN).status_code == 403
    assert file_corpora_repo().get(private)["name"] == "Renamed"
    assert client.patch(f"/api/collections/{private}", headers=ROOT, json={"name": "Root"}).status_code == 200
    assert client.delete(f"/api/collections/{shared}", headers=ROOT).status_code == 204


def test_an_admin_with_super_admin_mode_off_does_not_read_another_persons_private_collection(seeded_app):
    from app.api.collections import _accessible_corpus_ids
    from src.repositories import file_corpora_repo, resource_grants_repo, user_groups_repo

    client = seeded_app["client"]
    private = file_corpora_repo().create(name="Private", slug="private", description=None, created_by="analyst1")
    shared = file_corpora_repo().create(name="Shared", slug="shared", description=None, created_by="analyst1")
    own = file_corpora_repo().create(name="Own", slug="own", description=None, created_by="admin1")
    group = user_groups_repo().create(name="Readers", description="test", created_by="test")
    resource_grants_repo().create(
        group_id=group["id"], resource_type=ResourceType.COLLECTION.value, resource_id=shared, assigned_by="test"
    )

    assert client.get(f"/api/collections/{private}", headers=ADMIN).status_code in (403, 404)
    assert client.get(f"/api/collections/{shared}", headers=ADMIN).status_code == 200
    assert client.get(f"/api/collections/{own}", headers=ADMIN).status_code == 200
    assert client.patch(f"/api/collections/{private}", headers=ADMIN, json={"name": "Renamed"}).status_code == 200
    ids = set(_accessible_corpus_ids({"id": "admin1", "email": "admin@test.com", "credential_surface": "all"}))
    assert shared in ids and own in ids and private not in ids
    listed = {row["id"] for row in client.get("/api/collections", headers=ADMIN).json()["items"]}
    assert private in listed


def test_the_rule_for_a_private_collection_holds_in_every_shared_decision(seeded_app):
    from app.auth.access import accessible_collection_ids, can_user_access_collection
    from src.rbac import _admin_table_ids, hidden_from_admin
    from src.repositories import (
        corpus_files_repo,
        file_corpora_repo,
        resource_grants_repo,
        table_registry_repo,
        user_groups_repo,
    )

    client = seeded_app["client"]
    admin = {"id": "admin1", "email": "admin@test.com", "credential_surface": "all"}
    private = file_corpora_repo().create(name="Upload", slug="upload", description=None, created_by="analyst1")
    shared = file_corpora_repo().create(name="Team", slug="team", description=None, created_by="analyst1")
    group = user_groups_repo().create(name="Readers2", description="test", created_by="test")
    resource_grants_repo().create(
        group_id=group["id"], resource_type=ResourceType.COLLECTION.value, resource_id=shared, assigned_by="test"
    )
    table_registry_repo().register(
        id="collection_upload_1", name="collection_upload_1", source_type="collection", bucket=private
    )
    table_registry_repo().register(
        id="collection_team_1", name="collection_team_1", source_type="collection", bucket=shared
    )
    file_id = corpus_files_repo().add(
        corpus_id=private, filename="a.csv", sha256="x", file_type="csv", size_bytes=1, storage_path=None
    )

    reach = accessible_collection_ids(admin)
    assert private not in reach and shared in reach
    assert not can_user_access_collection(admin, private) and can_user_access_collection(admin, shared)
    assert hidden_from_admin("admin1", ["collection_upload_1", "collection_team_1"]) == {"collection_upload_1"}
    assert "collection_upload_1" not in (_admin_table_ids("admin1") or [])
    assert client.get(f"/api/knowledge/artifacts/{private}/download", headers=ADMIN).status_code == 403
    assert client.get(f"/api/collections/{private}/files/{file_id}/preview", headers=ADMIN).status_code in (403, 404)

    admin_group = user_groups_repo().get_by_name("Admin")
    resource_grants_repo().create(
        group_id=admin_group["id"], resource_type=ResourceType.CORPUS_FILE.value, resource_id=file_id, assigned_by="t"
    )
    assert client.get(f"/api/collections/{private}/files/{file_id}/preview", headers=ADMIN).status_code != 404


def test_a_content_admin_cannot_share_or_grant_another_persons_item_to_themselves(seeded_app, mode):
    from src.repositories import file_corpora_repo, user_groups_repo

    client = seeded_app["client"]
    collection = file_corpora_repo().create(name="Notes", slug="notes", description=None, created_by="analyst1")
    group = user_groups_repo().create(name="Mine", description="test", created_by="test")
    body = {"group_id": group["id"], "resource_type": "collection", "resource_id": collection}
    assert client.get(f"/api/sharing/collection/{collection}", headers=ADMIN).status_code == 404
    mode()

    assert client.get(f"/api/sharing/collection/{collection}", headers=ADMIN).status_code == 404
    share = client.put(f"/api/sharing/collection/{collection}", headers=ADMIN, json={"group_ids": [group["id"]]})
    assert share.status_code == 404, share.text
    grant = client.post("/api/admin/grants", headers=ADMIN, json=body)
    assert grant.status_code == 403 and grant.json()["detail"] == "super_admin_required", grant.text
    assert client.post("/api/admin/grants", headers=ROOT, json=body).status_code == 201


def test_admin_god_mode_on_another_persons_agent_needs_a_super_admin(seeded_app, mode):
    from app.api.agent_runtime import AgentRuntimePrincipal, _caller_sees_all_runs
    from src.repositories import agents_repo

    client = seeded_app["client"]
    agents_repo().create(id="agent-a", owner_user_id="analyst1", name="Mine", slug="mine", status="ready")
    agent = agents_repo().get_by_id("agent-a")
    principal = AgentRuntimePrincipal(user={"id": "admin1"}, agent=agent)
    assert client.get("/api/v1/agents/agent-a", headers=ADMIN).status_code == 200
    assert _caller_sees_all_runs(principal, None)

    mode()
    assert client.get("/api/v1/agents/agent-a", headers=ADMIN).status_code == 404
    assert client.get("/api/v1/agents/agent-a/memories", headers=ADMIN).status_code == 404
    assert not _caller_sees_all_runs(principal, None)
    assert client.get("/api/v1/agents/agent-a", headers=ROOT).status_code == 200
    assert _caller_sees_all_runs(AgentRuntimePrincipal(user={"id": ROOT_ID}, agent=agent), None)


def test_a_private_data_app_needs_a_super_admin(seeded_app, mode):
    from app.auth.data_app_viewer import can_edit_data_app, can_view_data_app, data_app_role

    row = {"id": "app1", "slug": "app1", "owner_user_id": "analyst1"}
    assert can_view_data_app("admin1", row) and data_app_role("admin1", row) == "admin"
    mode()
    assert not can_view_data_app("admin1", row) and not can_edit_data_app("admin1", row)
    assert data_app_role("admin1", row) == "viewer"
    assert can_view_data_app(ROOT_ID, row) and data_app_role(ROOT_ID, row) == "admin"


def test_a_private_store_item_needs_a_super_admin(seeded_app, mode):
    from app.api.store import admin_reads_entity

    hidden = {"id": "e1", "owner_user_id": "analyst1", "visibility_status": "hidden"}
    pending = {**hidden, "visibility_status": "pending"}
    assert admin_reads_entity(hidden, {"id": "admin1"})
    mode()
    assert not admin_reads_entity(hidden, {"id": "admin1"})
    assert not admin_reads_entity(pending, {"id": "admin1"})
    assert admin_reads_entity(hidden, {"id": ROOT_ID})


def test_curation_grants_are_super_admin_only_and_protect_their_group(seeded_app, mode):
    from fastapi import HTTPException

    from app.auth.super_admin import guard_right_grant, is_protected_group
    from src.repositories import resource_grants_repo, user_groups_repo

    curation = ResourceType.MEMORY_DOMAIN_CURATION.value
    curators = user_groups_repo().create(name="Curators", description="test", created_by="test")
    resource_grants_repo().create(group_id=curators["id"], resource_type=curation, resource_id="dom1", assigned_by="t")
    guard_right_grant(curation, {"id": "admin1"})
    assert not is_protected_group(curators)

    mode()
    with pytest.raises(HTTPException) as refused:
        guard_right_grant(curation, {"id": "admin1"})
    assert refused.value.detail == "super_admin_required"
    guard_right_grant(curation, {"id": ROOT_ID})
    assert is_protected_group(curators)


def test_memory_impact_withholds_topic_names_without_transcript_access(seeded_app, mode, monkeypatch):
    from src.corporate_memory import impact

    node = {
        "node_id": "n1",
        "name": "Pay review of Jane",
        "parent_id": None,
        "attributed": 1,
        "attributed_succeeded": 1,
        "attributed_success_rate": 1.0,
        "unattributed": 0,
        "unattributed_succeeded": 0,
        "unattributed_success_rate": None,
    }
    body = {
        "days": 14,
        "corpora": [],
        **{key: 0 for key in ("proposals_created", "proposals_open", "proposals_decided", "proposals_applied")},
        **{
            key: 0 for key in ("proposals_checked", "proposals_verified", "items_delivered", "conversations_attributed")
        },
        "share_approved": None,
        "share_verified": None,
        "attributed_success_rate": None,
        "comparison": {"basis": "same_topics", "unattributed_conversations": 0, "unattributed_success_rate": None},
        "topics": [node],
        "categories": [node],
        "themes": [node],
    }
    monkeypatch.setattr(impact, "compute_impact", lambda days, now, **_: dict(body))
    client = seeded_app["client"]
    mode()
    shown = client.get("/api/memory/impact", headers=ADMIN).json()
    assert {row["name"] for key in ("topics", "categories", "themes") for row in shown[key]} == {None}
    assert client.get("/api/memory/impact", headers=ROOT).json()["topics"][0]["name"] == "Pay review of Jane"


def test_an_issue_filed_from_a_transcript_page_stays_with_the_right(seeded_app, mode):
    from app.api.issues import _is_withheld
    from app.services.issue_notifier import build_text

    row = {
        "id": "iss_1",
        "number": 1,
        "title": "Broken",
        "created_by": ROOT_ID,
        "page_url": "https://agnes.test/admin/sessions?user=jane",
        "source_surface": "web",
        "screenshot_path": "screenshot.png",
    }
    assert not _is_withheld(row, {"id": "admin1"})
    assert "Screenshot:" in build_text(row, public_base_url="https://agnes.test")

    mode()
    assert _is_withheld(row, {"id": "admin1"})
    assert not _is_withheld(row, {"id": ROOT_ID})
    assert not _is_withheld({**row, "page_url": "/catalog"}, {"id": "admin1"})
    text = build_text({**row, "body": "Jane's salary"}, public_base_url="https://agnes.test")
    assert "Screenshot:" not in text and "Broken" not in text and "salary" not in text and "jane" not in text


def test_transcript_derived_usage_columns_are_withheld_from_other_peoples_rows():
    from connectors.internal.access import INTERNAL_TABLES_BY_ID, withhold_transcript_columns
    from src.usage_ask import transcript_column_refusal

    table = INTERNAL_TABLES_BY_ID["agnes_telemetry"]
    rows = [
        {"user_id": "me", "cwd": "/home/me", "friction_tags": "{}"},
        {"user_id": "jane", "cwd": "/home/jane/divorce", "friction_tags": '{"text": "file it"}'},
    ]
    kept = withhold_transcript_columns(table, {"id": "me"}, rows)
    assert kept[0]["cwd"] == "/home/me"
    assert (kept[1]["cwd"], kept[1]["friction_tags"], kept[1]["user_id"]) == (None, None, "jane")

    assert transcript_column_refusal("SELECT count(*) FROM usage_events") is None
    for sql in (
        "SELECT cwd FROM usage_events",
        "SELECT * FROM usage_events",
        "SELECT e.* FROM usage_events e",
        "SELECT array_agg(e) FROM usage_events e",
    ):
        assert transcript_column_refusal(sql) is not None, sql


def test_an_admin_with_the_mode_off_cannot_grant_or_share_another_persons_private_collection(seeded_app):
    from src.repositories import corpus_files_repo, file_corpora_repo, user_groups_repo

    client = seeded_app["client"]
    private = file_corpora_repo().create(name="Upload3", slug="upload3", description="from a file", created_by="analyst1")
    group = user_groups_repo().get_by_name("Admin")
    body = {"group_id": group["id"], "resource_type": "collection", "resource_id": private}

    grant = client.post("/api/admin/grants", headers=ADMIN, json=body)
    assert grant.status_code == 403 and grant.json()["detail"] == "super_admin_required", grant.text
    share = client.put(f"/api/sharing/collection/{private}", headers=ADMIN, json={"group_ids": [group["id"]]})
    assert share.status_code == 404, share.text
    listed = {row["id"]: row for row in client.get("/api/collections", headers=ADMIN).json()["items"]}
    assert private in listed and listed[private]["description"] is None
    file_id = corpus_files_repo().add(
        corpus_id=private, filename="b.csv", sha256="y", file_type="csv", size_bytes=1, storage_path=None
    )
    file_grant = client.post(
        "/api/admin/grants", headers=ADMIN, json={**body, "resource_type": "corpus_file", "resource_id": file_id}
    )
    assert file_grant.status_code == 403 and file_grant.json()["detail"] == "super_admin_required", file_grant.text
    file_share = client.put(f"/api/sharing/corpus_file/{file_id}", headers=ADMIN, json={"group_ids": [group["id"]]})
    assert file_share.status_code == 404, file_share.text
    found = client.get("/api/admin/access/resources/collection/search?q=from a file", headers=ADMIN).json()
    assert private not in {x["resource_id"] for x in found}
    by_name = client.get("/api/admin/access/resources/collection/search?q=Upload3", headers=ADMIN).json()
    assert [x.get("description") for x in by_name if x["resource_id"] == private] in ([], [None], [""])

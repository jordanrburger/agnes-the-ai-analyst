from __future__ import annotations

import uuid

import pytest

from app.auth.pat_resolver import resolve_token_to_user
from app.chat.types import Surface


@pytest.fixture
def world(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("everyone-scope grants and SharePoint origins are Postgres-only")
    from src.grant_scopes import carrier_group_id
    from src.repositories import (
        corpus_files_repo,
        file_corpora_repo,
        resource_grants_repo,
        table_registry_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    tag = uuid.uuid4().hex[:8]
    user_id, email = f"chan_{tag}", f"chan_{tag}@test.com"
    users_repo().create(id=user_id, email=email, name="Channel Reach")
    own = user_groups_repo().create(name=f"own-{tag}")["id"]
    user_group_members_repo().add_member(user_id, own, source="admin")
    carrier = carrier_group_id()
    registry = table_registry_repo()
    tables = {k: f"{k}_{tag}" for k in ("scoped", "mine", "policy")}
    for rid in tables.values():
        registry.register(id=rid, name=rid, source_type="keboola")
    registry.set_access_policy(tables["policy"], sql="SELECT 1", note=None, updated_by="admin")
    grants = resource_grants_repo()
    grants.create(carrier, "table", tables["scoped"], scope="everyone")
    grants.create(carrier, "table", tables["policy"], scope="everyone")
    for rid in tables.values():
        grants.create(own, "table", rid)
    collections = {}
    for kind, origin in (("sharepoint", "sharepoint"), ("plain", None)):
        cid = file_corpora_repo().create(name=f"{kind}-{tag}", slug=f"{kind}-{tag}", description=None, created_by="u")
        corpus_files_repo().add(
            corpus_id=cid,
            filename="f.txt",
            sha256="s",
            file_type="txt",
            size_bytes=1,
            storage_path="/x",
            sp_origin=origin,
        )
        grants.create(carrier, "collection", cid, scope="everyone")
        grants.create(own, "collection", cid)
        collections[kind] = cid
    return {"user_id": user_id, "email": email, "tables": tables, "collections": collections}


def _resolve(email, surface, origin="slack_thread"):
    from app.auth.access import mint_session_jwt
    from src.repositories import chat_session_repo

    session = chat_session_repo().create_session(user_email=email, surface=surface, origin=origin)
    return resolve_token_to_user(None, mint_session_jwt(email, session.id))


def test_everyone_scope_grant_is_usable_in_a_channel_and_policy_table_is_not(world):
    principal, reason = _resolve(world["email"], Surface.SLACK_THREAD)
    assert reason is None
    tables = set(world["tables"].values()) & principal.intersection.get("table", frozenset())
    assert tables == {world["tables"]["scoped"]}


def test_document_mode_sharepoint_collection_is_out_collection_mode_stays(world, monkeypatch):
    principal, _ = _resolve(world["email"], Surface.SLACK_THREAD)
    assert set(world["collections"].values()) <= principal.intersection["collection"]

    monkeypatch.setattr("src.sharepoint_access.read_model.current", lambda: "document")
    principal, _ = _resolve(world["email"], Surface.SLACK_THREAD)
    reach = principal.intersection["collection"]
    assert world["collections"]["plain"] in reach
    assert world["collections"]["sharepoint"] not in reach


def test_direct_message_keeps_the_whole_reach(world):
    principal, reason = _resolve(world["email"], Surface.SLACK_DM, "slack_dm")
    assert reason is None and principal["id"] == world["user_id"]


def test_connector_tool_needs_an_everyone_grant_in_a_channel(world):
    from app.api.mcp_policy import CallerAuthority, GrantDenied, _run_access_gates
    from src.grant_scopes import carrier_group_id
    from src.repositories import tool_registry_repo, user_groups_repo

    repo = tool_registry_repo()
    tag = uuid.uuid4().hex[:8]
    tools = {}
    for kind in ("open", "mine"):
        tool_id = f"tool_{kind}_{tag}"
        repo.upsert(
            tool_id=tool_id,
            source_id=f"src_{tag}",
            original_name=kind,
            exposed_name=f"{kind}_{tag}",
            mode="passthrough",
        )
        tools[kind] = repo.get(tool_id)
    repo.add_grant(tools["open"]["tool_id"], carrier_group_id())
    own = [g for g in user_groups_repo().list_all() if g["name"].startswith("own-")][-1]["id"]
    repo.add_grant(tools["mine"]["tool_id"], own)

    channel = CallerAuthority(user_id=world["user_id"], channel_answer=True, restricted=True)
    with pytest.raises(GrantDenied, match="limited to certain people"):
        _run_access_gates(tools["mine"], channel)
    try:
        _run_access_gates(tools["open"], channel)
    except GrantDenied as exc:
        assert "limited to certain people" not in str(exc)

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.auth.session_principal import ChannelPrincipal
from src.chat_channels import contributions as cc
from src.source_access.refusals import SourceAccessRefusal

LENDER = {"id": "u-lender", "email": "lender@example.com"}
OWN_HOST = "https://agnes.example.com"


def _tool(source_id: str, name: str) -> dict:
    return {
        "tool_id": f"{source_id}:{name}",
        "source_id": source_id,
        "original_name": name,
        "exposed_name": name,
        "mode": "passthrough",
        "enabled": True,
        "read_only_hint": True,
    }


@pytest.fixture
def lender_world(monkeypatch):
    import src.repositories as repos
    from app.api import mcp_policy

    sources = [
        {"id": "src-self", "name": "This Agnes", "url": f"{OWN_HOST}/mcp", "transport": "http"},
        {
            "id": "src-alias",
            "name": "Agnes by another name",
            "url": "https://alias.example.net/mcp",
            "transport": "http",
        },
        {"id": "src-vault", "name": "Notes server", "url": "https://notes.example.net/mcp", "transport": "http"},
        {"id": "src-crm", "name": "CRM", "url": "https://crm.example.net/mcp", "transport": "http"},
    ]
    tools = {
        "src-self": [_tool("src-self", "list_tables")],
        "src-alias": [_tool("src-alias", n) for n in ("query", "catalog", "schema", "whoami", "collections_list")],
        "src-vault": [_tool("src-vault", "knowledge_repository_read"), _tool("src-vault", "list_folders")],
        "src-crm": [_tool("src-crm", "list_accounts")],
    }
    monkeypatch.setenv("AGNES_BASE_URL", OWN_HOST)
    monkeypatch.setattr(cc, "_reach", lambda: lambda uid, kind: frozenset())
    monkeypatch.setattr(cc, "_data_states", lambda keys: {})
    monkeypatch.setattr(cc, "_source_signed_in", lambda source, uid: True)
    monkeypatch.setattr(cc, "_repo", lambda: SimpleNamespace(list_store_entities=lambda uid, kind, limit: []))
    monkeypatch.setattr(mcp_policy, "visible_mcp_source_ids", lambda uid, ids: list(ids))
    monkeypatch.setattr(mcp_policy, "user_may_use_tool", lambda tool, uid: True)
    monkeypatch.setattr(repos, "mcp_sources_repo", lambda: SimpleNamespace(list_all=lambda enabled_only: sources))
    monkeypatch.setattr(
        repos, "tool_registry_repo", lambda: SimpleNamespace(list_for_source=lambda sid: tools.get(sid, []))
    )


def test_a_lent_harness_never_carries_the_lenders_repository_and_a_seat_cannot_read_one(lender_world, monkeypatch):
    picked = {"scope": {"connections": ["src-self", "src-alias", "src-vault", "src-crm"], "data": True, "skills": True}}
    _reason, asset = cc.check_item(cc.KIND_HARNESS, None, picked, LENDER)
    full = cc._harness_assets(LENDER, cc.FULL_SCOPE)

    for lent in (asset, full):
        names = {t["original_name"] for t in lent["tools"]}
        assert names == {"list_accounts"}
        assert set(lent["sources"]) == {"src-crm"}
        assert "notes" not in lent and "instructions" not in lent

    import app.api.knowledge_repository as kr_api

    monkeypatch.setattr(kr_api.settings, "feature_enabled", lambda: True)
    monkeypatch.setattr(kr_api.service, "own", lambda user_id: {"user_id": user_id})
    seat = ChannelPrincipal(
        session_id="seat-session",
        channel_id="ch-1",
        thread_id="th-main",
        agent_id="ag-1",
        member_user_ids=("u-lender", "u-asker"),
        turn_id="turn-1",
        attempt=1,
        actor_user_id="u-asker",
        intersection={},
    )
    for payload in ({}, {"chat_session_id": "seat-session"}):
        request = Request({"type": "http", "method": "GET", "path": "/", "headers": [], "query_string": b""})
        request.state.token_payload = payload
        with pytest.raises((HTTPException, SourceAccessRefusal)) as refused:
            kr_api.repository_content_reader(request, seat)
        if isinstance(refused.value, HTTPException):
            assert refused.value.status_code == 404
        else:
            assert refused.value.reason == "session_not_private"


def test_a_note_captured_from_the_repository_is_never_contributed(monkeypatch):
    note = {
        "id": "mi-1",
        "status": "active",
        "scope_kind": "user",
        "scope_user_id": LENDER["id"],
        "source_kind": "personal_repo",
        "title": "From the vault",
        "statement": "Something the lender wrote in their repository.",
    }
    monkeypatch.setattr(cc, "_repo", lambda: SimpleNamespace(get_memory_note=lambda ref: note))

    with pytest.raises(cc.ContributionError) as refused:
        cc.prepare(kind=cc.KIND_NOTE, ref_id="mi-1", title=None, body=None, tools=None, contributor=LENDER)
    assert (refused.value.status, refused.value.code) == (422, "contribution_kind_not_allowed")
    assert refused.value.detail["reason"] == "repository_derived_note"

    assert cc.check_item(cc.KIND_NOTE, "mi-1", {}, LENDER) == ("repository_derived_note", {})
    note["source_kind"] = None
    assert cc.check_item(cc.KIND_NOTE, "mi-1", {}, LENDER)[0] is None

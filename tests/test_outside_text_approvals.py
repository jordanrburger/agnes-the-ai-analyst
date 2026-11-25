from __future__ import annotations

import asyncio

import pytest

from tests.test_chat_artifact_bound_discuss import _live, _written, manager

manager_fixture = manager


@pytest.mark.parametrize("outside", [True, False])
def test_standing_approvals_do_not_answer_a_card_of_an_outside_text_run(manager_fixture, monkeypatch, outside):
    import app.chat.manager as manager_mod
    from app.chat import tool_approvals

    monkeypatch.setattr(tool_approvals, "approved_grant_key_for_frame", lambda *a, **k: "tool:t_gh_pr")
    monkeypatch.setattr(manager_mod, "session_id_is_outside_text", lambda chat_id: outside)
    frame = {"type": "approval_request", "request_id": "appr-1", "tool": "mcp__agnes__github.create_pr"}

    async def _run():
        live = _live(manager_fixture, "chat_run", None)
        allowed = await manager_fixture._auto_allow_if_approved(live, frame, "appr-1")
        assert allowed is (not outside)
        assert bool(_written(live.handle)) is (not outside)

    asyncio.run(_run())


@pytest.mark.parametrize(
    ("origin", "method", "path", "refused"),
    [
        ("webhook", "POST", "/api/v1/artifacts", True),
        ("artifact_watch", "DELETE", "/api/v1/own-schedules/x", True),
        ("webhook", "GET", "/api/v1/own-schedules", False),
        ("webhook", "POST", "/api/query", False),
        ("webhook", "POST", "/api/v1/agent-posts", False),
        ("webhook", "POST", "/api/graph/search", False),
        ("webhook", "POST", "/api/facts/neighbors", False),
        ("webhook", "POST", "/api/graph/merge", True),
        ("webhook", "POST", "/api/v1/agent-tasks/wait", False),
        ("schedule", "POST", "/api/v1/artifacts", False),
    ],
)
def test_the_broker_refuses_a_write_of_an_outside_text_run_only(origin, method, path, refused):
    from types import SimpleNamespace

    from src.source_access.outside_text import refuses_replay

    assert refuses_replay(SimpleNamespace(origin=origin, surface="api"), method, path) is refused


def _bridge_app():
    from types import SimpleNamespace

    def tool(name, read_only):
        return SimpleNamespace(name=name, annotations=SimpleNamespace(read_only_hint=read_only))

    tools = [
        tool("catalog", True),
        tool("apify_search_actors", True),
        tool("wallet_paid_fetch", False),
        tool("remember", False),
        tool("artifact_publish", False),
        tool("post_to_conversation", False),
    ]
    manager = SimpleNamespace(list_tools=lambda: tools)
    return SimpleNamespace(state=SimpleNamespace(mcp_streamable_instance=SimpleNamespace(_tool_manager=manager)))


@pytest.mark.parametrize(
    ("tool", "outside", "refused"),
    [
        ("artifact_publish", True, True),
        ("wallet_paid_fetch", True, True),
        ("apify_search_actors", True, True),
        ("remember", True, True),
        ("some_passthrough_tool", True, True),
        ("catalog", True, False),
        ("post_to_conversation", True, False),
        ("artifact_publish", False, False),
        ("apify_search_actors", False, False),
    ],
)
def test_the_foundation_bridge_refuses_what_an_outside_text_run_may_not_call(tool, outside, refused):
    import json
    from types import SimpleNamespace

    from src.source_access.outside_text import refused_tool_calls

    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool}}).encode()
    session = SimpleNamespace(origin="webhook" if outside else "session", surface="api")
    assert bool(refused_tool_calls(_bridge_app(), session, body)) is refused


def _git_request(method, service):
    from types import SimpleNamespace

    return SimpleNamespace(method=method, query_params={"service": service} if service else {}, headers={})


@pytest.mark.parametrize(
    ("method", "path", "service", "pushes"),
    [
        ("GET", "info/refs", "git-receive-pack", True),
        ("POST", "git-receive-pack", None, True),
        ("GET", "info/refs", "git-upload-pack", False),
        ("POST", "git-upload-pack", None, False),
    ],
)
@pytest.mark.parametrize("outside", [True, False])
def test_the_git_broker_refuses_a_push_of_an_outside_text_run_and_still_serves_a_fetch(
    monkeypatch, method, path, service, pushes, outside
):
    from fastapi import HTTPException

    import app.api.broker_git as broker_git

    monkeypatch.setattr(broker_git, "session_id_is_outside_text", lambda session_id: outside)
    monkeypatch.setattr(
        broker_git, "_resolve_git_access", lambda *a: (_ for _ in ()).throw(HTTPException(404, "reached"))
    )

    async def _run():
        row = {"scope": "git", "session_id": "chat_1"}
        with pytest.raises(HTTPException) as caught:
            await broker_git.relay_git("github.com", "o", "r.git", path, _git_request(method, service), row)
        assert caught.value.detail == ("outside_text_run" if outside and pushes else "reached")

    asyncio.run(_run())


@pytest.mark.parametrize(
    ("path", "encoding", "body", "refused"),
    [
        ("/v1/messages", None, {"tools": [{"type": "web_search_20250305", "name": "web_search"}]}, True),
        ("/v1/messages", None, {"tools": [{"type": "web_fetch_20250910", "name": "web_fetch"}]}, True),
        ("/v1/messages", None, {"tools": [{"type": "some_new_server_tool_2027"}]}, True),
        ("/v1/messages", None, {"tools": ["web_search"]}, True),
        ("/v1/messages", None, {"tools": [{"input_schema": {}}]}, True),
        ("/v1/messages", None, {"mcp_servers": []}, True),
        ("/v1/messages", "gzip", {"messages": []}, True),
        ("/v1/files", None, {"messages": []}, True),
        ("/v1/messages", None, None, True),
        ("/v1/messages", None, [1], True),
        ("/v1/messages", "identity", {"tools": [{"name": "Bash", "input_schema": {}}]}, False),
        ("/v1/messages", None, {"tools": [{"type": "custom", "name": "Bash"}]}, False),
        ("/v1/messages/count_tokens", None, {"messages": []}, False),
    ],
)
def test_the_llm_proxy_fails_closed_for_an_outside_text_run(path, encoding, body, refused):
    import json

    from src.source_access.outside_text import refused_provider_request

    raw = b"{not json" if body is None else json.dumps(body).encode()
    assert bool(refused_provider_request("POST", path, vertex=False, content_encoding=encoding, body=raw)) is refused
    assert refused_provider_request("POST", "/x", vertex=True, content_encoding=None, body=b"{}") is None
    assert refused_provider_request("GET", "/v1/models", vertex=False, content_encoding=None, body=b"") is None


def test_a_body_with_a_duplicate_key_is_refused_for_an_outside_text_run(monkeypatch):
    from src.source_access import outside_text

    dup_tools = b'{"tools": [{"name": "Bash", "type": "custom", "type": "web_search_20250305"}]}'
    assert outside_text.refused_provider_request(
        "POST", "/v1/messages", vertex=False, content_encoding=None, body=dup_tools
    )
    monkeypatch.setattr(outside_text, "session_is_outside_text", lambda session: True)
    dup_call = b'{"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "catalog", "name": "remember"}}'
    assert outside_text.refused_tool_calls(None, object(), dup_call)
    assert outside_text.refused_tool_calls(None, object(), b"{not json")
    assert outside_text.refused_tool_calls(None, object(), b"[" * 100000)
    assert outside_text.refused_provider_request(
        "POST", "/v1/messages", vertex=False, content_encoding=None, body=b"[" * 100000
    )


@pytest.mark.parametrize(
    ("tool", "allowed"),
    [
        ("mcp__host__wallet_access_list", False),
        ("mcp__host__my_secret_test", False),
        ("mcp__host__agent_settings_get", True),
        ("mcp__host__post_to_conversation", True),
    ],
)
def test_the_provider_side_check_agrees_with_the_server_on_egress_tools(tool, allowed):
    from src.source_access.outside_text import may_run_unasked

    assert may_run_unasked(tool) is allowed

from __future__ import annotations

import asyncio
import json

import pytest
from fastapi import HTTPException

from app.api.broker_openai import ResponseUsage, prepare_request


@pytest.fixture(autouse=True)
def native_runtime_enabled(monkeypatch):
    from app import instance_config

    original = instance_config.feature_enabled
    monkeypatch.setattr(
        instance_config,
        "feature_enabled",
        lambda *keys, **kwargs: True if keys == ("features", "native_agent_runtime") else original(*keys, **kwargs),
    )


def test_responses_request_keeps_execution_local_and_disables_storage():
    body = prepare_request(
        {
            "model": "gpt-test",
            "input": "Calculate 2 + 2",
            "tools": [
                {"type": "function", "name": "calculate", "parameters": {"type": "object"}},
                {"type": "shell", "environment": {"type": "local"}},
            ],
            "store": True,
        }
    )
    assert body["store"] is False
    assert body["tools"][1]["environment"] == {"type": "local"}


@pytest.mark.parametrize(
    "extra",
    [
        {"previous_response_id": "resp_other_user"},
        {"conversation": "conv_other_user"},
        {"prompt": {"id": "pmpt_other_user"}},
        {"tools": [{"type": "mcp", "server_url": "https://elsewhere.invalid"}]},
        {"tools": [{"type": "shell", "environment": {"type": "container_auto"}}]},
        {"tools": [{"type": "file_search", "vector_store_ids": ["vs_other_user"]}]},
        {"input": [{"type": "item_reference", "id": "item_other_user"}]},
        {"input": [{"role": "user", "content": [{"type": "input_file", "file_id": "file_other_user"}]}]},
        {"background": True},
    ],
)
def test_responses_request_cannot_borrow_provider_state_or_bypass_local_tools(extra):
    with pytest.raises(HTTPException) as error:
        prepare_request({"model": "gpt-test", "input": "hello", **extra})
    assert error.value.status_code == 400


def test_responses_usage_survives_split_events_and_large_output_without_double_counting():
    usage = ResponseUsage("gpt-test")
    event = {
        "type": "response.completed",
        "response": {
            "model": "gpt-test",
            "status": "completed",
            "usage": {"input_tokens": 100, "input_tokens_details": {"cached_tokens": 70}, "output_tokens": 12},
        },
    }
    wire = ("event: response.completed\r\ndata: " + json.dumps(event) + "\r\n\r\n").encode()
    usage.feed(b"data: " + b"x" * (1024 * 1024 + 1) + b"\n\n")
    for part in (wire[:27], wire[27:83], wire[83:], wire):
        usage.feed(part)
    assert usage.tokens == {
        "model": "gpt-test",
        "input_tokens": 30,
        "output_tokens": 12,
        "cache_read_tokens": 70,
        "cache_creation_tokens": 0,
    }
    assert usage.summary.stream_complete is True


def test_responses_stream_failure_is_not_reported_as_success():
    usage = ResponseUsage("gpt-test")
    usage.feed(b'data: {"type":"response.created","response":{"model":"gpt-test","status":"in_progress"}}\n\n')
    assert usage.summary.stream_complete is False
    usage.feed(b'data: {"type":"error","code":"server_error","message":"private prompt"}\n\n')
    assert usage.summary.stream_complete is False
    assert usage.summary.stream_error_type == "server_error"
    assert usage.summary.completion_json is None


@pytest.mark.parametrize("api", ["responses", "chat_completions"])
def test_openai_broker_uses_rotated_vault_key_and_refuses_unscoped_or_pinned_requests(seeded_app, monkeypatch, api):
    import httpx
    from cryptography.fernet import Fernet

    from app import instance_config
    from app.api import broker
    from app.chat.types import Surface
    from src.repositories import agents_repo, chat_session_repo, system_secrets_repo, ticket_repo

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    original_get_value = instance_config.get_value
    monkeypatch.setattr(
        instance_config,
        "get_value",
        lambda *keys, **kwargs: (
            {"provider": "openai", "api": api} if keys == ("chat", "llm") else original_get_value(*keys, **kwargs)
        ),
    )
    agent_id = "openai-broker-agent"
    agents_repo().create(id=agent_id, owner_user_id="analyst1", name="OpenAI", slug="openai", model="gpt-test")
    session = chat_session_repo().create_session(user_email="analyst@test.com", surface=Surface.WEB, agent_id=agent_id)
    ticket = ticket_repo().mint(session.id, "main")
    wrong_ticket = ticket_repo().mint(session.id, "mcp")
    observed = []

    def upstream(request):
        observed.append(request)
        return httpx.Response(
            200,
            json={
                "model": "gpt-test",
                "status": "completed",
                "output": [],
                "usage": {"input_tokens": 10, "output_tokens": 5},
            },
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as upstream_client:
            loop = asyncio.get_running_loop()
            broker._upstream_clients[loop] = upstream_client
            try:
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=seeded_app["client"].app), base_url="http://test"
                ) as client:

                    async def call(token=ticket, model="gpt-test"):
                        return await client.post(
                            "/api/broker/openai/v1/" + ("responses" if api == "responses" else "chat/completions"),
                            headers={
                                "Authorization": f"Bearer {token}",
                                "X-Api-Key": "sandbox-fake",
                                "OpenAI-Project": "other-project",
                            },
                            json={
                                "model": model,
                                "store": True,
                                **(
                                    {"input": "hi"}
                                    if api == "responses"
                                    else {"messages": [{"role": "user", "content": "hi"}]}
                                ),
                            },
                        )

                    assert (await call(wrong_ticket)).status_code == 401
                    assert (await call(model="foreign-model")).status_code == 403
                    assert (await call()).status_code == 503
                    assert observed == []
                    for key in ("test-server-key-a", "test-server-key-b"):
                        system_secrets_repo().upsert("chat/openai_api_key", key)
                        response = await call()
                        assert response.status_code == 200
                        assert key not in response.text
                        outbound = observed[-1]
                        assert str(outbound.url) == "https://api.openai.com/v1/" + (
                            "responses" if api == "responses" else "chat/completions"
                        )
                        assert outbound.headers["authorization"] == f"Bearer {key}"
                        assert "openai-project" not in outbound.headers
                        assert "x-api-key" not in outbound.headers
                        assert json.loads(outbound.content)["store"] is False
            finally:
                broker._upstream_clients.pop(loop, None)

    asyncio.run(run())


def test_chat_completion_stream_usage_requires_terminal_evidence():
    from app.api.broker_openai import ChatCompletionUsage

    parsed = ChatCompletionUsage("openai/gpt-oss-120b-maas", stream=True)
    parsed.feed(b'data: {"choices":[{"delta":{"content":"OK"},"finish_reason":null}]}\n\n')
    assert parsed.summary.stream_complete is False
    parsed.feed(b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n')
    parsed.feed(
        b'data: {"choices":[],"usage":{"prompt_tokens":100,"completion_tokens":12,"prompt_tokens_details":{"cached_tokens":70}}}\n\n'
    )
    assert parsed.summary.stream_complete is False
    parsed.feed(b"data: [DONE]\n\n")
    assert parsed.summary.stream_complete is True
    assert parsed.tokens["input_tokens"] == 30
    assert parsed.tokens["cache_read_tokens"] == 70
    assert parsed.tokens["output_tokens"] == 12


def test_vertex_target_is_server_selected_and_never_forwards_google_token_to_configured_hosts(monkeypatch):
    from app import instance_config
    from app.api.broker_openai import resolve_upstream
    from app.auth import vertex_gcp

    settings = {
        "provider": "vertex",
        "api": "chat_completions",
        "vertex": {"project_id": "test-project", "region": "global"},
    }
    monkeypatch.setattr(instance_config, "get_value", lambda *keys, **kwargs: settings)
    monkeypatch.setattr(vertex_gcp, "get_vertex_access_token", lambda: "synthetic-google-token")
    url, key, provider = asyncio.run(resolve_upstream("chat_completions"))
    assert (
        url
        == "https://aiplatform.googleapis.com/v1/projects/test-project/locations/global/endpoints/openapi/chat/completions"
    )
    assert key == "synthetic-google-token"
    assert provider == "vertex"
    with pytest.raises(HTTPException) as error:
        asyncio.run(resolve_upstream("responses"))
    assert error.value.status_code == 409
    settings["vertex"]["region"] = "attacker.invalid/?"
    with pytest.raises(HTTPException) as error:
        asyncio.run(resolve_upstream("chat_completions"))
    assert error.value.status_code == 503


@pytest.mark.parametrize("spec_version", ["2.3", "2.4"])
@pytest.mark.parametrize("outcome", ["complete", "start_disconnect", "body_disconnect"])
def test_openai_stream_closes_and_accounts_once_across_response_lifecycle(monkeypatch, spec_version, outcome):
    from types import SimpleNamespace

    import httpx
    from starlette.requests import ClientDisconnect

    from app.api import broker, broker_openai

    class Source(httpx.AsyncByteStream):
        closed = 0
        chunks = 0

        async def __aiter__(self):
            self.chunks += 1
            yield b'data: {"type":"response.created"}\n\n'
            self.chunks += 1
            yield b'data: {"type":"response.completed","response":{"status":"completed","usage":{"input_tokens":3,"output_tokens":2}}}\n\n'

        async def aclose(self):
            await asyncio.sleep(0)
            self.closed += 1

    class Request:
        app = SimpleNamespace(state=SimpleNamespace(chat_config=None))

        async def stream(self):
            yield b'{"model":"fixture","input":"hello","stream":true}'

    source = Source()
    records = []

    async def policy(*args):
        return None, None, 60

    async def resolve(*args):
        return "https://fixture.invalid/responses", "fixture-key", "openai"

    def upstream(request):
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=source)

    monkeypatch.setattr(
        broker_openai, "chat_session_repo", lambda: SimpleNamespace(get_session=lambda _: SimpleNamespace())
    )
    monkeypatch.setattr(broker_openai, "_check_agent_policy", policy)
    monkeypatch.setattr(broker_openai, "resolve_upstream", resolve)
    monkeypatch.setattr(broker, "_turn_for_row", lambda *args, **kwargs: None)
    monkeypatch.setattr(broker, "_completion_context", lambda *args, **kwargs: SimpleNamespace(workload="test"))
    monkeypatch.setattr(broker, "_record_llm_health", lambda *args: None)
    monkeypatch.setattr(broker, "_record_completion", lambda **kwargs: records.append(kwargs))
    monkeypatch.setattr(broker_openai.otel, "is_enabled", lambda: False)

    async def run():
        disconnect = asyncio.Event()
        blocked_send = asyncio.Event()

        async def receive():
            await disconnect.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            fails = (outcome == "start_disconnect" and message["type"] == "http.response.start") or (
                outcome == "body_disconnect" and message["type"] == "http.response.body"
            )
            if fails:
                if spec_version == "2.4":
                    raise OSError("Client disconnected")
                disconnect.set()
                await blocked_send.wait()

        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            monkeypatch.setattr(broker, "_upstream_client", lambda: client)
            response = await broker_openai.proxy(Request(), {"scope": "main", "session_id": "fixture"}, "responses")
            call = response({"type": "http", "asgi": {"spec_version": spec_version}}, receive, send)
            if spec_version == "2.4" and outcome != "complete":
                with pytest.raises(ClientDisconnect):
                    await asyncio.wait_for(call, 2)
            else:
                await asyncio.wait_for(call, 2)
            assert source.closed == 1
            assert len(records) == 1

    asyncio.run(run())
    assert source.closed == 1
    assert len(records) == 1
    assert records[0]["stream_ended_by"] == ("upstream" if outcome == "complete" else "client")
    assert records[0]["summary"].stream_complete is (outcome == "complete")
    if outcome == "start_disconnect":
        assert source.chunks == 0
    elif outcome == "complete":
        assert records[0]["usage"]["input_tokens"] == 3
        assert records[0]["usage"]["output_tokens"] == 2


@pytest.mark.parametrize("path", ["responses", "chat/completions"])
def test_openai_broker_requires_instance_opt_in(monkeypatch, path):
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app import instance_config
    from app.api import broker, broker_openai

    monkeypatch.setattr(instance_config, "feature_enabled", lambda *keys, **kwargs: False)
    monkeypatch.setattr(broker_openai, "chat_session_repo", lambda: SimpleNamespace(get_session=lambda session_id: None))
    app = FastAPI()
    app.include_router(broker_openai.router)
    app.dependency_overrides[broker.require_broker_ticket] = lambda: {"scope": "main", "session_id": "chat_test"}
    response = TestClient(app).post(f"/api/broker/openai/v1/{path}", json={"model": "gpt-test", "input": "hello"})
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "native_agent_runtime_disabled"

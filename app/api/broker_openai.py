from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import anyio
import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from starlette.requests import ClientDisconnect
from starlette.types import Receive, Scope, Send

from app.api import broker
from app.api.broker_agent_policy import (
    cached_month_total,
    check_budget,
    check_model_value,
    check_run_budget,
    mark_run_budget_refused,
    run_budget_state,
    usage_accumulator,
)
from app.chat.turn_usage import add_turn_usage
from src.observability import otel
from src.repositories import chat_session_repo, system_secrets_repo

def require_native_agent_runtime() -> None:
    """Router dependency: the OpenAI harness surfaces exist only where the
    ``native_agent_runtime`` switch (``features.native_agent_runtime``) is
    on. Resolved per request through the switch registry, so an admin's
    save in ``/admin/server-config`` applies to the next call."""
    from app.switches import switch_value

    if not switch_value("native_agent_runtime"):
        raise HTTPException(404, detail={"code": "native_agent_runtime_disabled"})


router = APIRouter(
    prefix="/api/broker/openai", tags=["broker"], dependencies=[Depends(require_native_agent_runtime)]
)
logger = logging.getLogger(__name__)
SECRET_NAME = "chat/openai_api_key"
MAX_BODY_BYTES = 8 * 1024 * 1024
REQUEST_FIELDS = frozenset(
    {
        "model",
        "input",
        "instructions",
        "tools",
        "tool_choice",
        "parallel_tool_calls",
        "text",
        "reasoning",
        "max_output_tokens",
        "max_tool_calls",
        "temperature",
        "top_p",
        "stream",
        "stream_options",
        "store",
        "background",
        "include",
        "metadata",
        "truncation",
        "service_tier",
        "prompt_cache_key",
        "prompt_cache_retention",
        "safety_identifier",
        "user",
        "context_management",
        "previous_response_id",
        "conversation",
        "prompt",
    }
)


def prepare_request(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict) or not isinstance(body.get("model"), str) or not body["model"].strip():
        raise HTTPException(400, detail={"code": "openai_model_required"})
    if set(body) - REQUEST_FIELDS:
        raise HTTPException(400, detail={"code": "openai_request_field_not_supported"})
    if any(body.get(key) is not None for key in ("previous_response_id", "conversation", "prompt")):
        raise HTTPException(400, detail={"code": "openai_remote_state_not_allowed"})
    if body.get("background"):
        raise HTTPException(400, detail={"code": "openai_background_not_allowed"})
    tools = body.get("tools", [])
    if not isinstance(tools, list):
        raise HTTPException(400, detail={"code": "openai_tools_invalid"})
    for tool in tools:
        if not isinstance(tool, dict):
            raise HTTPException(400, detail={"code": "openai_tools_invalid"})
        kind = tool.get("type")
        if kind in ("function", "custom", "apply_patch"):
            continue
        if kind == "shell" and tool.get("environment") == {"type": "local"}:
            continue
        raise HTTPException(400, detail={"code": "openai_hosted_tool_not_allowed"})
    inputs = body.get("input", [])
    if isinstance(inputs, list):
        for item in inputs:
            if not isinstance(item, dict):
                raise HTTPException(400, detail={"code": "openai_input_invalid"})
            if item.get("type") == "item_reference":
                raise HTTPException(400, detail={"code": "openai_remote_state_not_allowed"})
            if item.get("type", "message") not in {
                "message",
                "function_call",
                "function_call_output",
                "custom_tool_call",
                "custom_tool_call_output",
                "reasoning",
                "compaction",
                "shell_call",
                "shell_call_output",
                "apply_patch_call",
                "apply_patch_call_output",
            }:
                raise HTTPException(400, detail={"code": "openai_input_type_not_supported"})
            content = item.get("content", item.get("output", []))
            if not isinstance(content, list):
                continue
            for part in content:
                if not isinstance(part, dict):
                    continue
                if part.get("file_id") or part.get("file_url"):
                    raise HTTPException(400, detail={"code": "openai_remote_file_not_allowed"})
                if part.get("type") == "input_image" and not str(part.get("image_url", "")).startswith("data:"):
                    raise HTTPException(400, detail={"code": "openai_remote_file_not_allowed"})
    elif not isinstance(inputs, str):
        raise HTTPException(400, detail={"code": "openai_input_invalid"})
    return {**body, "store": False, "background": False}


class ResponseUsage:
    def __init__(self, model: str):
        self.tokens: dict[str, Any] | None = None
        self.summary = otel.CompletionSummary(model=model, stream_complete=False)
        self._buffer = bytearray()
        self._dropping = False
        self.truncated = False

    def accept(self, body: Any) -> None:
        if not isinstance(body, dict):
            return
        kind = body.get("type")
        if kind == "error":
            error = body.get("code") or "upstream_error"
            self.summary.stream_error_type = (
                error if isinstance(error, str) and broker._ERROR_TYPE_TOKEN.fullmatch(error) else "upstream_error"
            )
            return
        response = body.get("response", body)
        if not isinstance(response, dict):
            return
        if isinstance(response.get("model"), str):
            self.summary.model = response["model"]
        status = response.get("status")
        if status in ("completed", "incomplete", "failed", "cancelled"):
            self.summary.stream_complete = status == "completed"
            self.summary.stop_reason = status
        if status == "failed":
            error = response.get("error") or {}
            code = error.get("code") if isinstance(error, dict) else None
            self.summary.stream_error_type = (
                code if isinstance(code, str) and broker._ERROR_TYPE_TOKEN.fullmatch(code) else "upstream_error"
            )
        usage = response.get("usage")
        if not isinstance(usage, dict):
            return
        details = usage.get("input_tokens_details") or {}
        values = [
            usage.get("input_tokens", 0),
            usage.get("output_tokens", 0),
            details.get("cached_tokens", 0) if isinstance(details, dict) else 0,
        ]
        if any(not isinstance(value, int) or isinstance(value, bool) or value < 0 for value in values):
            return
        inputs, outputs, cached = values
        self.tokens = {
            "model": self.summary.model,
            "input_tokens": max(inputs - cached, 0),
            "output_tokens": outputs,
            "cache_read_tokens": min(cached, inputs),
            "cache_creation_tokens": 0,
        }

    def feed(self, chunk: bytes) -> None:
        for part in chunk.splitlines(keepends=True):
            ended = part.endswith(b"\n")
            if not self._dropping:
                if len(self._buffer) + len(part) > MAX_BODY_BYTES:
                    self._buffer.clear()
                    self._dropping = True
                    self.truncated = True
                else:
                    self._buffer.extend(part)
            if not ended:
                continue
            if not self._dropping and self._buffer.startswith(b"data:"):
                try:
                    payload = bytes(self._buffer[5:]).strip()
                    if payload == b"[DONE]":
                        self.done()
                    else:
                        self.accept(json.loads(payload))
                except (ValueError, RecursionError):
                    pass
            self._buffer.clear()
            self._dropping = False

    def done(self) -> None:
        pass


class ChatCompletionUsage(ResponseUsage):
    def __init__(self, model: str, *, stream: bool):
        super().__init__(model)
        self.streaming = stream

    def accept(self, body: Any) -> None:
        if not isinstance(body, dict):
            return
        if body.get("error"):
            self.summary.stream_error_type = "upstream_error"
        if isinstance(body.get("model"), str):
            self.summary.model = body["model"]
        for choice in body.get("choices") or []:
            if isinstance(choice, dict) and choice.get("finish_reason"):
                self.summary.stop_reason = str(choice["finish_reason"])
                if not self.streaming:
                    self.done()
        usage = body.get("usage")
        if isinstance(usage, dict):
            super().accept(
                {
                    "usage": {
                        "input_tokens": usage.get("prompt_tokens", 0),
                        "output_tokens": usage.get("completion_tokens", 0),
                        "input_tokens_details": usage.get("prompt_tokens_details") or {},
                    }
                }
            )

    def done(self) -> None:
        self.summary.stream_complete = bool(self.summary.stop_reason) and not self.summary.stream_error_type


def prepare_chat_request(body: Any) -> dict[str, Any]:
    fields = {
        "model",
        "messages",
        "tools",
        "tool_choice",
        "parallel_tool_calls",
        "response_format",
        "reasoning_effort",
        "max_tokens",
        "max_completion_tokens",
        "temperature",
        "top_p",
        "stream",
        "stream_options",
        "store",
        "metadata",
        "frequency_penalty",
        "presence_penalty",
        "stop",
        "seed",
        "service_tier",
        "verbosity",
    }
    if not isinstance(body, dict) or set(body) - fields:
        raise HTTPException(400, detail={"code": "openai_request_field_not_supported"})
    if not isinstance(body.get("messages"), list):
        raise HTTPException(400, detail={"code": "openai_messages_required"})
    prepare_request({"model": body.get("model"), "input": body["messages"], "tools": body.get("tools", [])})
    for tool in body.get("tools", []):
        if tool.get("type") != "function":
            raise HTTPException(400, detail={"code": "openai_tool_type_not_supported"})
    for message in body["messages"]:
        content = message.get("content")
        if isinstance(content, list):
            for part in content:
                if not isinstance(part, dict) or part.get("type") not in {"text", "image_url"}:
                    raise HTTPException(400, detail={"code": "openai_content_type_not_supported"})
                if part.get("type") == "image_url":
                    image = part.get("image_url")
                    if not isinstance(image, dict) or not str(image.get("url", "")).startswith("data:"):
                        raise HTTPException(400, detail={"code": "openai_remote_file_not_allowed"})
    result = {**body, "store": False}
    if body.get("stream"):
        result["stream_options"] = {"include_usage": True}
    return result


async def resolve_upstream(api: str) -> tuple[str, str, str]:
    from app.auth.vertex_gcp import VertexAuthError, get_vertex_access_token
    from app.instance_config import get_value
    from app.secrets_vault import VaultKeyInvalidError, VaultKeyNotConfiguredError
    from connectors.llm.vertex_provider import invalid_vertex_setting, vertex_api_base

    settings = get_value("chat", "llm", default={})
    if not isinstance(settings, dict):
        raise HTTPException(503, detail={"code": "openai_provider_invalid"})
    if api != settings.get("api", "responses"):
        raise HTTPException(409, detail={"code": "openai_api_not_configured"})
    provider = settings.get("provider", "anthropic")
    if provider == "vertex":
        if api != "chat_completions":
            raise HTTPException(409, detail={"code": "vertex_requires_chat_completions"})
        vertex = settings.get("vertex") or {}
        if not isinstance(vertex, dict):
            raise HTTPException(503, detail={"code": "vertex_config_invalid"})
        project = str(vertex.get("project_id") or "").strip()
        region = str(vertex.get("region") or "").strip().lower()
        if invalid_vertex_setting(project, region):
            raise HTTPException(503, detail={"code": "vertex_config_invalid"})
        try:
            key = await asyncio.to_thread(get_vertex_access_token)
        except VertexAuthError:
            raise HTTPException(503, detail={"code": "vertex_credentials_unavailable"}) from None
        url = f"{vertex_api_base(region)}/v1/projects/{project}/locations/{region}/endpoints/openapi/chat/completions"
        return url, key, "vertex"
    if provider != "openai":
        raise HTTPException(503, detail={"code": "openai_provider_invalid"})
    try:
        key = await asyncio.to_thread(lambda: system_secrets_repo().get(SECRET_NAME))
    except (VaultKeyInvalidError, VaultKeyNotConfiguredError):
        raise HTTPException(503, detail={"code": "vault_key_unavailable"}) from None
    if not key:
        raise HTTPException(503, detail={"code": "openai_key_missing"}, headers={"x-should-retry": "false"})
    path = "chat/completions" if api == "chat_completions" else "responses"
    return f"https://api.openai.com/v1/{path}", key, "openai"


async def _request_body(request: Request, api: str) -> dict[str, Any]:
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BODY_BYTES:
            raise HTTPException(413, detail={"code": "openai_request_too_large"})
        body.extend(chunk)
    try:
        return (prepare_chat_request if api == "chat_completions" else prepare_request)(json.loads(body))
    except (ValueError, RecursionError):
        raise HTTPException(400, detail={"code": "openai_request_invalid"}) from None


async def _check_agent_policy(request: Request, row: dict, session: Any) -> tuple[dict | None, str | None, int]:
    agent, caller = await asyncio.to_thread(broker._agent_and_caller_for_ticket, row, session)
    config = getattr(request.app.state, "chat_config", None)
    ttl = getattr(config, "agent_api_budget_cache_ttl_s", 60)
    if agent is None:
        return agent, caller, ttl
    if agent.get("token_budget_monthly") is not None:
        total = await asyncio.to_thread(cached_month_total, agent["id"], ttl)
        error = check_budget(agent, total)
        if error:
            raise HTTPException(429, detail={"code": error}, headers={"x-should-retry": "false"})
    state = await asyncio.to_thread(run_budget_state, agent["id"], row.get("session_id"))
    error = check_run_budget(state)
    if error:
        await asyncio.to_thread(mark_run_budget_refused, row.get("session_id"))
        raise HTTPException(429, detail={"code": error}, headers={"x-should-retry": "false"})
    return agent, caller, ttl


@router.post("/v1/responses")
async def responses(request: Request, row: dict = Depends(broker.require_broker_ticket)) -> Response:
    return await proxy(request, row, "responses")


@router.post("/v1/chat/completions")
async def chat_completions(request: Request, row: dict = Depends(broker.require_broker_ticket)) -> Response:
    return await proxy(request, row, "chat_completions")


class _BrokerStreamingResponse(StreamingResponse):
    def __init__(self, *args, finalize: Callable[[], Awaitable[None]], **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._finalize = finalize

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                try:
                    await self.body_iterator.aclose()
                finally:
                    await self._finalize()


async def proxy(request: Request, row: dict, api: str) -> Response:
    broker._require_scope(row, "main")
    session = await asyncio.to_thread(lambda: chat_session_repo().get_session(row["session_id"]))
    if session is None:
        raise HTTPException(401, detail="ticket_session_gone")
    try:
        body = await _request_body(request, api)
    except ClientDisconnect:
        return Response(status_code=499)
    agent, caller, ttl = await _check_agent_policy(request, row, session)
    config = getattr(request.app.state, "chat_config", None)
    if agent is not None:
        error = check_model_value(body["model"], agent, getattr(config, "agent_api_utility_models", []) or [])
        if error:
            raise HTTPException(403, detail={"code": error})
    url, key, upstream_label = await resolve_upstream(api)
    turn = broker._turn_for_row(row, started_at=datetime.now(UTC))
    context = broker._completion_context(row, agent_row=agent, caller_user_id=caller, turn=turn)
    span = None
    if otel.is_enabled():
        span = otel.start_completion_span(
            upstream=upstream_label,
            model=body["model"],
            stream=bool(body.get("stream")),
            session_id=row.get("session_id"),
            ticket_scope=row.get("scope"),
            context=context,
            parent_context=otel.remote_parent_context(turn.trace_id, turn.span_id) if turn else None,
        )
    parsed = (
        ChatCompletionUsage(body["model"], stream=bool(body.get("stream")))
        if api == "chat_completions"
        else ResponseUsage(body["model"])
    )
    started = time.perf_counter()
    first_byte = None
    received = 0
    recorded = False

    def record(status: int | None, error: BaseException | None = None, ended_by: str | None = None) -> None:
        nonlocal recorded
        if recorded:
            return
        recorded = True
        if parsed.tokens:
            try:
                if agent is not None:
                    usage_accumulator.add(
                        {
                            **parsed.tokens,
                            "id": str(uuid.uuid4()),
                            "agent_id": agent["id"],
                            "user_id": agent.get("owner_user_id"),
                            "caller_user_id": caller,
                            "session_id": row["session_id"],
                        },
                        budget_ttl_s=ttl,
                    )
                if turn is not None:
                    add_turn_usage(row["session_id"], parsed.tokens)
            except Exception as exc:
                logger.warning("OpenAI usage accumulator failed: %s", type(exc).__name__, exc_info=True)
        call = broker._record_completion(
            context=context,
            span=span,
            upstream=upstream_label,
            model_requested=body["model"],
            usage=parsed.tokens,
            status_code=status,
            latency_ms=int((time.perf_counter() - started) * 1000),
            summary=parsed.summary,
            error=error,
            response_truncated=parsed.truncated,
            stream_ended_by=ended_by,
            bytes_forwarded=received,
        )
        if status == 200 and parsed.summary.stream_complete and turn is not None:
            broker._record_completion_timing(row["session_id"], started, first_byte or time.perf_counter())
        if span is not None:
            otel.end_completion_span(
                span,
                status_code=status,
                usage=parsed.tokens,
                request_body=None,
                response_body=None,
                content_type="text/event-stream" if body.get("stream") else "application/json",
                summary=parsed.summary,
                cost_usd=call.cost_usd if call else None,
                workload=context.workload,
            )

    client = broker._upstream_client()
    upstream_request = client.build_request(
        "POST",
        url,
        json=body,
        headers={"Authorization": f"Bearer {key}", "Accept-Encoding": "identity", "Content-Type": "application/json"},
    )
    try:
        response = await client.send(upstream_request, stream=True, follow_redirects=False)
    except (httpx.HTTPError, asyncio.CancelledError) as error:
        record(None, error)
        if isinstance(error, asyncio.CancelledError):
            raise
        raise HTTPException(502, detail={"code": "openai_upstream_unavailable"}) from None
    ctype = response.headers.get("content-type", "application/json")
    headers = broker._passthrough_response_headers(response)
    if 200 <= response.status_code < 300:
        broker._record_llm_health(request.app.state, response)
    if response.status_code < 300 and ctype.startswith("text/event-stream"):
        ended_by = "client"
        failure = None

        async def stream():
            nonlocal first_byte, received, ended_by, failure
            try:
                async for chunk in response.aiter_bytes():
                    if first_byte is None:
                        first_byte = time.perf_counter()
                    received += len(chunk)
                    parsed.feed(chunk)
                    yield chunk
                ended_by = "upstream"
            except httpx.HTTPError as error:
                failure = error
                ended_by = "upstream"
                raise

        async def finalize():
            try:
                await response.aclose()
            finally:
                record(response.status_code, failure, ended_by)

        return _BrokerStreamingResponse(
            stream(), finalize=finalize, status_code=response.status_code, media_type=ctype, headers=headers
        )
    output = bytearray()
    failure = None
    try:
        async for chunk in response.aiter_bytes():
            if first_byte is None:
                first_byte = time.perf_counter()
            received += len(chunk)
            if len(output) + len(chunk) > MAX_BODY_BYTES:
                parsed.truncated = True
                parsed.summary.stream_error_type = "response_too_large"
                raise HTTPException(502, detail={"code": "openai_response_too_large"})
            output.extend(chunk)
        try:
            parsed.accept(json.loads(output))
        except (ValueError, RecursionError):
            parsed.summary.stream_error_type = "invalid_response"
    except (httpx.HTTPError, asyncio.CancelledError) as error:
        failure = error
        if isinstance(error, asyncio.CancelledError):
            raise
        raise HTTPException(502, detail={"code": "openai_upstream_unavailable"}) from None
    finally:
        try:
            await response.aclose()
        finally:
            record(response.status_code, failure, ended_by="upstream")
    if response.status_code >= 300:
        broker._record_llm_health(request.app.state, httpx.Response(response.status_code, content=bytes(output)))
    return Response(content=bytes(output), status_code=response.status_code, media_type=ctype, headers=headers)


async def probe_credentials() -> dict:
    from app.chat.readiness import classify_llm_failure
    from app.instance_config import get_value
    from src.observability import llm_context, trace_generation

    settings = get_value("chat", "llm", default={})
    if not isinstance(settings, dict):
        return {"ok": False, "detail": "Configure the model service before testing the connection."}
    model = str(settings.get("model") or "").strip()
    if not model:
        return {"ok": False, "detail": "Set a default chat model before testing the connection."}
    api = str(settings.get("api") or "responses")
    try:
        url, key, provider = await resolve_upstream(api)
    except HTTPException as error:
        code = error.detail.get("code", "model_service_not_configured")
        return {"ok": False, "detail": f"Model service configuration is not ready ({code})."}
    is_chat = api == "chat_completions"
    parsed = ChatCompletionUsage(model, stream=False) if is_chat else ResponseUsage(model)
    body = (
        {"model": model, "messages": [{"role": "user", "content": "Reply OK."}], "max_tokens": 64, "store": False}
        if is_chat
        else {"model": model, "input": "Reply OK.", "max_output_tokens": 64, "store": False}
    )
    try:
        with (
            llm_context(workload="readiness"),
            trace_generation(
                provider="gcp.vertex_ai" if provider == "vertex" else "openai", model=model, purpose="probe"
            ) as capture,
        ):
            response = await broker._upstream_client().post(
                url,
                json=body,
                headers={"Authorization": f"Bearer {key}"},
                timeout=15,
                follow_redirects=False,
            )
            response.raise_for_status()
            parsed.accept(response.json())
            if parsed.tokens:
                capture.set_tokens(
                    parsed.tokens["input_tokens"],
                    parsed.tokens["output_tokens"],
                    cache_read_tokens=parsed.tokens["cache_read_tokens"],
                    cache_creation_tokens=0,
                )
    except httpx.HTTPStatusError as error:
        return {"ok": False, "detail": classify_llm_failure(error.response.status_code)["detail"]}
    except (httpx.HTTPError, ValueError):
        return {"ok": False, "detail": "The model service could not complete the test. Try again."}
    return {"ok": True, "detail": f"The model service accepted a request for {model}."}

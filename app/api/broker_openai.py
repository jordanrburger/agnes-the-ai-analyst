from __future__ import annotations

import asyncio
import collections
import json
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from starlette.requests import ClientDisconnect

from app.api.broker_agent_policy import usage_accumulator
from app.chat.turn_usage import add_turn_usage
from src.observability import otel as _otel
from src.observability.llm_record import usage_from_openai
from src.repositories import chat_session_repo

logger = logging.getLogger(__name__)

COMPLETION_PATH = "/chat/completions"
PROVIDER_LABEL = "openai_compat"
_EDGE_BYTES = 64 * 1024
_STOP_REASON = re.compile(r"[a-z][a-z0-9_]{0,63}")


def _stream_events(text: str) -> Iterator[dict[str, Any] | None]:
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line.startswith("data:"):
            continue
        payload = line[len("data:") :].strip()
        if payload == "[DONE]":
            yield None
            continue
        try:
            event = json.loads(payload)
        except ValueError:
            continue
        if isinstance(event, dict):
            yield event


def read_completion(body: bytes, content_type: str) -> tuple[dict[str, Any] | None, _otel.CompletionSummary]:
    summary = _otel.CompletionSummary()
    streamed = "text/event-stream" in (content_type or "").lower()
    events: list[dict[str, Any] | None]
    if streamed:
        events = list(_stream_events(body.decode("utf-8", errors="replace")))
    else:
        try:
            parsed = json.loads(body)
        except ValueError:
            parsed = None
        events = [parsed] if isinstance(parsed, dict) else []
    usage_block: dict[str, Any] | None = None
    done = False
    for event in events:
        if event is None:
            done = True
            continue
        model = event.get("model")
        if summary.model is None and isinstance(model, str) and model:
            summary.model = model
        if isinstance(event.get("usage"), dict):
            usage_block = event["usage"]
        choices = event.get("choices")
        for choice in choices if isinstance(choices, list) else []:
            reason = choice.get("finish_reason") if isinstance(choice, dict) else None
            if isinstance(reason, str) and _STOP_REASON.fullmatch(reason):
                summary.stop_reason = reason
        error = event.get("error")
        if streamed and isinstance(error, dict):
            kind = error.get("type")
            summary.stream_error_type = kind if isinstance(kind, str) and _STOP_REASON.fullmatch(kind) else "error"
    if streamed:
        summary.stream_complete = done or summary.stop_reason is not None
    if usage_block is None:
        return None, summary
    return {"model": summary.model, **usage_from_openai(usage_block)}, summary


def prepare_body(raw: bytes) -> tuple[bytes, str]:
    try:
        body = json.loads(raw)
    except ValueError:
        body = None
    model = body.get("model") if isinstance(body, dict) else None
    if not isinstance(body, dict) or not isinstance(model, str) or not model.strip():
        raise HTTPException(status_code=400, detail={"code": "provider_body_invalid"})
    if body.get("stream") is True:
        options = body.get("stream_options")
        if not isinstance(options, dict) or options.get("include_usage") is not True:
            body["stream_options"] = {**(options if isinstance(options, dict) else {}), "include_usage": True}
            raw = json.dumps(body).encode()
    return raw, model


async def forward_chat_completions(request: Request, row: dict[str, Any]) -> Response:
    from app.api import broker
    from app.chat import copilot_providers
    from app.chat.copilot_policy import copilot_enabled
    from app.chat.types import COPILOT_ROUTING_PROTOCOL_VERSION

    broker._require_scope(row, "main")
    session_id = row.get("session_id")
    session = await asyncio.to_thread(chat_session_repo().get_session, session_id)
    if session is None or session.relay_protocol_version != COPILOT_ROUTING_PROTOCOL_VERSION:
        raise HTTPException(status_code=403, detail={"code": "copilot_model_scope_mismatch"})
    if not await asyncio.to_thread(copilot_enabled):
        raise HTTPException(status_code=403, detail={"code": "copilot_routing_unavailable"})
    try:
        raw_body = await request.body()
    except ClientDisconnect:
        return Response(status_code=499)
    body, model = prepare_body(raw_body)
    agent_row, caller_user_id = await asyncio.to_thread(broker._agent_and_caller_for_ticket, row, session)
    pinned = agent_row.get("model") if agent_row is not None else None
    allowed = (
        pinned.strip()
        if isinstance(pinned, str) and pinned.strip()
        else await asyncio.to_thread(copilot_providers.default_model, session.surface)
    )
    retired = agent_row is not None and agent_row.get("deleted_at") is not None
    model_error = "model_not_allowed" if retired or model != allowed else None
    if agent_row is None and model_error:
        raise HTTPException(status_code=403, detail={"code": model_error})
    budget_headers = (
        await broker._agent_policy_gate(
            row, agent_row, session, getattr(request.app.state, "chat_config", None), model_error
        )
        if agent_row is not None
        else {}
    )
    try:
        target = await asyncio.to_thread(copilot_providers.resolve, model)
    except copilot_providers.ChatProviderUnavailable as exc:
        logger.warning("broker: chat model provider unavailable (%s): %s", exc.code, exc)
        raise HTTPException(
            status_code=503,
            detail={"code": exc.code, "message": "The provider of this model is not set up on this instance."},
        ) from exc

    turn = broker._turn_for_row(row, started_at=datetime.now(UTC))
    context = broker._completion_context(row, agent_row=agent_row, caller_user_id=caller_user_id, turn=turn)
    record_started = time.monotonic()
    forward_started = time.perf_counter()

    def record(usage: dict[str, Any] | None, summary: _otel.CompletionSummary, **outcome: Any) -> None:
        broker._record_completion(
            context=context,
            span=None,
            upstream=target.name,
            provider=PROVIDER_LABEL,
            external_rates=True,
            model_requested=model,
            usage=usage,
            latency_ms=int((time.monotonic() - record_started) * 1000),
            summary=summary,
            **outcome,
        )

    def account(usage: dict[str, Any] | None) -> None:
        if not usage:
            return
        try:
            if session_id:
                add_turn_usage(session_id, usage, turn_id=context.turn_id)
            if agent_row is not None:
                usage_accumulator.add(
                    {
                        **usage,
                        "id": str(uuid.uuid4()),
                        "agent_id": agent_row["id"],
                        "user_id": agent_row.get("owner_user_id"),
                        "caller_user_id": caller_user_id,
                        "session_id": session_id,
                    }
                )
        except Exception:
            logger.exception("llm usage recording failed for session %s", session_id)

    client = broker._upstream_client()
    upstream_request = client.build_request(
        "POST",
        target.base_url + COMPLETION_PATH,
        content=body,
        headers={
            "Content-Type": "application/json",
            "Accept": request.headers.get("accept") or "application/json",
            "Accept-Encoding": "identity",
            "Authorization": f"Bearer {target.api_key}",
        },
    )
    try:
        resp = await client.send(upstream_request, stream=True)
    except httpx.TransportError as exc:
        logger.warning("broker: chat model provider %s is unreachable (%s)", target.name, type(exc).__name__)
        record(None, _otel.CompletionSummary(), status_code=None, error=exc)
        raise HTTPException(
            status_code=503,
            detail={
                "code": "llm_upstream_unreachable",
                "message": "The provider of this model is temporarily unreachable. Try again in a minute.",
            },
            headers={"Retry-After": "30"},
        ) from exc
    except BaseException as exc:
        record(None, _otel.CompletionSummary(), status_code=None, error=exc)
        raise

    content_type = resp.headers.get("content-type", "")
    upstream_head_at = time.perf_counter()

    def timing(first_byte_at: float | None) -> None:
        if session_id:
            broker._record_completion_timing(
                session_id, forward_started, first_byte_at or upstream_head_at, turn_id=context.turn_id
            )

    if 200 <= resp.status_code < 300 and content_type.startswith("text/event-stream"):
        return StreamingResponse(
            _passthrough(resp, content_type, record=record, account=account, timing=timing),
            status_code=resp.status_code,
            media_type=content_type,
            headers=broker._passthrough_response_headers(resp) or None,
        )

    try:
        await resp.aread()
    except BaseException as exc:
        record(None, _otel.CompletionSummary(), status_code=resp.status_code, error=exc)
        raise
    finally:
        await resp.aclose()
    usage, summary = (
        read_completion(resp.content, content_type) if resp.status_code == 200 else (None, _otel.CompletionSummary())
    )
    account(usage)
    if resp.status_code == 200:
        timing(None)
    refusal = broker._upstream_error_type(resp.content) if resp.status_code >= 400 else None
    if resp.status_code >= 400:
        logger.warning(
            "broker: chat model provider %s refused a completion (status %s, %s)",
            target.name,
            resp.status_code,
            refusal or "unclassified",
        )
    record(
        usage,
        summary,
        status_code=resp.status_code,
        upstream_error_type=refusal,
        upstream_error_reason=(
            broker._upstream_error_reason(resp.content, resp.status_code, refusal) if resp.status_code >= 400 else None
        ),
    )
    return broker._to_response(resp, budget_headers)


async def _passthrough(
    resp: httpx.Response,
    content_type: str,
    *,
    record: Callable[..., None],
    account: Callable[[dict[str, Any] | None], None],
    timing: Callable[[float | None], None],
) -> AsyncIterator[bytes]:
    head = bytearray()
    tail: collections.deque[bytes] = collections.deque()
    tail_bytes = 0
    forwarded = 0
    first_byte_at: float | None = None
    exhausted = False
    upstream_failed = False
    try:
        async for chunk in resp.aiter_bytes():
            if first_byte_at is None:
                first_byte_at = time.perf_counter()
            forwarded += len(chunk)
            if len(head) < _EDGE_BYTES:
                head.extend(chunk[: _EDGE_BYTES - len(head)])
            tail.append(chunk)
            tail_bytes += len(chunk)
            while len(tail) > 1 and tail_bytes - len(tail[0]) >= _EDGE_BYTES:
                tail_bytes -= len(tail.popleft())
            yield chunk
        exhausted = True
    except httpx.HTTPError:
        upstream_failed = True
        raise
    finally:
        await resp.aclose()
        truncated = forwarded > _EDGE_BYTES
        mirrored = bytes(head) + b"\n" + b"".join(tail) if truncated else bytes(head)
        usage, summary = read_completion(mirrored, content_type)
        account(usage)
        record(
            usage,
            summary,
            status_code=resp.status_code,
            response_truncated=truncated,
            stream_ended_by="upstream" if exhausted or upstream_failed else "client",
            bytes_forwarded=forwarded,
        )
        if exhausted:
            timing(first_byte_at)


def build_router(require_ticket: Callable[..., dict[str, Any]]) -> APIRouter:
    router = APIRouter(prefix="/openai")

    async def chat_completions(request: Request, row: dict[str, Any] = Depends(require_ticket)) -> Response:
        """Forward one Chat Completions call of a Copilot chat session to the named provider that lists its model."""
        return await forward_chat_completions(request, row)

    router.add_api_route(
        COMPLETION_PATH,
        chat_completions,
        methods=["POST"],
        operation_id="broker_openai_chat_completions",
        response_class=StreamingResponse,
        responses={
            200: {
                "description": "The provider's completion, passed through as it arrives",
                "content": {"text/event-stream": {}},
            }
        },
    )
    return router

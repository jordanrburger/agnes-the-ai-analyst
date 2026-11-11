from __future__ import annotations

import asyncio
import collections
import json
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from starlette.requests import ClientDisconnect

from app.api.broker_agent_policy import usage_accumulator
from app.chat.copilot_policy import OPENAI_COMPLETIONS_WIRE, OPENAI_RESPONSES_WIRE
from app.chat.turn_usage import add_turn_usage
from src.observability import otel as _otel
from src.observability.llm_record import usage_from_openai, usage_from_openai_responses
from src.repositories import chat_session_repo

logger = logging.getLogger(__name__)

COMPLETION_PATH = "/chat/completions"
RESPONSES_PATH = "/responses"
_EDGE_BYTES = 64 * 1024
_EVENT_BYTES = 16 * 1024 * 1024
_STOP_REASON = re.compile(r"[a-z][a-z0-9_]{0,63}")
_RESPONSE_ENDS = frozenset({"response.completed", "response.incomplete", "response.failed"})
_RESPONSE_EVENTS = frozenset(name.encode() for name in _RESPONSE_ENDS | {"error"})
_UNSIGNED_THOUGHT = "skip_thought_signature_validator"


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


def _reason(*values: Any) -> str | None:
    return next((value for value in values if isinstance(value, str) and _STOP_REASON.fullmatch(value)), None)


def _read_response(response: Any, summary: _otel.CompletionSummary) -> dict[str, Any] | None:
    if not isinstance(response, dict):
        return None
    model = response.get("model")
    if isinstance(model, str) and model:
        summary.model = model
    status = response.get("status")
    details = response.get("incomplete_details")
    summary.stop_reason = _reason(details.get("reason") if isinstance(details, dict) else None, status)
    if status == "failed":
        error = response.get("error")
        summary.stream_error_type = _reason(error.get("code") if isinstance(error, dict) else None) or "error"
    usage = response.get("usage")
    if not isinstance(usage, dict):
        return None
    return {"model": summary.model, **usage_from_openai_responses(usage)}


def read_response(body: bytes, content_type: str) -> tuple[dict[str, Any] | None, _otel.CompletionSummary]:
    if "text/event-stream" in (content_type or "").lower():
        stream = ResponseStream()
        stream.feed(body)
        usage, summary, _ = stream.finish()
        return usage, summary
    summary = _otel.CompletionSummary()
    try:
        parsed = json.loads(body)
    except ValueError:
        parsed = None
    return _read_response(parsed, summary), summary


class CompletionStream:
    def __init__(self, content_type: str) -> None:
        self.content_type = content_type
        self.head = bytearray()
        self.tail: collections.deque[bytes] = collections.deque()
        self.tail_bytes = 0
        self.forwarded = 0

    def feed(self, chunk: bytes) -> None:
        self.forwarded += len(chunk)
        if len(self.head) < _EDGE_BYTES:
            self.head.extend(chunk[: _EDGE_BYTES - len(self.head)])
        self.tail.append(chunk)
        self.tail_bytes += len(chunk)
        while len(self.tail) > 1 and self.tail_bytes - len(self.tail[0]) >= _EDGE_BYTES:
            self.tail_bytes -= len(self.tail.popleft())

    def finish(self) -> tuple[dict[str, Any] | None, _otel.CompletionSummary, bool]:
        truncated = self.forwarded > _EDGE_BYTES
        mirrored = bytes(self.head) + b"\n" + b"".join(self.tail) if truncated else bytes(self.head)
        usage, summary = read_completion(mirrored, self.content_type)
        return usage, summary, truncated


class ResponseStream:
    def __init__(self) -> None:
        self.line = bytearray()
        self.oversized = False
        self.event: bytes | None = None
        self.usage: dict[str, Any] | None = None
        self.summary = _otel.CompletionSummary(stream_complete=False)
        self.truncated = False

    def feed(self, chunk: bytes) -> None:
        start = 0
        while (end := chunk.find(b"\n", start)) >= 0:
            self._extend(chunk[start:end])
            self._close_line()
            start = end + 1
        self._extend(chunk[start:])

    def _extend(self, part: bytes) -> None:
        if self.oversized or not part:
            return
        if len(self.line) + len(part) > _EVENT_BYTES:
            self.oversized = True
            self.line.clear()
        else:
            self.line.extend(part)

    def _close_line(self) -> None:
        line, oversized = bytes(self.line).strip(), self.oversized
        self.line.clear()
        self.oversized = False
        watched = self.event is None or self.event in _RESPONSE_EVENTS
        if oversized:
            self.truncated = self.truncated or watched
            return
        if not line:
            self.event = None
            return
        if line.startswith(b"event:"):
            self.event = line[len(b"event:") :].strip()
            return
        if not watched or not line.startswith(b"data:"):
            return
        try:
            event = json.loads(line[len(b"data:") :])
        except ValueError:
            return
        kind = event.get("type") if isinstance(event, dict) else None
        if kind == "error":
            self.summary.stream_error_type = _reason(event.get("code")) or "error"
        elif kind in _RESPONSE_ENDS:
            self.summary.stream_complete = True
            self.usage = _read_response(event.get("response"), self.summary) or self.usage

    def finish(self) -> tuple[dict[str, Any] | None, _otel.CompletionSummary, bool]:
        self._close_line()
        return self.usage, self.summary, self.truncated


def _request_body(raw: bytes) -> tuple[dict[str, Any], str]:
    try:
        body = json.loads(raw)
    except ValueError:
        body = None
    model = body.get("model") if isinstance(body, dict) else None
    if not isinstance(body, dict) or not isinstance(model, str) or not model.strip():
        raise HTTPException(status_code=400, detail={"code": "provider_body_invalid"})
    return body, model


def prepare_body(raw: bytes) -> tuple[bytes, str]:
    body, model = _request_body(raw)
    if body.get("stream") is True:
        options = body.get("stream_options")
        if not isinstance(options, dict) or options.get("include_usage") is not True:
            body["stream_options"] = {**(options if isinstance(options, dict) else {}), "include_usage": True}
            raw = json.dumps(body).encode()
    return raw, model


def prepare_response_body(raw: bytes) -> tuple[bytes, str]:
    body, model = _request_body(raw)
    if body.get("store") is not False:
        body["store"] = False
        raw = json.dumps(body).encode()
    return raw, model


def vertex_body(raw: bytes, model: str) -> bytes:
    body = json.loads(raw)
    body["model"] = model
    messages = body.get("messages")
    for message in messages if isinstance(messages, list) and model.startswith("google/") else []:
        calls = message.get("tool_calls") if isinstance(message, dict) else None
        first = calls[0] if isinstance(calls, list) and calls else None
        if not isinstance(first, dict):
            continue
        extra = first.get("extra_content")
        extra = extra if isinstance(extra, dict) else {}
        google = extra.get("google")
        google = google if isinstance(google, dict) else {}
        if not google.get("thought_signature"):
            first["extra_content"] = {**extra, "google": {**google, "thought_signature": _UNSIGNED_THOUGHT}}
    return json.dumps(body).encode()


@dataclass(frozen=True)
class _Wire:
    path: str
    prepare: Callable[[bytes], tuple[bytes, str]]
    read: Callable[[bytes, str], tuple[dict[str, Any] | None, _otel.CompletionSummary]]
    stream: Callable[[str], CompletionStream | ResponseStream]


_WIRES = {
    OPENAI_COMPLETIONS_WIRE: _Wire(COMPLETION_PATH, prepare_body, read_completion, CompletionStream),
    OPENAI_RESPONSES_WIRE: _Wire(
        RESPONSES_PATH, prepare_response_body, read_response, lambda content_type: ResponseStream()
    ),
}


async def forward(request: Request, row: dict[str, Any], wire: str) -> Response:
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
    served = _WIRES[wire]
    body, model = served.prepare(raw_body)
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
    if target.wire != wire:
        raise HTTPException(status_code=403, detail={"code": "model_not_allowed"})
    if target.kind == "vertex":
        body = vertex_body(body, target.model)

    def listed(usage: dict[str, Any] | None, summary: _otel.CompletionSummary | None = None) -> None:
        if usage and usage.get("model") == target.model:
            usage["model"] = model
        if summary is not None and summary.model == target.model:
            summary.model = model

    turn = broker._turn_for_row(row, started_at=datetime.now(UTC))
    context = broker._completion_context(row, agent_row=agent_row, caller_user_id=caller_user_id, turn=turn)
    record_started = time.monotonic()
    forward_started = time.perf_counter()

    def record(usage: dict[str, Any] | None, summary: _otel.CompletionSummary, **outcome: Any) -> None:
        listed(usage, summary)
        broker._record_completion(
            context=context,
            span=None,
            upstream=target.name,
            provider=target.kind,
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
        listed(usage)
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
        target.base_url + served.path,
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
            _passthrough(resp, served.stream(content_type), record=record, account=account, timing=timing),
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
        served.read(resp.content, content_type) if resp.status_code == 200 else (None, _otel.CompletionSummary())
    )
    account(usage)
    if resp.status_code == 200:
        timing(None)
    if target.kind == "vertex" and resp.status_code == 401:
        from app.auth.vertex_gcp import clear_token_cache

        clear_token_cache()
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
    stream: CompletionStream | ResponseStream,
    *,
    record: Callable[..., None],
    account: Callable[[dict[str, Any] | None], None],
    timing: Callable[[float | None], None],
) -> AsyncIterator[bytes]:
    forwarded = 0
    first_byte_at: float | None = None
    exhausted = False
    upstream_failed = False
    try:
        async for chunk in resp.aiter_bytes():
            if first_byte_at is None:
                first_byte_at = time.perf_counter()
            forwarded += len(chunk)
            stream.feed(chunk)
            yield chunk
        exhausted = True
    except httpx.HTTPError:
        upstream_failed = True
        raise
    finally:
        await resp.aclose()
        usage, summary, truncated = stream.finish()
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
        return await forward(request, row, OPENAI_COMPLETIONS_WIRE)

    async def responses(request: Request, row: dict[str, Any] = Depends(require_ticket)) -> Response:
        """Forward one Responses call of a Copilot chat session to the OpenAI named provider that lists its model."""
        return await forward(request, row, OPENAI_RESPONSES_WIRE)

    for path, endpoint, operation_id in (
        (COMPLETION_PATH, chat_completions, "broker_openai_chat_completions"),
        (RESPONSES_PATH, responses, "broker_openai_responses"),
    ):
        router.add_api_route(
            path,
            endpoint,
            methods=["POST"],
            operation_id=operation_id,
            response_class=StreamingResponse,
            responses={
                200: {
                    "description": "The provider's completion, passed through as it arrives",
                    "content": {"text/event-stream": {}},
                }
            },
        )
    return router

from __future__ import annotations

import asyncio
import collections
import json
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from starlette.requests import ClientDisconnect

from app.api import broker_answer_cap
from app.api.broker_agent_policy import usage_accumulator
from app.chat.copilot_policy import OPENAI_COMPLETIONS_WIRE, OPENAI_RESPONSES_WIRE
from app.chat.turn_usage import add_turn_usage
from app.middleware.request_id import preserve_error_body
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


Capture = Callable[[Any], Any]


class CompletionParts:
    def __init__(self) -> None:
        self.message_id: Any = None
        self.text: list[str] = []
        self.chars = 0
        self.tool_ids: list[str] = []
        self.finished = False

    def read(self, event: dict[str, Any]) -> None:
        if self.message_id is None:
            self.message_id = event.get("id")
        choices = event.get("choices")
        for choice in choices if isinstance(choices, list) else []:
            if not isinstance(choice, dict):
                continue
            self.finished = self.finished or bool(choice.get("finish_reason"))
            message = choice.get("delta") if isinstance(choice.get("delta"), dict) else choice.get("message")
            if not isinstance(message, dict):
                continue
            content = message.get("content")
            if isinstance(content, str) and content and self.chars <= _otel._RESPONSE_TEXT_MAX_CHARS:
                self.text.append(content)
                self.chars += len(content)
            calls = message.get("tool_calls")
            for call in calls if isinstance(calls, list) else []:
                ident = call.get("id") if isinstance(call, dict) else None
                if isinstance(ident, str) and ident and ident not in self.tool_ids:
                    self.tool_ids.append(ident)

    def provenance(self, model: Any, complete: bool) -> dict[str, Any]:
        text = "".join(self.text)
        blocks = [{"type": "text", "text": text}] if text else []
        blocks += [{"type": "tool_use", "id": ident} for ident in self.tool_ids]
        return _otel._response_provenance(self.message_id, model, blocks, complete and self.finished)


def read_completion(
    body: bytes, content_type: str, capture: Capture | None = None
) -> tuple[dict[str, Any] | None, _otel.CompletionSummary]:
    summary = _otel.CompletionSummary()
    streamed = "text/event-stream" in (content_type or "").lower()
    parts = CompletionParts()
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
        parts.read(event)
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
    if capture is not None:
        summary.response_provenance = parts.provenance(capture(summary.model), True)
    if usage_block is None:
        return None, summary
    return {"model": summary.model, **usage_from_openai(usage_block)}, summary


def _reason(*values: Any) -> str | None:
    return next((value for value in values if isinstance(value, str) and _STOP_REASON.fullmatch(value)), None)


def _response_blocks(output: Any) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for entry in output if isinstance(output, list) else [None]:
        item: dict[str, Any] = entry if isinstance(entry, dict) else {}
        kind = item.get("type")
        if kind == "function_call":
            blocks.append({"type": "tool_use", "id": item.get("call_id")})
        elif kind == "reasoning":
            blocks.append({"type": "thinking"})
        elif kind == "message" and isinstance(item.get("content"), list):
            for part in item["content"]:
                written = isinstance(part, dict) and part.get("type") == "output_text"
                blocks.append({"type": "text", "text": part.get("text")} if written else {})
        else:
            blocks.append({})
    return blocks


def _read_response(
    response: Any, summary: _otel.CompletionSummary, capture: Capture | None = None
) -> dict[str, Any] | None:
    if not isinstance(response, dict):
        return None
    model = response.get("model")
    if isinstance(model, str) and model:
        summary.model = model
    status = response.get("status")
    if capture is not None:
        summary.response_provenance = _otel._response_provenance(
            response.get("id"), capture(summary.model), _response_blocks(response.get("output")), status == "completed"
        )
    details = response.get("incomplete_details")
    summary.stop_reason = _reason(details.get("reason") if isinstance(details, dict) else None, status)
    if status == "failed":
        error = response.get("error")
        summary.stream_error_type = _reason(error.get("code") if isinstance(error, dict) else None) or "error"
    usage = response.get("usage")
    if not isinstance(usage, dict):
        return None
    return {"model": summary.model, **usage_from_openai_responses(usage)}


def read_response(
    body: bytes, content_type: str, capture: Capture | None = None
) -> tuple[dict[str, Any] | None, _otel.CompletionSummary]:
    if "text/event-stream" in (content_type or "").lower():
        stream = ResponseStream(capture)
        stream.feed(body)
        usage, summary, _ = stream.finish()
        return usage, summary
    summary = _otel.CompletionSummary()
    try:
        parsed = json.loads(body)
    except ValueError:
        parsed = None
    return _read_response(parsed, summary, capture), summary


class LineStream:
    def __init__(self) -> None:
        self.line = bytearray()
        self.oversized = False
        self.lost = False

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
        self.read_line(line, oversized)

    def read_line(self, line: bytes, oversized: bool) -> None:
        raise NotImplementedError


class CompletionStream(LineStream):
    def __init__(self, content_type: str, capture: Capture | None = None) -> None:
        super().__init__()
        self.content_type = content_type
        self.capture = capture
        self.parts = CompletionParts()
        self.ended = False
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
        if self.capture is not None:
            super().feed(chunk)

    def read_line(self, line: bytes, oversized: bool) -> None:
        if oversized:
            self.lost = True
        elif line.startswith(b"data:"):
            payload = line[len(b"data:") :].strip()
            if payload == b"[DONE]":
                self.ended = True
                return
            try:
                event = json.loads(payload)
            except ValueError:
                return
            if isinstance(event, dict):
                self.parts.read(event)

    def finish(self) -> tuple[dict[str, Any] | None, _otel.CompletionSummary, bool]:
        truncated = self.forwarded > _EDGE_BYTES
        mirrored = bytes(self.head) + b"\n" + b"".join(self.tail) if truncated else bytes(self.head)
        usage, summary = read_completion(mirrored, self.content_type)
        if self.capture is not None:
            self._close_line()
            complete = self.ended and not self.lost
            summary.response_provenance = self.parts.provenance(self.capture(summary.model), complete)
        return usage, summary, truncated


class ResponseStream(LineStream):
    def __init__(self, capture: Capture | None = None) -> None:
        super().__init__()
        self.capture = capture
        self.event: bytes | None = None
        self.usage: dict[str, Any] | None = None
        self.summary = _otel.CompletionSummary(stream_complete=False)

    def read_line(self, line: bytes, oversized: bool) -> None:
        watched = self.event is None or self.event in _RESPONSE_EVENTS
        if oversized:
            self.lost = self.lost or watched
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
            self.usage = _read_response(event.get("response"), self.summary, self.capture) or self.usage

    def finish(self) -> tuple[dict[str, Any] | None, _otel.CompletionSummary, bool]:
        self._close_line()
        return self.usage, self.summary, self.lost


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
    changed = False
    messages = body.get("messages")
    for message in messages if isinstance(messages, list) else ():
        if (
            isinstance(message, dict)
            and message.get("role") == "assistant"
            and message.get("content") is None
            and not (message.get("tool_calls") or message.get("function_call"))
        ):
            message["content"] = ""
            changed = True
    if body.get("stream") is True:
        options = body.get("stream_options")
        if not isinstance(options, dict) or options.get("include_usage") is not True:
            body["stream_options"] = {**(options if isinstance(options, dict) else {}), "include_usage": True}
            changed = True
    return (json.dumps(body).encode() if changed else raw), model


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


def tier_body(raw: bytes, policy: Any, wire: str) -> bytes:
    body = json.loads(raw)
    body["model"] = policy.model
    effort = policy.reasoning_effort
    if wire == OPENAI_RESPONSES_WIRE:
        reasoning = body.get("reasoning")
        reasoning = {**reasoning} if isinstance(reasoning, dict) else {}
        reasoning.pop("effort", None)
        if effort is not None:
            reasoning["effort"] = effort
        body.pop("reasoning", None)
        if reasoning:
            body["reasoning"] = reasoning
    else:
        body.pop("reasoning_effort", None)
        if effort is not None:
            body["reasoning_effort"] = effort
    return json.dumps(body).encode()


_CAP_WIRES = {
    OPENAI_COMPLETIONS_WIRE: broker_answer_cap.OPENAI_COMPLETIONS_WIRE,
    OPENAI_RESPONSES_WIRE: broker_answer_cap.OPENAI_RESPONSES_WIRE,
}


@dataclass(frozen=True)
class _Wire:
    path: str
    prepare: Callable[[bytes], tuple[bytes, str]]
    read: Callable[[bytes, str, Capture | None], tuple[dict[str, Any] | None, _otel.CompletionSummary]]
    stream: Callable[[str, Capture | None], CompletionStream | ResponseStream]


_WIRES = {
    OPENAI_COMPLETIONS_WIRE: _Wire(COMPLETION_PATH, prepare_body, read_completion, CompletionStream),
    OPENAI_RESPONSES_WIRE: _Wire(
        RESPONSES_PATH, prepare_response_body, read_response, lambda content_type, capture: ResponseStream(capture)
    ),
}


async def forward(request: Request, row: dict[str, Any], wire: str) -> Response:
    from app.api import broker
    from app.chat import copilot_providers
    from app.chat.copilot_policy import copilot_enabled, current_routing_policy
    from app.chat.copilot_routing import (
        REASON_HEADER,
        TIER_HEADER,
        RoutedRequestBody,
        prepare_attempt_async,
        record_model_response,
        release_attempt,
    )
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
    try:
        from app.chat.outside_observer import observe_completion

        await asyncio.to_thread(
            observe_completion,
            session_id=str(session_id),
            wire="openai_responses" if wire == OPENAI_RESPONSES_WIRE else "openai_chat",
            body=raw_body,
        )
    except Exception:
        logger.warning("outside-content observer raised for a model request", exc_info=True)
    served = _WIRES[wire]
    body, model = served.prepare(raw_body)
    agent_row, caller_user_id = await asyncio.to_thread(broker._agent_and_caller_for_ticket, row, session)
    pinned = agent_row.get("model") if agent_row is not None else None
    provider = agent_row.get("model_provider") if agent_row is not None else None
    allowed = (
        pinned.strip()
        if isinstance(pinned, str) and pinned.strip()
        else await asyncio.to_thread(copilot_providers.default_model, session.surface)
    )
    tier, reason = request.headers.get(TIER_HEADER), request.headers.get(REASON_HEADER)
    selected = None
    if tier is not None or reason is not None:
        try:
            routing = await asyncio.to_thread(current_routing_policy)
        except (TypeError, ValueError):
            routing = None
        if routing is None or allowed is not None or routing.wire != wire:
            raise HTTPException(status_code=403, detail={"code": "copilot_routing_unavailable"})
        if tier not in routing.tiers:
            raise HTTPException(status_code=400, detail={"code": "copilot_routing_hint_invalid"})
        allowed, selected = routing.tiers["light"].model, routing.tiers[tier]
    retired = agent_row is not None and agent_row.get("deleted_at") is not None
    model_error = "model_not_allowed" if retired or model != allowed else None
    if agent_row is None and model_error:
        raise HTTPException(status_code=403, detail={"code": model_error})
    budget_headers, run_state = (
        await broker._agent_policy_gate(
            row, agent_row, session, getattr(request.app.state, "chat_config", None), model_error
        )
        if agent_row is not None
        else ({}, None)
    )
    if selected is not None:
        model = selected.model
    try:
        target = await asyncio.to_thread(copilot_providers.resolve, model, provider_name=provider)
    except copilot_providers.ChatProviderUnavailable as exc:
        logger.warning("broker: chat model provider unavailable (%s): %s", exc.code, exc)
        raise HTTPException(
            status_code=503,
            detail={"code": exc.code, "message": "The provider of this model is not set up on this instance."},
        ) from exc
    if target.wire != wire:
        raise HTTPException(status_code=403, detail={"code": "model_not_allowed"})
    planned = None
    chat_config = getattr(request.app.state, "chat_config", None)
    if selected is not None:
        row, agent_row, caller_user_id = await broker._routing_authority(request, raw_body, chat_config)
        planned = await prepare_attempt_async(row, raw_body, tier or "", reason or "", agent_row, wire=wire)
        await release_attempt(planned)
        if planned.policy != selected:
            raise HTTPException(status_code=403, detail={"code": "copilot_routing_authority_changed"})
        body = tier_body(body, selected, wire)
    elif target.reasoning_effort == "none":
        body = tier_body(body, target, wire)
    if target.kind == "vertex":
        body = vertex_body(body, target.model)
    body = (await broker._capped_to_run_budget(row, body, run_state, model, _CAP_WIRES[wire], external_rates=True)).body

    def listed(usage: dict[str, Any] | None, summary: _otel.CompletionSummary | None = None) -> None:
        if usage and usage.get("model") == target.model:
            usage["model"] = model
        if summary is not None and summary.model == target.model:
            summary.model = model

    turn = broker._turn_for_row(row, started_at=datetime.now(UTC))
    if planned is not None and (turn is None or turn.turn_id != planned.turn_id):
        raise HTTPException(status_code=403, detail={"code": "copilot_routing_turn_inactive"})
    context = broker._completion_context(
        row,
        agent_row=agent_row,
        caller_user_id=caller_user_id,
        turn=turn,
        job_id=planned.authority.get("job_id") if planned is not None else None,
    )
    record_started = time.monotonic()
    forward_started = time.perf_counter()

    def record(usage: dict[str, Any] | None, summary: _otel.CompletionSummary, **outcome: Any) -> None:
        listed(usage, summary)
        broker._record_completion(
            call_id=planned.call_id if planned is not None else None,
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

    upstream_model = target.model
    capture = (lambda name: model if name == upstream_model else name) if planned is not None else None

    async def respond(summary: _otel.CompletionSummary, status_code: int, complete: bool, lost: bool) -> None:
        if planned is not None:
            await record_model_response(
                planned.call_id,
                context,
                summary,
                status_code=status_code,
                body_complete=complete,
                response_truncated=lost,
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

    routed_body = None
    if planned is not None:
        expected = planned

        async def authorize(begin_claim: Callable[[], None]) -> Any:
            current_row, current_agent, _ = await broker._routing_authority(request, raw_body, chat_config)
            begin_claim()
            return await prepare_attempt_async(
                current_row, raw_body, tier or "", reason or "", current_agent, expected=expected, wire=wire
            )

        routed_body = RoutedRequestBody(body, authorize)
    client = broker._upstream_client()
    upstream_request = client.build_request(
        "POST",
        target.base_url + served.path,
        content=routed_body if routed_body is not None else body,
        headers={
            "Content-Type": "application/json",
            "Accept": request.headers.get("accept") or "application/json",
            "Accept-Encoding": "identity",
            "Authorization": f"Bearer {target.api_key}",
            **({"Content-Length": str(len(body))} if routed_body is not None else {}),
        },
    )
    try:
        if routed_body is None:
            resp = await client.send(upstream_request, stream=True)
        else:
            upstream_request.extensions["trace"] = routed_body.trace
            upstream_request.extensions["timeout"]["write"] = 5.0
            try:
                async with asyncio.timeout(None) as deadline:
                    routed_body.deadline = deadline
                    try:
                        resp = await client.send(upstream_request, stream=True)
                    finally:
                        await routed_body.aclose()
            except TimeoutError as exc:
                logger.warning("broker: routed model request timed out during %s", routed_body.phase)
                raise httpx.WriteTimeout(
                    f"Routed provider body dispatch deadline reached during {routed_body.phase}",
                    request=upstream_request,
                ) from exc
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
            _passthrough(
                resp,
                served.stream(content_type, capture),
                record=record,
                account=account,
                timing=timing,
                respond=respond,
            ),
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
        served.read(resp.content, content_type, capture)
        if resp.status_code == 200
        else (None, _otel.CompletionSummary())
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
    await respond(summary, resp.status_code, True, False)
    return preserve_error_body(request.scope, broker._to_response(resp, budget_headers))


async def _passthrough(
    resp: httpx.Response,
    stream: CompletionStream | ResponseStream,
    *,
    record: Callable[..., None],
    account: Callable[[dict[str, Any] | None], None],
    timing: Callable[[float | None], None],
    respond: Callable[[_otel.CompletionSummary, int, bool, bool], Awaitable[None]],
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
        await respond(summary, resp.status_code, exhausted and not upstream_failed, stream.lost)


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

from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import NAMESPACE_URL, uuid4, uuid5

import httpx
from fastapi import HTTPException

from app.chat.copilot_policy import (
    ANTHROPIC_WIRE,
    FAST_CONVERSATION_MODEL_POLICY,
    FAST_CONVERSATION_PROTOCOL_VERSION,
    FAST_CONVERSATION_SCOPE,
    OPENAI_RESPONSES_WIRE,
    ROUTING_REASONS,
    CopilotModelPolicy,
    current_routing_policy,
    fast_conversation_allowed,
)
from app.chat.turn_context import read_turn, started_no_later_than
from app.chat.types import COPILOT_ROUTING_PROTOCOL_VERSION
from src.audit_helpers import log_safe
from src.repositories import (
    agent_job_protocol_repo,
    agent_runs_repo,
    audit_repo,
    chat_session_repo,
    chat_turns_repo,
    llm_calls_repo,
    use_pg,
)

logger = logging.getLogger(__name__)

TIER_HEADER = "x-agnes-copilot-tier"
REASON_HEADER = "x-agnes-copilot-reason"
BODY_DISPATCH_SECONDS = 5.0


@dataclass
class RoutedAttempt:
    call_id: str
    turn_id: str
    policy: CopilotModelPolicy
    claim: Any
    authority: dict[str, Any] = field(default_factory=dict)
    _release_lock: threading.Lock = field(default_factory=threading.Lock)

    def release(self) -> None:
        with self._release_lock:
            claim, self.claim = self.claim, None
        if claim is not None:
            claim.release()


class RoutingClaims:
    def __init__(self, *claims: Any):
        self.claims = list(claims)

    def release(self) -> None:
        interrupted = None
        for claim in reversed(self.claims):
            try:
                claim.release()
            except Exception:
                logger.warning("Copilot routing claim release failed", exc_info=True)
            except BaseException as exc:
                interrupted = interrupted or exc
        self.claims.clear()
        if interrupted is not None:
            raise interrupted


class RoutedRequestBody(httpx.AsyncByteStream):
    def __init__(self, body: bytes, authorize: Callable[[], Awaitable[RoutedAttempt]]):
        self.body = body
        self.authorize = authorize
        self.attempt: RoutedAttempt | None = None
        self.closed = False
        self.transport_traced = False
        self.deadline: asyncio.Timeout | None = None

    async def __aiter__(self):
        if self.closed:
            raise RuntimeError("The routed provider body is already closed")
        if self.deadline is not None:
            self.deadline.reschedule(asyncio.get_running_loop().time() + BODY_DISPATCH_SECONDS)
        attempt = await self.authorize()
        if self.closed:
            await release_attempt(attempt)
            raise RuntimeError("The routed provider body was closed before dispatch")
        self.attempt = attempt
        try:
            yield self.body
        finally:
            if not self.transport_traced:
                await self.aclose()

    async def aclose(self) -> None:
        self.closed = True
        deadline, self.deadline = self.deadline, None
        if deadline is not None and not deadline.expired():
            deadline.reschedule(None)
        attempt, self.attempt = self.attempt, None
        if attempt is not None:
            await release_attempt(attempt)

    async def trace(self, event: str, info: dict) -> None:
        if event.endswith(".send_request_body.started"):
            self.transport_traced = True
        if event.endswith((".send_request_body.complete", ".send_request_body.failed")):
            await self.aclose()


async def release_attempt(attempt: RoutedAttempt) -> None:
    from app.chat.critical_threads import critical_thread

    await critical_thread(attempt.release)


def background_refusal(session_id: str, error: Any) -> HTTPException:
    if error.code == "run_budget_exhausted":
        from app.api.broker_agent_policy import mark_budget_refused

        mark_budget_refused(session_id, error.code)
        return HTTPException(
            status_code=429,
            detail={"code": error.code},
            headers={"x-should-retry": "false", "x-agnes-budget-refusal": error.code},
        )
    return HTTPException(status_code=403, detail={"code": error.code})


def record_model_intent(call_id: str, session_id: str, turn_id: str, policy_source: str) -> None:
    try:
        llm_calls_repo().record_intent(call_id, session_id, turn_id, policy_source)
    except Exception as exc:
        logger.warning("Copilot call intent could not be persisted", exc_info=True)
        raise HTTPException(status_code=503, detail={"code": "copilot_routing_intent_unavailable"}) from exc


async def prepare_attempt_async(*args: Any, **kwargs: Any) -> RoutedAttempt:
    from app.chat.critical_threads import critical_thread

    return await critical_thread(prepare_attempt, *args, on_cancel=lambda attempt: attempt.release(), **kwargs)


async def record_model_response(
    call_id: str | None,
    context: Any,
    summary: Any,
    *,
    status_code: int,
    body_complete: bool = True,
    response_truncated: bool = False,
) -> None:
    if call_id is None or context is None:
        return
    from app.chat.critical_threads import critical_thread
    from src.observability.otel import _RESPONSE_ID, RESPONSE_METADATA_MAX_BYTES, _response_provenance

    try:
        identifiers = [call_id, context.session_id, context.turn_id]
        if any(not isinstance(value, str) or not _RESPONSE_ID.fullmatch(value) for value in identifiers):
            return
        metadata = dict(summary.response_provenance or _response_provenance(None, None, None, False))
        metadata["response_complete"] = bool(
            metadata["response_complete"] and body_complete and status_code == 200 and not response_truncated
        )
        metadata["provenance_complete"] = bool(metadata["provenance_complete"] and metadata["response_complete"])
        params = {
            "schema_version": 1,
            "session_id": context.session_id,
            "turn_id": context.turn_id,
            "call_id": call_id,
            **metadata,
            "response_truncated": bool(response_truncated),
        }
        if len(json.dumps(params, ensure_ascii=True).encode()) > RESPONSE_METADATA_MAX_BYTES:
            params.update(
                tool_use_ids=[],
                public_text_blocks=[],
                public_text_sha256=None,
                provenance_complete=False,
                metadata_truncated=True,
            )
        await critical_thread(
            log_safe,
            user_id=context.user_id,
            action="copilot.model_response",
            resource="chat:" + context.session_id,
            correlation_id=call_id,
            client_kind="broker",
            result="success" if params["provenance_complete"] else "partial",
            params=params,
        )
    except Exception:
        logger.warning("Copilot response provenance could not be recorded", exc_info=True)


def ready_matches(session: Any, owner: dict | None, params: dict) -> bool:
    return bool(
        session is not None
        and owner is not None
        and owner.get("lease_live") is True
        and owner.get("quiesce_generation") is None
        and getattr(session, "relay_protocol_version", 0) == COPILOT_ROUTING_PROTOCOL_VERSION
        and params.get("schema_version") == 1
        and params.get("harness") == "copilot"
        and params.get("protocol_version") == COPILOT_ROUTING_PROTOCOL_VERSION
        and params.get("sandbox_id") == session.sandbox_id
        and params.get("runner_pid") == session.runner_pid
        and params.get("owner_gateway") == owner.get("owner_gateway")
        and params.get("owner_generation") == owner.get("generation")
    )


def readiness_key(owner_gateway: str | None, owner_generation: int | None) -> str:
    return str(uuid5(NAMESPACE_URL, json.dumps(["copilot.runtime_ready", owner_gateway, owner_generation])))


def current_ready(session: Any, owner: dict | None = None) -> bool:
    if session is None or not use_pg():
        return False
    owner = owner if owner is not None else chat_turns_repo().get_owner(session.id)
    if owner is None:
        return False
    rows, _ = audit_repo().query(
        action="copilot.runtime_ready",
        resource="chat:" + session.id,
        correlation_id=readiness_key(owner.get("owner_gateway"), owner.get("generation")),
        limit=1,
    )
    params = rows[0].get("params") if rows else None
    if isinstance(params, str):
        params = json.loads(params)
    return isinstance(params, dict) and ready_matches(session, owner, params)


def routed_readiness_required(session: Any, agent: dict | None, config: Any = None) -> bool:
    from app.chat import copilot_background_runs

    if session is None:
        return False
    if (
        getattr(session.surface, "value", session.surface) == "api"
        and copilot_background_runs.worker_binding(session.id) is not None
    ):
        return True
    if agent and agent.get("model"):
        return False
    try:
        return current_routing_policy(config) is not None
    except (TypeError, ValueError):
        return False


def prepare_attempt(
    row: dict,
    raw_body: bytes,
    tier: str,
    reason: str,
    agent: dict | None,
    *,
    expected: RoutedAttempt | None = None,
    timing: Callable[[str], None] | None = None,
    wire: str = ANTHROPIC_WIRE,
) -> RoutedAttempt:
    from app.chat import copilot_background_runs, durable_turns
    from app.chat.session_status import read_executing_turn
    from src.repositories.copilot_background_runs_pg import BackgroundRunRefused

    fast = row.get("scope") == FAST_CONVERSATION_SCOPE

    def mark(stage: str) -> None:
        if fast and timing is not None:
            timing(stage)

    mark("routing_policy_begin")
    background = None
    policy = current_routing_policy() if not fast else None
    protocol = FAST_CONVERSATION_PROTOCOL_VERSION if fast else COPILOT_ROUTING_PROTOCOL_VERSION
    if row.get("scope") != (FAST_CONVERSATION_SCOPE if fast else "main") or not use_pg() or not durable_turns.enabled():
        raise HTTPException(status_code=403, detail={"code": "copilot_routing_capability_required"})
    if fast and (tier or reason):
        raise HTTPException(status_code=400, detail={"code": "copilot_fast_tier_forbidden"})
    session_id = row.get("session_id")
    if not isinstance(session_id, str) or not session_id:
        raise HTTPException(status_code=403, detail={"code": "copilot_routing_capability_required"})
    session = chat_session_repo().get_session(session_id)
    if session is None or (
        session.relay_protocol_version == COPILOT_ROUTING_PROTOCOL_VERSION
        and getattr(session.surface, "value", session.surface) == "api"
    ):
        background = copilot_background_runs.worker_binding(session_id)
    if not fast and background is None and (policy is None or (agent and agent.get("model"))):
        raise HTTPException(status_code=403, detail={"code": "copilot_routing_unavailable"})
    if background is not None and (tier or reason):
        raise HTTPException(status_code=400, detail={"code": "background_fixed_policy"})
    if (
        not fast
        and background is None
        and (policy is None or tier not in policy.tiers or reason not in ROUTING_REASONS)
    ):
        raise HTTPException(status_code=400, detail={"code": "copilot_routing_hint_invalid"})
    if (policy.wire if policy is not None and not fast and background is None else ANTHROPIC_WIRE) != wire:
        raise HTTPException(status_code=403, detail={"code": "copilot_routing_unavailable"})
    owner = chat_turns_repo().get_owner(session_id)

    def ready(current: Any, current_owner: Any) -> bool:
        if not fast:
            return current_ready(current, current_owner)
        return bool(
            current is not None
            and current.relay_protocol_version == FAST_CONVERSATION_PROTOCOL_VERSION
            and current.sandbox_id
            and current.runner_pid is not None
            and current_owner
            and current_owner.get("lease_live") is True
            and current_owner.get("quiesce_generation") is None
            and fast_conversation_allowed(current, agent)
        )

    if not ready(session, owner):
        raise HTTPException(status_code=403, detail={"code": "copilot_routing_capability_required"})
    assert owner is not None
    mark("routing_ready")
    idle_timeout_ms = int(2 * BODY_DISPATCH_SECONDS * 1000)
    root_claim = None
    try:
        if fast and copilot_background_runs.enabled():
            root_claim = copilot_background_runs.hold_parent_root(session_id, idle_timeout_ms)
        elif background is not None:
            root_claim = copilot_background_runs.hold_worker_root(background, idle_timeout_ms)
    except BackgroundRunRefused as exc:
        raise background_refusal(session_id, exc) from exc
    mark("root_claim_complete")
    try:
        claim = chat_session_repo().hold_runner_owner(
            session_id,
            owner_gateway=owner["owner_gateway"],
            owner_generation=owner["generation"],
            idle_timeout_ms=idle_timeout_ms,
        )
    except BaseException:
        if root_claim is not None:
            root_claim.release()
        raise
    if claim is None:
        if root_claim is not None:
            root_claim.release()
        raise HTTPException(status_code=403, detail={"code": "copilot_routing_owner_changed"})
    runner_claim = claim
    mark("runner_claim_complete")
    claim = RoutingClaims(*(held for held in (root_claim, runner_claim) if held is not None))
    try:
        guarded_owner = chat_turns_repo().get_owner(session_id)
        if guarded_owner is None or (guarded_owner["owner_gateway"], guarded_owner["generation"]) != (
            owner["owner_gateway"],
            owner["generation"],
        ):
            raise HTTPException(status_code=403, detail={"code": "copilot_routing_owner_changed"})
        owner = guarded_owner
        current = chat_session_repo().get_session(session_id)
        turn = read_turn(session_id)
        executing = read_executing_turn(session_id)
        mark("turn_authority_read")
        if (
            current is None
            or (current.sandbox_id, current.runner_pid, current.relay_protocol_version)
            != (session.sandbox_id, session.runner_pid, protocol)
            or current.archived
            or not ready(current, owner)
            or turn is None
            or turn.is_open() is not True
            or not started_no_later_than(turn, datetime.now(UTC))
            or turn.turn_id != executing
        ):
            raise HTTPException(status_code=403, detail={"code": "copilot_routing_turn_inactive"})
        if getattr(current, "agent_id", None) != (agent.get("id") if agent else None):
            raise HTTPException(status_code=403, detail={"code": "copilot_routing_agent_changed"})
        if agent is not None and agent.get("deleted_at") is not None:
            raise HTTPException(status_code=403, detail={"code": "copilot_routing_agent_changed"})
        authority = {
            "owner_gateway": owner["owner_gateway"],
            "owner_generation": owner["generation"],
            "sandbox_id": current.sandbox_id,
            "runner_pid": current.runner_pid,
            "turn_id": turn.turn_id,
        }
        binding = agent_job_protocol_repo().get_binding_for_turn(session_id, turn.turn_id)
        if binding is not None:
            if fast or agent is None:
                raise HTTPException(status_code=403, detail={"code": "copilot_routing_turn_inactive"})
            job_claim = agent_job_protocol_repo().hold_routing_turn(
                session_id,
                turn.turn_id,
                agent["id"],
                owner["owner_gateway"],
                expected_generation=expected.authority.get("job_generation") if expected else None,
                idle_timeout_ms=idle_timeout_ms,
            )
            if job_claim is None:
                raise HTTPException(status_code=403, detail={"code": "copilot_routing_turn_inactive"})
            claim = RoutingClaims(claim, job_claim)
            authority.update(job_id=job_claim.snapshot["job_id"], job_generation=job_claim.snapshot["generation"])
        else:
            durable = chat_turns_repo().get_turn(session_id, turn.turn_id)
            if (
                durable is None
                or durable.get("exec_state") not in {"reserved", "delivered"}
                or durable.get("outcome") is not None
                or durable.get("stop_requested_at") is not None
                or durable.get("generation") != owner["generation"]
                or durable.get("sandbox_id") != current.sandbox_id
                or agent_runs_repo().cancelled_run_for_turn(session_id, turn.turn_id) is not None
            ):
                raise HTTPException(status_code=403, detail={"code": "copilot_routing_turn_inactive"})
        if not runner_claim.lock_ref(session_id, (current.sandbox_id, current.runner_pid, protocol)):
            raise HTTPException(status_code=403, detail={"code": "copilot_routing_owner_changed"})
        mark("runner_refs_locked")
        locked_session = chat_session_repo().get_session(session_id)
        if locked_session is None or locked_session.agent_id != current.agent_id:
            raise HTTPException(status_code=403, detail={"code": "copilot_routing_agent_changed"})
        if background is not None:
            selected = copilot_background_runs.worker_model_policy(background["limits"])
        elif fast:
            selected = FAST_CONVERSATION_MODEL_POLICY
        else:
            assert policy is not None
            selected = policy.tiers[tier]
        if expected is not None:
            if expected.authority != authority or expected.policy != selected or expected.turn_id != turn.turn_id:
                raise HTTPException(status_code=403, detail={"code": "copilot_routing_authority_changed"})
            return RoutedAttempt(expected.call_id, turn.turn_id, selected, claim, authority)
        if not fast and background is None:
            assert policy is not None
            cursor = None
            newer_tier = tier
            changes = 0
            while True:
                selections, cursor = audit_repo().query(
                    action="copilot.model_selected",
                    resource="chat:" + session_id,
                    correlation_id=turn.turn_id,
                    cursor=cursor,
                    limit=100,
                )
                for selection in selections:
                    params = selection.get("params")
                    if isinstance(params, str):
                        params = json.loads(params)
                    prior_tier = params.get("tier") if isinstance(params, dict) else None
                    if prior_tier not in policy.tiers:
                        raise HTTPException(status_code=503, detail={"code": "copilot_routing_audit_unavailable"})
                    changes += newer_tier != prior_tier
                    newer_tier = prior_tier
                    if changes > policy.max_changes:
                        raise HTTPException(status_code=403, detail={"code": "copilot_routing_change_limit"})
                if cursor is None:
                    break
            if changes + (newer_tier != "light") > policy.max_changes:
                raise HTTPException(status_code=403, detail={"code": "copilot_routing_change_limit"})
        body = json.loads(raw_body)
        if fast:
            select_fast_body(raw_body)
        thinking = body.get("thinking") if isinstance(body, dict) else None
        if wire == ANTHROPIC_WIRE and (not isinstance(thinking, dict) or thinking.get("type") != "adaptive"):
            raise HTTPException(status_code=400, detail={"code": "copilot_routing_body_invalid"})
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail={"code": "copilot_routing_body_invalid"})
        system_key, history_key = ("instructions", "input") if wire == OPENAI_RESPONSES_WIRE else ("system", "messages")
        call_id = str(uuid4())
        mark("selection_audit_begin")
        committed = log_safe(
            user_id=turn.user_id,
            action="copilot.model_selected",
            resource="chat:" + session_id,
            correlation_id=turn.turn_id,
            client_kind="broker",
            result="success",
            params={
                "schema_version": 1,
                "call_id": call_id,
                "session_id": session_id,
                "turn_id": turn.turn_id,
                "tier": "heavy" if background is not None else "light" if fast else tier,
                "reason": "analysis" if background is not None else "routine" if fast else reason,
                "model": selected.model,
                "reasoning_effort": selected.reasoning_effort,
                "policy_source": "fixed" if fast or background is not None else "auto",
                "request_body_bytes": len(raw_body),
                "request_system_json_bytes": len(json.dumps(body.get(system_key), separators=(",", ":")).encode()),
                "request_tools_json_bytes": len(json.dumps(body.get("tools"), separators=(",", ":")).encode()),
                "request_history_json_bytes": len(json.dumps(body.get(history_key), separators=(",", ":")).encode()),
                "request_tool_count": len(body["tools"]) if isinstance(body.get("tools"), list) else 0,
                "request_history_messages": len(body[history_key]) if isinstance(body.get(history_key), list) else 0,
            },
        )
        if not committed:
            raise HTTPException(status_code=503, detail={"code": "copilot_routing_audit_unavailable"})
        record_model_intent(call_id, session_id, turn.turn_id, "fixed" if fast or background is not None else "auto")
        mark("selection_audit_complete")
        return RoutedAttempt(call_id, turn.turn_id, selected, claim, authority)
    except BaseException:
        claim.release()
        raise


def select_body(raw_body: bytes, policy: CopilotModelPolicy) -> bytes:
    body = json.loads(raw_body)
    body["model"] = policy.model
    output = body.get("output_config")
    body["output_config"] = {**(output if isinstance(output, dict) else {}), "effort": policy.reasoning_effort}
    return json.dumps(body).encode()


def select_fast_body(raw_body: bytes) -> bytes:
    def refuse() -> None:
        raise HTTPException(status_code=400, detail={"code": "copilot_fast_body_invalid"})

    try:
        body = json.loads(raw_body)
    except (ValueError, TypeError):
        refuse()
    if (
        not isinstance(body, dict)
        or body.keys()
        - {
            "model",
            "max_tokens",
            "messages",
            "system",
            "stream",
            "thinking",
            "output_config",
            "tools",
            "tool_choice",
            "metadata",
            "temperature",
        }
        or body.get("model") != FAST_CONVERSATION_MODEL_POLICY.model
    ):
        refuse()
    thinking = body.get("thinking")
    if (
        not isinstance(thinking, dict)
        or thinking.get("type") != "adaptive"
        or thinking.keys() - {"type", "display", "block_binding"}
        or ("display" in thinking and thinking["display"] != "summarized")
        or ("block_binding" in thinking and thinking["block_binding"] != {"prefix_mismatch_behavior": "drop_block"})
        or body.get("output_config") != {"effort": FAST_CONVERSATION_MODEL_POLICY.reasoning_effort}
        or not isinstance(body.get("messages"), list)
    ):
        refuse()
    pending = []
    for message in body["messages"]:
        if not isinstance(message, dict) or message.keys() - {"role", "content"}:
            refuse()
        pending.append((message.get("content"), 0))
    while pending:
        content, depth = pending.pop()
        if depth > 32:
            refuse()
        if isinstance(content, str):
            continue
        if not isinstance(content, list):
            refuse()
        for block in content:
            if not isinstance(block, dict):
                refuse()
            kind = block.get("type")
            if not isinstance(kind, str) or not kind or kind in {"thinking", "redacted_thinking"}:
                refuse()
            if kind == "tool_result" and "content" in block:
                pending.append((block["content"], depth + 1))
    body["thinking"] = {"type": "disabled"}
    return json.dumps(body).encode()

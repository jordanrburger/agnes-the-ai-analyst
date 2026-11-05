from __future__ import annotations

import base64
import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any
from uuid import uuid4

from fastapi import HTTPException

GATEWAY_PROTOCOL_VERSION = 5
GATEWAY_REF_PREFIX = "copilot-gateway:"
GATEWAY_SCOPE_PREFIX = "copilot_gateway:"
_REFERENCE = re.compile(r"copilot-gateway:[0-9a-f]{32}\Z")


def gateway_reference(value: Any) -> bool:
    return isinstance(value, str) and _REFERENCE.fullmatch(value) is not None


def enabled(config: Any = None) -> bool:
    from app.chat.copilot_policy import copilot_enabled
    from app.switches import switch_value
    from src.repositories import use_pg

    return bool(use_pg() and switch_value("copilot_gateway_foreground") and copilot_enabled(config))


def capacity_limit() -> int:
    from app.instance_config import get_value

    value = get_value("chat", "copilot", "max_foreground_sessions", default=4)
    if type(value) is not int or not 1 <= value <= 32:
        raise ValueError("Copilot foreground capacity must be an integer from 1 to 32")
    return value


def sdk_session_id(session_id: str) -> str:
    return "agnes-" + hashlib.sha256(session_id.encode()).hexdigest()[:32]


@dataclass(frozen=True)
class GatewayForegroundAuthority:
    session_id: str
    turn_id: str
    executor_ref: str
    runner_pid: int
    owner_gateway: str
    owner_generation: int
    actor_user_id: str
    agent_id: str
    context_fingerprint: str | None = None


def current_context_fingerprint(actor: GatewayForegroundAuthority) -> str:
    from app.chat.manager import copilot_runner_policy

    return copilot_runner_policy(actor.agent_id, surface="web", session_id=actor.session_id)["copilot_context"]


def scope_for_authority(actor: GatewayForegroundAuthority) -> str:
    body = asdict(actor)
    body["context_fingerprint"] = actor.context_fingerprint or current_context_fingerprint(actor)
    if (
        not gateway_reference(actor.executor_ref)
        or type(actor.runner_pid) is not int
        or actor.runner_pid <= 0
        or type(actor.owner_generation) is not int
        or actor.owner_generation <= 0
        or any(
            not isinstance(v, str) or not 1 <= len(v) <= 128
            for k, v in body.items()
            if k not in {"runner_pid", "owner_generation"}
        )
    ):
        raise ValueError("Invalid Copilot foreground authority")
    encoded = (
        base64.urlsafe_b64encode(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).decode().rstrip("=")
    )
    if len(encoded) > 2048:
        raise ValueError("Copilot foreground authority exceeds its bound")
    return GATEWAY_SCOPE_PREFIX + encoded


def authority_from_ticket(ticket: Mapping[str, Any]) -> GatewayForegroundAuthority:
    value = ticket.get("scope")
    try:
        if not isinstance(value, str) or not value.startswith(GATEWAY_SCOPE_PREFIX) or len(value) > 2070:
            raise ValueError
        encoded = value[len(GATEWAY_SCOPE_PREFIX) :]
        body = json.loads(base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True))
        actor = GatewayForegroundAuthority(**body)
        if scope_for_authority(actor) != value or actor.session_id != ticket.get("session_id"):
            raise ValueError
        return actor
    except (ValueError, TypeError, UnicodeError) as exc:
        raise HTTPException(status_code=403, detail={"code": "copilot_gateway_authority_invalid"}) from exc


def authorize_gateway(ticket: Mapping[str, Any], *, expected_turn_id: str) -> GatewayForegroundAuthority:
    from app.chat.copilot_gateway_runtime import workspace_policy_supported
    from app.chat.copilot_policy import fast_conversation_allowed
    from app.chat.session_status import read_executing_turn
    from app.chat.turn_context import read_turn
    from app.chat.workdir import session_dir_for
    from src.repositories import agent_runs_repo, chat_session_repo, chat_turns_repo

    actor = authority_from_ticket(ticket)
    session = chat_session_repo().get_session(actor.session_id)
    owner = chat_turns_repo().get_owner(actor.session_id)
    turn = chat_turns_repo().get_turn(actor.session_id, actor.turn_id)
    context = read_turn(actor.session_id)
    if (
        not enabled()
        or session is None
        or session.agent_id != actor.agent_id
        or not workspace_policy_supported(session_dir_for(session.user_email, session.id))
        or (session.sandbox_id, session.runner_pid, session.relay_protocol_version)
        != (actor.executor_ref, actor.runner_pid, GATEWAY_PROTOCOL_VERSION)
        or owner is None
        or (owner.get("owner_gateway"), owner.get("generation")) != (actor.owner_gateway, actor.owner_generation)
        or owner.get("lease_live") is not True
        or owner.get("quiesce_generation") is not None
        or turn is None
        or turn.get("exec_state") not in {"reserved", "delivered"}
        or turn.get("outcome") is not None
        or turn.get("stop_requested_at") is not None
        or (turn.get("generation"), turn.get("sandbox_id")) != (actor.owner_generation, actor.executor_ref)
        or actor.turn_id != expected_turn_id
        or read_executing_turn(actor.session_id) != actor.turn_id
        or context is None
        or not context.is_open()
        or (context.turn_id, context.user_id, context.agent_id) != (actor.turn_id, actor.actor_user_id, actor.agent_id)
        or not fast_conversation_allowed(session, caller_user_id=actor.actor_user_id)
        or actor.context_fingerprint != current_context_fingerprint(actor)
        or agent_runs_repo().cancelled_run_for_turn(actor.session_id, actor.turn_id) is not None
    ):
        raise HTTPException(status_code=403, detail={"code": "copilot_gateway_authority_inactive"})
    return actor


def claim_gateway_authority(ticket: Mapping[str, Any]) -> tuple[GatewayForegroundAuthority, Any]:
    from app.chat.copilot_background_runs import BackgroundRunRefused, hold_parent_root
    from app.chat.copilot_routing import RoutingClaims, background_refusal
    from src.repositories import chat_session_repo

    actor = authority_from_ticket(ticket)
    try:
        root = hold_parent_root(actor.session_id)
    except BackgroundRunRefused as exc:
        raise background_refusal(actor.session_id, exc) from exc
    try:
        claim = chat_session_repo().hold_runner_owner(
            actor.session_id,
            owner_gateway=actor.owner_gateway,
            owner_generation=actor.owner_generation,
            lock_ref=(actor.executor_ref, actor.runner_pid, GATEWAY_PROTOCOL_VERSION),
        )
        if claim is None:
            raise HTTPException(status_code=403, detail={"code": "copilot_gateway_owner_changed"})
    except BaseException:
        root.release()
        raise
    claims = RoutingClaims(root, claim)
    try:
        authorize_gateway(ticket, expected_turn_id=actor.turn_id)
        return actor, claims
    except BaseException:
        claims.release()
        raise


def prepare_gateway_attempt(
    row: Mapping[str, Any],
    raw_body: bytes,
    tier: str,
    reason: str,
    agent: dict | None,
    *,
    expected: Any = None,
    timing: Any = None,
) -> Any:
    from app.chat.copilot_policy import FAST_CONVERSATION_MODEL_POLICY
    from app.chat.copilot_routing import RoutedAttempt, record_model_intent, select_fast_body
    from src.audit_helpers import log_safe

    if tier or reason:
        raise HTTPException(status_code=400, detail={"code": "copilot_fast_tier_forbidden"})
    select_fast_body(raw_body)
    from app.chat.copilot_gateway_runtime import foreground_tool_allowed

    body = json.loads(raw_body)
    tools = body.get("tools", [])
    if not isinstance(tools, list) or any(
        not isinstance(tool, dict) or not foreground_tool_allowed(str(tool.get("name", ""))) for tool in tools
    ):
        raise HTTPException(status_code=403, detail={"code": "copilot_gateway_tools_forbidden"})
    actor, claims = claim_gateway_authority(row)
    authority = {
        "owner_gateway": actor.owner_gateway,
        "owner_generation": actor.owner_generation,
        "sandbox_id": actor.executor_ref,
        "runner_pid": actor.runner_pid,
        "turn_id": actor.turn_id,
    }
    try:
        if agent is None or agent.get("id") != actor.agent_id or agent.get("model"):
            raise HTTPException(status_code=403, detail={"code": "copilot_gateway_agent_changed"})
        if expected is not None:
            if (
                expected.authority != authority
                or expected.turn_id != actor.turn_id
                or expected.policy != FAST_CONVERSATION_MODEL_POLICY
            ):
                raise HTTPException(status_code=403, detail={"code": "copilot_gateway_authority_changed"})
            call_id = expected.call_id
        else:
            call_id = str(uuid4())
            if not log_safe(
                user_id=actor.actor_user_id,
                action="copilot.model_selected",
                resource="chat:" + actor.session_id,
                correlation_id=str(uuid4()),
                client_kind="broker",
                result="success",
                params={
                    "schema_version": 1,
                    "call_id": call_id,
                    "session_id": actor.session_id,
                    "turn_id": actor.turn_id,
                    "tier": "light",
                    "reason": "routine",
                    "model": FAST_CONVERSATION_MODEL_POLICY.model,
                    "reasoning_effort": FAST_CONVERSATION_MODEL_POLICY.reasoning_effort,
                    "policy_source": "fixed",
                    "executor_kind": "copilot-gateway",
                },
            ):
                raise HTTPException(status_code=503, detail={"code": "copilot_routing_audit_unavailable"})
            record_model_intent(call_id, actor.session_id, actor.turn_id, "fixed")
        return RoutedAttempt(call_id, actor.turn_id, FAST_CONVERSATION_MODEL_POLICY, claims, authority)
    except BaseException:
        claims.release()
        raise


async def prepare_gateway_attempt_async(*args: Any, **kwargs: Any) -> Any:
    from app.chat.critical_threads import critical_thread

    return await critical_thread(prepare_gateway_attempt, *args, on_cancel=lambda attempt: attempt.release(), **kwargs)

"""Agent-as-API runtime — `POST /api/v1/agents/{slug}/responses` +
`GET /api/v1/jobs/{id}` (Task 9, `docs/superpowers/specs/
2026-07-21-agent-profiles-and-agent-api-design.md` §3).

One-shot request/response over an agent the caller owns OR the agent was
shared to (C2.3, shared-agent runtime): creates a fresh headless chat
session (`app/chat/headless.py`), sends the caller's `input`, and either
returns the answer synchronously (bounded by `timeout_s`) or degrades to a
background job (`background: true`, or a sync call whose wait outran
`timeout_s` — the RUN itself is never killed, only the wait).

Auth chain (`require_agent_runtime_principal`): `get_current_user` (never
`get_optional_user` — this surface must 401, not silently downgrade to
anonymous, on a missing/invalid credential) -> resolve the agent
owned-or-runnable for that caller (`agents_repo().get_runnable_by_slug`,
404 if neither) -> if the credential is an agent PAT, 403 unless its
`agent_id` claim matches this agent -> the same `ResourceType.CHAT` grant
check the chat WS route uses (`app/api/chat.py::require_chat_access`).
Row-level access policies (`src/access_policy.py`) bind to THIS caller, not
the agent's owner — a shared agent's rows are filtered per grantee.

Idempotency (`Idempotency-Key` header): scoped to `(key, owner, agent)` —
see `src/repositories/idempotency.py`. A replay with an identical raw-body
hash returns the stored result without running the agent again. The HTTP
middleware attaches the current request ID to 5xx responses. A replay with a
different body under the same key is
`409 idempotency_key_reuse`. A key is RESERVED (via `idempotency_repo()
.reserve()`) immediately after the initial `get()` miss, before either the
sync run or the background enqueue — this closes the double-execution
window where two concurrent requests under the same key both miss `get()`
and both run the underlying work; the loser of that race gets `409
idempotency_key_in_flight` (same hash) or `idempotency_key_reuse`
(different hash) instead. See `reserve()`'s docstring for the staleness
rules governing a reservation whose owning request crashed.

`ConcurrencyCapHit` (the per-user active-session cap,
`app.chat.manager.ChatManager.create_session`) is mapped to `429
{"code": "concurrency_cap"}` on the sync path — same condition
`app/api/chat.py::create_session` 429s on, just this router's own
`detail.code` envelope shape instead of `chat.py`'s `detail.kind`.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import dataclasses
import functools
import hashlib
import json
import logging
import os
import re
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import BaseModel, Field, field_validator
from pydantic_core import PydanticCustomError

from app.agent_run_access import (
    BASIS_ADMIN,
    ran_as_owner,
    run_provenance,
    started_and_ran_as,
    transcript_basis,
    transcript_history,
    transcript_scope,
    transcript_visibility,
)
from app.api.chat_session_files import (
    SessionFilesResponse,
    _attachment_headers,
    _chat_config,
    _chat_upload_file,
    _download_media_type,
    _validate_rel_path,
    download_file_for_chat,
    file_exists_for_chat,
)
from app.auth.access import (
    can_access,
    ensure_agent_profiles_enabled,
    require_agent_profiles_enabled,
    require_wallet_spending_enabled,
)
from app.auth.agent_file_link import (
    file_link_expired,
    file_link_parent_alive,
    mint_file_link_token,
    verify_file_link_token,
)
from app.auth.dependencies import (
    _get_db,
    get_current_user,
    refuse_driving_another_session,
    request_credential_anchor_claims,
    request_credential_lineage_claims,
    require_human_credential,
    require_session_token,
)
from app.auth.elevation import admin_reach
from app.auth.pat_resolver import PARENT_TOKEN_ID_CLAIM, agent_id_from_request, session_revoked
from app.auth.public_url import shareable_origin
from app.auth.session_binding import request_chat_session_id
from app.auth.session_principal import PRINCIPAL_TYPES
from app.auth.super_admin import is_super_admin, user_reaches_private_content
from app.chat import agent_jobs, agent_outcome
from app.chat.agent_run_cards import run_fix
from app.chat.agent_run_close import close_run_with_outcome_fallback, measured_cost_usd, reconcile_run_with_job
from app.chat.agent_start_deadline import START_DEADLINE_ERROR_PREFIX
from app.chat.agent_usage import agent_config_hash, usage_for_session
from app.chat.agent_use import AgentUnavailable
from app.chat.artifact_delegation_guard import deny_in_artifact_conversation
from app.chat.conversation_link import ConversationLinks, viewer_email
from app.chat.headless import run_one_shot
from app.chat.manager import ComputerStartFailed, ConcurrencyCapHit, get_current_chat_manager, is_blank_message
from app.chat.session_files import OUTPUTS_PREFIX
from app.chat.session_files import list_session_files as list_session_files_for_chat
from app.chat.structured_output import EvaluatorUnavailable, schema_directive, validate_async
from app.chat.tool_runtime import runs_in_process
from app.chat.toolset_snapshot import snapshot_for_chat
from app.chat.types import validate_chat_session_id
from app.cursor import check_limit, decode_id_cursor, encode_id_cursor, raise_invalid_cursor
from app.file_response import DisconnectAwareFileResponse
from app.instance_config import chat_message_max_chars, with_brand
from app.logging_config import request_id_var
from app.resource_types import ResourceType
from app.services.agent_activity import owner_schedules
from app.services.agent_attention_notify import resolve_if_settled, resolve_schedule_attention
from app.worker.registry import job_max_attempts
from src import transcript_parts
from src.agent_runs import (
    ACTIVE_STATUSES,
    RUN_STATUSES,
    TASK_STILL_WAITING,
    TERMINAL_STATUSES,
    TRIGGER_KINDS,
    asks_owner,
    attention_text,
    cleared_by,
    completion_verified,
    denied_tool,
    end_reason,
    failure_attention_reason,
    needs_attention,
    public_end_detail,
    public_review,
    run_report,
    summarize_answer,
    unattended_denial_outcome,
    unattended_denied_tool,
    yielded_to_wait,
)
from src.agent_tool_preflight import SNAPSHOT_KEYS, ToolsetOut, resolve_agent_toolset
from src.audit_helpers import log_safe
from src.notification_wording import person_name
from src.repositories import (
    RequiresPostgresBackend,
    agent_runs_repo,
    agents_repo,
    chat_message_feedback_repo,
    chat_message_repo,
    idempotency_repo,
    jobs_repo,
    llm_usage_repo,
    use_pg,
    users_repo,
    wallet_repo,
)
from src.repositories.agent_job_protocol_pg import UNKNOWN_OUTCOME_ERRORS
from src.repositories.agent_runs_pg import MAX_LIMIT as MAX_RUN_LIMIT
from src.repositories.agent_runs_pg import RUN_CANCELLED, RunDispatchRefused
from src.sharepoint_access import turn_marks
from src.source_access import session_audience
from src.source_access.session_origin import origin_for_request
from src.wallet.mandates import MandateRefused, MandateSpec, check_mandate_request
from src.wallet.units import atomic_to_usd

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1",
    tags=["agent-runtime"],
    dependencies=[Depends(require_agent_profiles_enabled)],
)

shared_files_router = APIRouter(
    prefix="/api/v1",
    tags=["agent-runtime"],
    dependencies=[Depends(ensure_agent_profiles_enabled)],
)

#: `jobs.kind` for both the background-from-the-start path and the
#: sync-timeout-degrades-to-background path — see `app/worker/kinds.py`'s
#: `_run_agent_response` for how it branches on `payload["mode"]`.
JOB_KIND = "agent_response"

#: Duplicated (not imported) from `app/worker/kinds.py::CONCURRENCY_CAP_ERROR_PREFIX`
#: — same HEAVY_LANE/LIGHT_LANE-style rationale as that module's own comment:
#: the CONTRACT is the string value persisted into `jobs.error`, not which
#: module owns the source of truth for it. `_serialize_job` below strips this
#: prefix back off to surface a structured `{"code": "concurrency_cap", ...}`
#: instead of a raw string for `GET /api/v1/jobs/{id}`.
_CONCURRENCY_CAP_ERROR_PREFIX = "concurrency_cap: "


def concurrency_cap_detail(exc: ConcurrencyCapHit) -> dict[str, Any]:
    return {
        "code": "concurrency_cap",
        "hint": str(exc),
        "open": exc.active,
        "cap": exc.cap,
        "sessions": list(exc.session_ids),
    }


#: Duplicated (not imported) from
#: `app/worker/kinds.py::SCHEMA_VALIDATION_ERROR_PREFIX` — same rationale as
#: `_CONCURRENCY_CAP_ERROR_PREFIX` above. The remainder of the string (after
#: this prefix) is a JSON object — see `_serialize_error` below.
_SCHEMA_VALIDATION_ERROR_PREFIX = "schema_validation_failed: "
#: Duplicated from `app/worker/kinds.py::TURN_FAILED_ERROR_PREFIX`, same JSON
#: body contract as the schema-validation prefix above.
_TURN_FAILED_ERROR_PREFIX = "turn_failed: "
#: Duplicated from `app/worker/kinds.py::EVALUATOR_UNAVAILABLE_ERROR_PREFIX`, same JSON
#: body contract again (`code` is `evaluator_unavailable`).
_EVALUATOR_UNAVAILABLE_ERROR_PREFIX = "evaluator_unavailable: "
_MANDATE_REFUSED_ERROR_PREFIX = "mandate_refused: "

#: `Retry-After` on a `503 evaluator_unavailable`, and how long that 503 is replayed under an
#: `Idempotency-Key`. A service fault is not a terminal answer to the request the way a schema
#: verdict is, so it must not be kept for the day a real response is. The replay only exists so an
#: impatient client cannot re-run the paid turn several times a second, which is why it has to
#: stay SHORTER than `Retry-After`: a client that waits as told must reach a working evaluator,
#: not read the failure back.
_EVALUATOR_RETRY_AFTER_S = 5
_SERVICE_FAULT_REPLAY_TTL_S = 3

_DEFAULT_TIMEOUT_S = 120
_MIN_TIMEOUT_S = 1
_MAX_TIMEOUT_S = 600

# Public status mapping for GET /api/v1/jobs/{id} — the internal `jobs.status`
# vocabulary (queued/running/done/failed) is DB-lifecycle language; the API
# surfaces request/response-shaped names instead.
_PUBLIC_STATUS_MAP = {
    "queued": "queued",
    "running": "in_progress",
    "done": "completed",
    "failed": "failed",
}


def _idempotency_ttl_s() -> int:
    raw = os.environ.get("AGNES_IDEMPOTENCY_TTL_S")
    if raw is None:
        return 86400  # 24h default, per the task spec
    try:
        return max(int(raw), 1)
    except ValueError:
        return 86400


class AgentResponseRequest(BaseModel):
    input: str
    background: bool = False
    timeout_s: int = _DEFAULT_TIMEOUT_S
    metadata: dict[str, Any] | None = None
    #: Structured-output request — `{"type": "json_schema", "schema": {...}}`.
    #: When present, `schema_directive()`'s text is appended to `input`
    #: before the run (prompt-steering, see `app.chat.structured_output`'s
    #: module docstring), and the collected answer is validated against the
    #: schema afterward (`validate()`) before the response is built. See
    #: `create_agent_response` below for the 200-with-`parsed` /
    #: 422-`schema_validation_failed` split.
    response_format: dict[str, Any] | None = None
    mandate: MandateSpec | None = None

    @field_validator("input")
    @classmethod
    def _non_empty(cls, v: str) -> str:
        if is_blank_message(v):
            raise ValueError("input must be non-empty")
        max_chars = chat_message_max_chars()
        if len(v) > max_chars:
            raise PydanticCustomError(
                "message_too_long",
                "Message exceeds {max_chars} characters; upload longer documents as files",
                {"max_chars": max_chars},
            )
        return v


class AgentResponseFailureDetail(BaseModel):
    code: str | None = None
    message: str | None = None
    hint: str | None = None
    open: int | None = None
    cap: int | None = None
    sessions: list[str] | None = None


class AgentResponseFailureOut(BaseModel):
    code: str | None = None
    message: str | None = None
    session_id: str | None = None
    usage: dict[str, Any] | None = None
    detail: AgentResponseFailureDetail | None = None


def _clamp_timeout(raw: int) -> int:
    return max(_MIN_TIMEOUT_S, min(_MAX_TIMEOUT_S, raw))


class AgentRuntimePrincipal:
    """Resolved (user, agent) pair for one `/api/v1/agents/{slug}/...` call."""

    def __init__(self, user: dict, agent: dict, *, via_agent_chat: bool = False) -> None:
        self.user = user
        self.agent = agent
        self.via_agent_chat = via_agent_chat


AGENT_CHAT_SURFACES = frozenset({"web"})

OWNER_CREDENTIAL_REQUIRED = {
    "code": "agent_runtime_requires_owner_credential",
    "message": "This works only with your own sign-in, not from inside an agent's run or chat.",
}


def require_agent_runtime_principal(
    slug: str,
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> AgentRuntimePrincipal:
    """Auth dependency for every `/api/v1/agents/{slug}/...` runtime route.

    Any restricted principal is hard-denied — this surface needs a real
    (interactive-session or user-PAT) credential naming a single caller. An
    `AgentPrincipal` is the sandbox's own narrowed credential,
    which must never be able to drive the caller-facing agent API (nor
    read `user["id"]` off a frozen dataclass).

    The agent is resolved OWNED-OR-RUNNABLE (C2.3, shared-agent runtime):
    `agents_repo().get_runnable_by_slug` returns it either when `slug` is
    this caller's own slug, or — for an agent shared to them via a
    `ResourceType.AGENT` grant — when `slug` is the agent's id (slugs are
    only unique per-owner, so a grantee cannot name someone else's agent by
    a borrowed slug string; see that method's docstring). 404 either way a
    non-owner/non-grantee gets today — existence of another user's agent is
    never leaked.
    """
    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(status_code=403, detail=OWNER_CREDENTIAL_REQUIRED)

    agent = agents_repo().get_runnable_by_slug(user["id"], slug)
    if agent is None or agent.get("deleted_at") is not None:
        raise HTTPException(status_code=404, detail={"code": "agent_not_found"})

    pat_agent_id = agent_id_from_request(request)
    if pat_agent_id is not None and pat_agent_id != agent["id"]:
        raise HTTPException(status_code=403, detail={"code": "agent_pat_wrong_agent"})

    # Same check `app/api/chat.py::require_chat_access` gates the chat WS
    # route with — copying the call (not the mechanism), per the task
    # brief, since this dependency already needs its own composite
    # 404/403 ordering that `require_resource_access` doesn't expose.
    if not can_access(user["id"], ResourceType.CHAT.value, "chat", conn):
        raise HTTPException(status_code=403, detail={"code": "chat_access_denied"})

    return AgentRuntimePrincipal(user=user, agent=agent)


def refuse_paused_agent(agent: dict | None, caller_id: Any = None) -> None:
    from app.auth.run_identity import agent_run_block

    block = agent_run_block(agent, caller_id)
    if block:
        raise HTTPException(status_code=403, detail={"code": block})


def _is_agent_not_found(exc: HTTPException) -> bool:
    return exc.status_code == 404 and isinstance(exc.detail, dict) and exc.detail.get("code") == "agent_not_found"


def require_agent_creation_principal(
    slug: str,
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> AgentRuntimePrincipal:
    try:
        principal = require_agent_runtime_principal(slug, request, user, conn)
        refuse_paused_agent(principal.agent, (principal.user or {}).get("id"))
        return principal
    except HTTPException as exc:
        if (
            _is_agent_not_found(exc)
            and not isinstance(user, PRINCIPAL_TYPES)
            and agent_id_from_request(request) is None
            and not can_access(user["id"], ResourceType.CHAT.value, "chat", conn)
        ):
            raise HTTPException(status_code=403, detail={"code": "chat_access_denied"}) from None
        raise


def require_agent_usage_principal(
    slug: str,
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> AgentRuntimePrincipal:
    """Auth dependency for `GET /agents/{slug}/usage` and the run transcript (C2.4).

    Same owned-or-runnable chain as `require_agent_runtime_principal`,
    PLUS an admin READ fallback: an admin with no run grant on the agent
    may still view its usage totals. Deliberately NOT folded into
    `require_agent_runtime_principal` itself — that dependency also gates
    `/responses` (which actually RUNS the agent), and
    `agents_repo().get_runnable_by_slug` withholds admin god-mode there on
    purpose (its own docstring: "never an implicit run-any-agent grant").
    Viewing usage is a read, not a run, so it does not reopen that
    exclusion — the per-caller BREAKDOWN this principal unlocks is gated
    separately, in `get_agent_usage` itself, to owner-or-admin only (a
    plain runnable grantee still sees only the agent-level totals).
    """
    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(status_code=403, detail=OWNER_CREDENTIAL_REQUIRED)

    agent = agents_repo().get_runnable_by_slug(user["id"], slug)
    if agent is None and admin_reach(user["id"], conn):
        # Admin inspection fallback, by id only -- `slug` is only unique
        # within its OWNER's namespace (see `get_runnable_by_slug`'s
        # docstring), so an admin addressing a foreign agent by its bare
        # slug name would be guessing across owners; `get_by_id` is the
        # same unambiguous lookup the runnable path already uses for a
        # grantee.
        agent = agents_repo().get_by_id(slug)
    if agent is None or agent.get("deleted_at") is not None:
        raise HTTPException(status_code=404, detail={"code": "agent_not_found"})

    pat_agent_id = agent_id_from_request(request)
    if pat_agent_id is not None and pat_agent_id != agent["id"]:
        raise HTTPException(status_code=403, detail={"code": "agent_pat_wrong_agent"})

    if not can_access(user["id"], ResourceType.CHAT.value, "chat", conn):
        raise HTTPException(status_code=403, detail={"code": "chat_access_denied"})

    return AgentRuntimePrincipal(user=user, agent=agent)


def _agent_chat_owner_principal(slug: str, user: Any) -> AgentRuntimePrincipal:
    from app.auth.session_principal import AgentPrincipal
    from src.human_turn import HumanTurnRefused, verified_human_turn

    refused = HTTPException(status_code=403, detail=OWNER_CREDENTIAL_REQUIRED)
    if not isinstance(user, AgentPrincipal):
        raise refused
    agent = agents_repo().get_by_id(user.agent_id)
    if agent is None or agent.get("deleted_at") is not None or slug not in (user.agent_id, agent.get("slug")):
        raise refused
    owner_id = str(agent.get("owner_user_id") or "")
    if not owner_id or str(user.caller_user_id or "") != owner_id:
        raise refused
    owner = users_repo().get_by_id(owner_id)
    if owner is None:
        raise refused
    try:
        verified_human_turn(dict(owner), user.session_id, str(agent["id"]), AGENT_CHAT_SURFACES)
    except HumanTurnRefused:
        raise refused from None
    if not can_access(owner_id, ResourceType.CHAT.value, "chat"):
        raise HTTPException(status_code=403, detail={"code": "chat_access_denied"})
    return AgentRuntimePrincipal(user=dict(owner), agent=agent, via_agent_chat=True)


def require_agent_run_read_principal(
    slug: str,
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> AgentRuntimePrincipal:
    """`require_agent_runtime_principal` for reading an agent's runs, plus one narrow case: the agent's own
    session credential while its owner is typing to it in their web chat reads that same agent's runs as the
    owner. Every other restricted credential stays refused."""
    if isinstance(user, PRINCIPAL_TYPES):
        return _agent_chat_owner_principal(slug, user)
    return require_agent_runtime_principal(slug, request, user, conn)


def require_agent_run_transcript_principal(
    slug: str,
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> AgentRuntimePrincipal:
    """`require_agent_usage_principal` with the same owner-chat case as `require_agent_run_read_principal`."""
    if isinstance(user, PRINCIPAL_TYPES):
        return _agent_chat_owner_principal(slug, user)
    return require_agent_usage_principal(slug, request, user, conn)


def _require_chat_access(user: dict) -> None:
    if not can_access(user["id"], ResourceType.CHAT.value, "chat"):
        raise HTTPException(status_code=403, detail={"code": "chat_access_denied"})


def _job_payload_owner_id(job: dict) -> str | None:
    return (job.get("payload_json") or {}).get("owner_user_id")


def _job_payload_agent_id(job: dict) -> str | None:
    return (job.get("payload_json") or {}).get("agent_id")


def _owned_job_or_404(job_id: str, request: Request, user: dict) -> dict:
    """Resolve ``job_id`` to its row, applying the SAME owner + agent-PAT-
    scope check ``GET /api/v1/jobs/{job_id}`` uses — shared by
    :func:`get_agent_job` and the job-files routes below, so a caller who
    may read a job's status/result may read its files under exactly the
    same rule. 404 (never 403) for every refusal: an unknown job, a job
    belonging to a different owner, and (agent-PAT caller) a job created
    against a different agent than the PAT's own scope all collapse to the
    same response — existence is never leaked to a non-owner.
    """
    job = jobs_repo().get(job_id)
    if job is None or _job_payload_owner_id(job) != user.get("id"):
        raise HTTPException(status_code=404, detail={"code": "job_not_found"})

    pat_agent_id = agent_id_from_request(request)
    if pat_agent_id is not None and pat_agent_id != _job_payload_agent_id(job):
        raise HTTPException(status_code=404, detail={"code": "job_not_found"})

    return job


def _job_session_id(job: dict) -> str | None:
    """The chat/session id an ``agent_response`` job's run wrote its outputs
    to, or ``None`` when the run has not reached one yet.

    Checked in the order a job can actually carry it:

    - ``payload_json["result"]["session_id"]`` — set by ``jobs_repo().
      complete()`` once the job is ``done`` (every success/degrade shape in
      ``app/worker/kinds.py::_run_agent_response`` includes it).
    - ``payload_json["chat_id"]`` — set at ENQUEUE time for a `"continue"`
      mode job (the sync-timeout degrade resumes waiting on a session that
      already exists), so it is available even before that job completes.
    - the structured error body ``_serialize_error`` parses out of
      ``jobs.error`` for a ``turn_failed``/``schema_validation_failed``/
      ``evaluator_unavailable`` failure — the turn still reached a session
      (and may have written files to it) before it failed.

    A job still ``queued``/``running`` in `"fresh"` mode (background from the
    start, not yet completed) has none of these — ``None`` is the honest
    answer, not a 404: the job is real, it just has not produced a session
    yet.
    """
    payload = job.get("payload_json") or {}
    result = payload.get("result")
    if isinstance(result, dict) and result.get("session_id"):
        return str(result["session_id"])
    chat_id = payload.get("chat_id")
    if chat_id:
        return str(chat_id)
    error = _serialize_error(job.get("error"))
    if isinstance(error, dict) and error.get("session_id"):
        return str(error["session_id"])
    return None


def _serialize_error(raw_error: str | None) -> Any:
    """`jobs.error` is a plain string for every kind (see
    `src/repositories/jobs.py::fail`) — for `agent_response` specifically, a
    `ConcurrencyCapHit` re-raised from `app/worker/kinds.py::_run_agent_response`
    carries a recognizable `_CONCURRENCY_CAP_ERROR_PREFIX`. Strip it back off
    into a structured `{"code": "concurrency_cap", "message": ...}` so a
    caller can branch on `error.code` instead of string-matching; any other
    error string is returned unchanged (plain string), preserving the
    existing wire shape for every other failure mode.

    A schema-validation failure on a background/degraded run (C13) carries
    `_SCHEMA_VALIDATION_ERROR_PREFIX` followed by a JSON object (`code`,
    `message`, `session_id`, `usage`, `raw_answer` — see
    `app/worker/kinds.py::_run_agent_response`'s own validation branch) —
    parsed back out the same way. A malformed/truncated JSON body (should be
    unreachable — it's always this module's own `json.dumps` on the way in)
    falls back to the raw string rather than raising."""
    if raw_error == "message_too_long":
        return {"code": "message_too_long", "message": "message exceeds the current character limit"}
    if raw_error is not None and raw_error.startswith(_CONCURRENCY_CAP_ERROR_PREFIX):
        return {"code": "concurrency_cap", "message": raw_error[len(_CONCURRENCY_CAP_ERROR_PREFIX) :]}
    for prefix in (
        _SCHEMA_VALIDATION_ERROR_PREFIX,
        _TURN_FAILED_ERROR_PREFIX,
        _EVALUATOR_UNAVAILABLE_ERROR_PREFIX,
        _MANDATE_REFUSED_ERROR_PREFIX,
        START_DEADLINE_ERROR_PREFIX,
        *(f"{code}: " for code in agent_outcome.CANCELLED_ERROR_CODES),
    ):
        if raw_error is not None and raw_error.startswith(prefix):
            try:
                return json.loads(raw_error[len(prefix) :])
            except (ValueError, TypeError):
                return raw_error
    return raw_error


def _serialize_job(job: dict) -> dict:
    payload = job.get("payload_json") or {}
    result = payload.get("result")

    def _iso(v: Any) -> str | None:
        return v.isoformat() if v is not None else None

    return {
        "id": job["id"],
        "status": _PUBLIC_STATUS_MAP.get(job["status"], job["status"]),
        "result": result,
        "error": _serialize_error(job.get("error")),
        "session_id": _job_session_id(job),
        "created_at": _iso(job.get("created_at")),
        "finished_at": _iso(job.get("finished_at")),
    }


@router.post(
    "/agents/{slug}/responses",
    responses={
        429: {
            "model": AgentResponseFailureOut,
            "description": "The agent's monthly token budget is spent (`budget_exhausted`) or its concurrency cap is hit",
        },
        502: {
            "model": AgentResponseFailureOut,
            "description": "The turn failed with nothing answered, such as an engine error",
        },
    },
)
async def create_agent_response(
    slug: str,
    body: AgentResponseRequest,
    request: Request,
    response: Response,
    principal: AgentRuntimePrincipal = Depends(require_agent_creation_principal),
) -> dict:
    """Audit wrapper around `_create_agent_response_impl` (F2b — audit-
    full-coverage plan, Task 4): writes one `agent.invoke` row right after
    auth/scope resolution (`require_agent_runtime_principal` above already
    ran) and BEFORE the actual run/enqueue starts — so a crash inside
    `run_one_shot`/the background enqueue still leaves a row behind. A
    second row, with `result="error:<class>"`, is written only when the
    call fails (mirrors the `query.remote` error-path precedent,
    `app/api/query.py`). `client_ip`/`correlation_id`/`client_kind` are
    left to autofill (`src.audit_context`) — this is a plain HTTP handler.
    """
    deny_in_artifact_conversation(request)
    user = principal.user
    mode = "job" if body.background else "sync"
    log_safe(
        user_id=user["id"],
        action="agent.invoke",
        resource=f"agent:{slug}",
        params={"session": None, "mode": mode},
    )
    try:
        return await _create_agent_response_impl(slug, body, request, response, principal)
    except Exception as exc:
        log_safe(
            user_id=user["id"],
            action="agent.invoke",
            resource=f"agent:{slug}",
            params={"mode": mode},
            result=f"error:{type(exc).__name__}",
        )
        raise


#: Token types that mean "a person is driving this right now". Anything
#: else presenting a valid credential is a program.
_INTERACTIVE_TOKEN_TYPES = frozenset({"session", "agent_session"})


def _mandate_refusal(exc: MandateRefused) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"code": exc.code, "message": str(exc)})


def _check_run_mandate(request: Request, user: dict, agent: dict, spec: MandateSpec) -> None:
    require_wallet_spending_enabled()
    require_human_credential(request, user)
    try:
        check_mandate_request(user, spec, agent["id"])
    except MandateRefused as exc:
        raise _mandate_refusal(exc) from None


def _trigger_kind_for_request(request: Request) -> str:
    """`manual` for an interactive session credential, `api` for any PAT."""
    payload = getattr(request.state, "token_payload", None)
    typ = (payload or {}).get("typ")
    return "manual" if typ in _INTERACTIVE_TOKEN_TYPES else "api"


def _abandon_run(run_id: str | None, error_code: str, message: str) -> None:
    """Close a run whose request was refused before any work began.

    The row is opened before dispatch on purpose (a turn that never returns
    must still leave a trace), but a request refused at the door — chat
    disabled, the concurrency cap, a failed enqueue — started no work at
    all. Without this it would sit at `queued` forever with no job and no
    session, and nothing downstream could ever repair it: a phantom
    in-flight run on every surface.

    `cancelled` rather than `failed`: the agent did not fail, the request
    was turned away. `needs_attention` deliberately stays false for it.
    """
    if not run_id:
        return
    _run_repo_best_effort(
        "close_run(abandoned)",
        agent_runs_repo().close_run,
        run_id,
        "cancelled",
        error_code=error_code,
        error_message=message[:2000] or None,
    )


def _bind_run_to_job(run_id: str, job_id: str) -> None:
    """Bind a run to its job, or retire the run if the binding fails.

    ``job_id`` is the ONLY link the worker has back to the run — it marks
    running, closes, and reconciles by job id — so a binding that did not
    happen leaves a row nothing can ever reach: the worker's close finds
    nothing, and reconciliation looks up by the same missing link. Swallowing
    the failure (as a plain best-effort write does) therefore does not
    degrade gracefully, it manufactures a permanent phantom.

    So: bind, and on failure close the provisional run instead of pretending
    it is queued behind a job it is not attached to. On success, reconcile —
    the enqueue woke an idle worker at once, so this job may already be
    running or finished and the worker's own writes found no row yet.
    """
    try:
        bound = agent_runs_repo().attach_job(run_id, job_id)
    except Exception:
        logger.warning("agent_runs attach_job raised for run %s (non-fatal)", run_id, exc_info=True)
        bound = False
    if not bound:
        _abandon_run(run_id, "attach_failed", f"could not bind the run to job {job_id}")
        return
    reconcile_run_with_job(job_id)


def _open_response_run(
    agent: dict[str, Any],
    user: dict[str, Any],
    prompt: str,
    trigger_kind: str,
) -> str | None:
    from app.chat.agent_use import AgentUnavailable, using_agent

    run_id = f"run_{uuid.uuid4().hex[:16]}"
    try:
        with using_agent(str(agent["id"])):
            agent_runs_repo().open_run(
                id=run_id,
                agent_id=agent["id"],
                owner_user_id=agent["owner_user_id"],
                trigger_kind=trigger_kind,
                prompt=prompt,
                triggered_by_user_id=user.get("id"),
                started_at=datetime.now(UTC),
            )
    except AgentUnavailable as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from None
    except RequiresPostgresBackend:
        return None
    except Exception:
        logger.warning("agent %s: could not open an agent_runs row", agent.get("id"), exc_info=True)
        raise _run_record_unavailable() from None
    return run_id


def _run_record_unavailable(code: str = "run_record_unavailable") -> HTTPException:
    return HTTPException(
        status_code=503,
        detail={"code": code, "message": "the run could not be recorded, so it was not started; retry"},
    )


def _bind_sync_run(run_id: str) -> Callable[[str, str], str]:
    def bind(chat_id: str, turn_id: str) -> str:
        return agent_runs_repo().bind_dispatch(run_id, chat_id, turn_id)

    return bind


@contextlib.contextmanager
def _abandon_run_on_dispatch_failure(run_id: str | None) -> Iterator[None]:
    """Never let a run survive its own dispatch as a phantom.

    The run row is opened BEFORE dispatch so queued work is visible at once,
    which means every raising path between that open and a terminal write
    owns a row nothing else can reach: it has no job id, so no worker will
    find it, and no later request knows it exists. The enumerated refusals
    (chat disabled, the concurrency cap) call :func:`_abandon_run` with
    their own error code; this covers the rest — a failing ``enqueue``, or
    anything raising out of the synchronous leg.

    Re-entrant with those explicit calls by construction: ``close_run`` only
    writes a row that is still non-terminal, so a run already abandoned or
    already closed keeps the precise status it was given.
    """
    try:
        yield
    except BaseException as exc:
        _abandon_run(run_id, "dispatch_failed", f"{type(exc).__name__}: {exc}")
        raise


def _run_repo_best_effort(what: str, fn: Any, *args: Any, **kwargs: Any) -> None:
    """Call one ``agent_runs`` write, swallowing whatever it raises.

    Same rationale as :func:`_open_response_run`, factored out because the
    close/attach paths sit on the request's SUCCESS path, where a raise would
    turn a completed, already-charged turn into a 500.
    """
    try:
        fn(*args, **kwargs)
    except Exception:
        logger.warning("agent_runs %s failed (non-fatal)", what, exc_info=True)


def _close_sync_run(
    run_id: str,
    agent: dict[str, Any],
    run_result: dict[str, Any],
    usage: dict[str, int],
    status_code: int,
    result_body: dict[str, Any],
    outcome: Any = None,
    terminal_status: str | None = None,
) -> None:
    """Close the run for a synchronous turn that completed in-request.

    ``terminal_status`` files that status instead of the one ``status_code`` implies: a request
    the client cancelled is ``cancelled``, as in :func:`_abandon_run`, not a failure of the agent.

    ``outcome`` is the schema-validated ``parsed`` object from
    ``response_format`` handling (never the raw/invalid shape — the caller
    only passes it when validation actually succeeded) and lands in
    ``agent_runs.outcome_json``, the durable state a LATER scheduled run of
    the same agent can read back. A validated JSON ``null`` answer records
    no outcome (``close_run`` treats ``None`` as absent) — documented in
    ``docs/api-reference.md``.
    """
    ok = status_code == 200
    cost = measured_cost_usd(agent["id"], run_result.get("chat_id"))
    # A still-successful sync turn that auto-denied a tool call nobody was
    # there to approve is flagged rather than closed clean — see
    # `src.agent_runs.unattended_denial_outcome`. Only ever demotes
    # `succeeded`: a request that failed (`ok is False`) already has the
    # owner's attention through that status.
    status, attention_reason = unattended_denial_outcome(run_result, "succeeded" if ok else "failed")
    if status == "failed":
        attention_reason = failure_attention_reason(str(result_body.get("code") or ""))
    if terminal_status is not None:
        status, attention_reason = terminal_status, None
    attention_tool = unattended_denied_tool(run_result, status)
    private = session_audience.is_private(run_result.get("chat_id"))
    _run_repo_best_effort(
        "close_run",
        close_run_with_outcome_fallback,
        agent_runs_repo().close_run,
        run_id,
        status,
        completion_verified=completion_verified(run_result.get("completion")),
        summary=summarize_answer(run_result.get("answer")) if ok and not private else None,
        session_id=run_result.get("chat_id"),
        outcome=None if private else outcome,
        attention_reason=attention_reason,
        attention_tool=attention_tool,
        error_code=None if ok else str(result_body.get("code") or "response_not_returned"),
        error_message=None if ok else (str(result_body.get("message") or "")[:2000] or None),
        tokens_input=usage.get("input"),
        tokens_output=usage.get("output"),
        tokens_cache_read=usage.get("cache_read"),
        tokens_cache_creation=usage.get("cache_creation"),
        # Priced per `llm_usage` row at the model each call actually used —
        # see `measured_cost_usd`. Summing the turn's tokens and pricing
        # them at `agent["model"]` would reprice the whole run whenever an
        # owner edits the agent mid-flight. Measured BEFORE the call, and
        # self-guarding, because a keyword argument is built before the
        # `_run_repo_best_effort` frame that would otherwise swallow it —
        # this sits on the request's success path.
        cost_usd=cost,
    )


def _cancelled_sync_body(run_id: str, run_result: dict[str, Any], usage: dict[str, int]) -> dict[str, Any] | None:
    try:
        run = agent_runs_repo().get(run_id)
    except Exception:
        logger.warning("agent run %s: could not read its committed status", run_id, exc_info=True)
        return None
    if not run or run.get("status") != "cancelled" or run.get("cancel_requested_at") is None:
        return None
    code = agent_outcome.cancel_code_for(run.get("cancel_requested_by"))
    return {
        "code": code,
        "message": agent_outcome.cancel_message(code),
        "session_id": run_result.get("chat_id"),
        "usage": usage,
        "partial_answer": agent_outcome.first_answer(run_result.get("answer")),
        "run_id": run_id,
    }


def _refused_sync_body(run_id: str | None, exc: RunDispatchRefused) -> dict[str, Any]:
    code = RUN_CANCELLED
    try:
        run = agent_runs_repo().get(run_id) if run_id else None
        if run:
            code = agent_outcome.cancel_code_for(run.get("cancel_requested_by"))
    except Exception:
        logger.warning("agent run %s: could not read who cancelled it", run_id, exc_info=True)
    body: dict[str, Any] = {"code": code, "message": agent_outcome.cancel_message(code), "partial_answer": None}
    if run_id:
        body["run_id"] = run_id
    return body


async def _create_agent_response_impl(
    slug: str,
    body: AgentResponseRequest,
    request: Request,
    response: Response,
    principal: AgentRuntimePrincipal,
) -> dict:
    user, agent = principal.user, principal.agent
    # `app.middleware.request_id.RequestIdMiddleware` (mounted globally in
    # `app/main.py`) already assigns/propagates the per-request id into this
    # contextvar AND appends it as the `x-request-id` RESPONSE header on
    # every request — this router echoes the SAME value into the body
    # rather than minting (and separately header-setting) its own, which
    # would otherwise land as a second, comma-joined `x-request-id` value.
    request_id = request_id_var.get() or uuid.uuid4().hex
    if body.mandate is not None:
        _check_run_mandate(request, user, agent, body.mandate)

    response_format = body.response_format
    effective_input = body.input
    if response_format is not None:
        effective_input = f"{body.input}\n\n{schema_directive(response_format)}"
    raw_body = await request.body()
    request_hash = hashlib.sha256(raw_body).hexdigest()
    idem_key = request.headers.get("Idempotency-Key")

    if idem_key:
        existing = idempotency_repo().get(idem_key, user["id"], agent["id"])
        if existing is not None:
            _raise_for_existing_idempotency_row(existing, request_hash)
            response.status_code = existing["status_code"]
            if existing["status_code"] == 503:
                # A stored 503 is the evaluator outage (below); its replay says when to try again too.
                response.headers["Retry-After"] = str(_EVALUATOR_RETRY_AFTER_S)
            return json.loads(existing["response_body"])

    if len(effective_input) > chat_message_max_chars():
        raise HTTPException(status_code=422, detail={"code": "message_too_long"})

    if idem_key:
        # Reserve the key BEFORE doing any of the actual work below — closes
        # the double-execution race where two concurrent requests under the
        # same key both miss the `get()` above. A conflict here means
        # another request won the race (or left a row `get()` itself would
        # have already caught, but the timing landed between our `get()` and
        # this `reserve()`); re-fetch to decide which 409 applies.
        reserved = idempotency_repo().reserve(idem_key, user["id"], agent["id"], request_hash)
        if not reserved:
            conflict = idempotency_repo().get(idem_key, user["id"], agent["id"])
            if conflict is not None:
                _raise_for_existing_idempotency_row(conflict, request_hash)
            # `conflict` is `None` here only in a vanishingly unlikely timing
            # window (the conflicting row expired/was cleared between our
            # failed `reserve()` and this re-fetch) — ask the caller to
            # retry rather than silently double-executing.
            raise HTTPException(status_code=409, detail={"code": "idempotency_key_in_flight"})

    timeout_s = _clamp_timeout(body.timeout_s)
    metadata = body.metadata or {}

    # NOTE: a reservation made above is deliberately left in place if
    # anything below raises (including a `ConcurrencyCapHit`-derived 429) —
    # it self-clears once `RESERVATION_TTL_S` elapses (see
    # `IdempotencyRepository.reserve`'s docstring), so a genuine retry under
    # the same key is never permanently blocked, just possibly rate-limited
    # to that window.
    # `manual` means a person pressed Run in an interactive session; every
    # PAT-authenticated call is `api`. Read from the VERIFIED token type, not
    # from `agent_id_from_request`: that helper only recognizes an agent PAT
    # (`typ == "agent_pat"`), so an ordinary user PAT — which this runtime
    # also accepts — would have been filed as if a human had been sitting
    # there, quietly wrong in exactly the trigger filter this column exists
    # to serve.
    trigger_kind = _trigger_kind_for_request(request)
    # The CALLER-authored input, not `effective_input`. The run row is the
    # record an owner reads to see what their agent was asked, and the
    # schema directive appended above is ours, not theirs — storing it would
    # end every structured-output run's prompt with the same boilerplate and
    # make the record stop matching the request that produced it. Nothing is
    # lost: the directive is derived from `response_format`.
    run_id = _open_response_run(agent, user, body.input, trigger_kind)
    with _abandon_run_on_dispatch_failure(run_id):
        origin = await asyncio.to_thread(origin_for_request, request, user)

    # Every exit from the dispatch below must leave the run row in a
    # state something can still act on. The explicit `_abandon_run`
    # calls inside carry precise error codes for the conditions they
    # know about; this catches the ones nobody enumerated — an enqueue
    # that fails, or anything raising out of the synchronous leg — which
    # would otherwise strand a `queued` run with no job id and no worker
    # able to ever close it. Re-abandoning an already-closed run is a
    # no-op: `close_run` is guarded on the row being non-terminal.
    durable = agent_jobs.durable_runs_enabled()
    with _abandon_run_on_dispatch_failure(None if durable else run_id):
        if durable:
            status_code, result_body = await _durable_agent_response(
                body,
                user,
                agent,
                run_id,
                effective_input,
                origin,
                timeout_s,
                request_id,
                response,
                lambda accepted: _fulfil_idempotency(idem_key, user, agent, request_hash, accepted, 202),
            )
        elif body.background:
            fresh_payload = {
                "mode": "fresh",
                "owner_user_id": user["id"],
                "owner_email": user["email"],
                "agent_id": agent["id"],
                "prompt": effective_input,
                "metadata": metadata,
                "response_format": response_format,
                "origin": origin,
            }
            if body.mandate is not None:
                fresh_payload["mandate"] = body.mandate.model_dump()
                fresh_payload["mandate_id"] = uuid.uuid4().hex
            if run_id and use_pg():
                job = agent_jobs.create_legacy_job(fresh_payload, run_id=run_id)
            else:
                job = jobs_repo().enqueue(
                    JOB_KIND, fresh_payload, max_attempts=job_max_attempts(JOB_KIND, fresh_payload)
                )
            status_code = 202
            result_body: dict = {"job_id": job["id"]}
            # `run_id` rides along whenever the row could be opened (Postgres
            # app-state only, see `_open_response_run`) — it hands a NON-admin
            # caller a handle on the RUN: `agent_run_get` /
            # `GET /api/v1/agents/{slug}/runs/{run_id}` are owner-or-runnable-
            # grantee scoped, unlike the admin-only generic `GET
            # /api/jobs/{job_id}` (#2493). It is not the answer path — this
            # run kind closes with a capped `summary` and leaves
            # `outcome_json` null (`app/chat/agent_run_close.py`), so the
            # result itself comes from the owner-scoped
            # `GET /api/v1/jobs/{job_id}` (MCP `agent_job_get`). Included even
            # if the bind below fails and abandons the run — the row still
            # exists, and its `error_code` then explains why it went no
            # further.
            if run_id:
                result_body["run_id"] = run_id
                if not job.get("run_id"):
                    _bind_run_to_job(run_id, job["id"])
        else:
            manager = get_current_chat_manager()
            if manager is None and not runs_in_process(agent):
                _abandon_run(run_id, "chat_disabled", "chat is not enabled on this process")
                raise HTTPException(status_code=503, detail={"code": "chat_disabled"})

            mandate_kwargs: dict[str, Any] = {"mandate": body.mandate} if body.mandate is not None else {}
            if response_format is not None:
                mandate_kwargs["response_format"] = response_format
            if run_id:
                mandate_kwargs["bind_run"] = _bind_sync_run(run_id)
                mandate_kwargs["run_id"] = run_id
            refused: RunDispatchRefused | None = None
            try:
                run_result = await run_one_shot(
                    manager,
                    user_email=user["email"],
                    agent_id=agent["id"],
                    prompt=effective_input,
                    timeout_s=timeout_s,
                    owner_user_id=user["id"],
                    origin=origin,
                    **mandate_kwargs,
                )
            except MandateRefused as exc:
                _abandon_run(run_id, "mandate_refused", str(exc))
                raise _mandate_refusal(exc) from None
            except AgentUnavailable as exc:
                _abandon_run(run_id, exc.code, str(exc))
                raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from None
            except RunDispatchRefused as exc:
                _abandon_run(run_id, exc.code, str(exc))
                if exc.code != RUN_CANCELLED:
                    raise _run_record_unavailable(exc.code) from None
                refused = exc
            except ComputerStartFailed as exc:
                await asyncio.to_thread(_abandon_run, run_id, exc.code, str(exc))
                raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from None
            except ConcurrencyCapHit as exc:
                _abandon_run(run_id, "concurrency_cap", str(exc))
                # Mirrors `app/api/chat.py::create_session`'s 429 for the same
                # underlying condition — this router's own `detail.code`
                # envelope shape (every other error here uses `code`, not
                # `chat.py`'s `kind`).
                raise HTTPException(status_code=429, detail=concurrency_cap_detail(exc)) from exc
            except RuntimeError as exc:
                if str(exc) in agent_outcome.SENDER_LIMIT_MESSAGES:
                    limit_detail = {"code": str(exc), "message": agent_outcome.SENDER_LIMIT_MESSAGES[str(exc)]}
                    await asyncio.to_thread(_abandon_run, run_id, limit_detail["code"], limit_detail["message"])
                    await asyncio.to_thread(
                        _fulfil_idempotency, idem_key, user, agent, request_hash, {"detail": limit_detail}, 429
                    )
                    raise HTTPException(status_code=429, detail=limit_detail) from exc
                if str(exc) != "message_too_long":
                    raise
                _abandon_run(run_id, "message_too_long", "message exceeds the current character limit")
                _fulfil_idempotency(idem_key, user, agent, request_hash, {"detail": {"code": "message_too_long"}}, 422)
                raise HTTPException(status_code=422, detail={"code": "message_too_long"}) from exc

            if refused is not None:
                status_code = 409
                result_body = _refused_sync_body(run_id, refused)
            elif run_result["timed_out"] and not (run_result["answer"] and run_result.get("turn_ended")):
                # Genuine timeout with nothing usable collected yet. The turn
                # keeps running server-side — this only bounds the WAIT.
                # Degrade to a background job that resumes waiting on the SAME
                # chat_id (no re-send of the prompt).
                continue_payload = {
                    "mode": "continue",
                    "owner_user_id": user["id"],
                    "owner_email": user["email"],
                    "agent_id": agent["id"],
                    "chat_id": run_result["chat_id"],
                    "metadata": metadata,
                    "response_format": response_format,
                }
                if run_result.get("turn_id"):
                    continue_payload["expected_turn_id"] = run_result["turn_id"]
                if run_result.get("runtime"):
                    continue_payload["runtime"] = run_result["runtime"]
                job = jobs_repo().enqueue(
                    JOB_KIND, continue_payload, max_attempts=job_max_attempts(JOB_KIND, continue_payload)
                )
                status_code = 202
                result_body = {"job_id": job["id"]}
                # See the `body.background` branch above for why `run_id`
                # rides along here too (#2493) — same non-admin run handle,
                # this time for the sync-timeout degrade.
                if run_id:
                    result_body["run_id"] = run_id
                    _bind_run_to_job(run_id, job["id"])
            else:
                # Either the turn genuinely completed, OR the wait timed out but
                # the sink had already collected an answer beforehand (e.g. the
                # "done" frame landed in the small window right after the last
                # assistant_message frame but before asyncio.wait_for's timeout
                # fired) — serve it now rather than degrading to a background
                # job for an answer already in hand.
                usage_accumulator_flush()
                usage = usage_for_session(agent["id"], run_result["chat_id"])

                # C13: a schema_validation_failed 422 must not orphan a paid run
                # — the run already spent tokens and has a session_id/usage/raw
                # answer in hand. Build a structured 422 body (not an
                # HTTPException) so it flows through the SAME idempotency-store
                # path below as every other terminal response: a retry under the
                # same Idempotency-Key replays this 422 verbatim instead of
                # re-running `run_one_shot`.
                # The caller's schema is evaluated in a child process and the wait for it
                # is bounded, but it IS a wait: `validate_async` keeps it off this event loop
                # and off the executor the rest of the API shares (`app.chat.structured_output`).
                evaluator_fault: EvaluatorUnavailable | None = None
                try:
                    ok, parsed, validation_error = await validate_async(run_result["answer"], response_format)
                except EvaluatorUnavailable as exc:
                    # The evaluator itself failed: NOT a verdict on the caller's schema (see
                    # `EvaluatorUnavailable`), so it must not become a 422 that is cached for a
                    # day. The answer and its usage are kept; below it is a retryable 503.
                    ok, parsed, validation_error, evaluator_fault = False, None, None, exc
                except asyncio.CancelledError:
                    # The client stopped waiting AFTER the turn was paid for. Record the run with
                    # the session and usage in hand before the cancellation goes on: the dispatch
                    # guard files a cancelled request without either, and the first terminal write
                    # is the one a run keeps.
                    if run_id:
                        _close_sync_run(
                            run_id,
                            agent,
                            run_result,
                            usage,
                            499,
                            {
                                "code": "cancelled_during_validation",
                                "message": (
                                    "the request was cancelled after the turn finished, "
                                    "while its answer was being validated"
                                ),
                            },
                            terminal_status="cancelled",
                        )
                    raise
                outcome = agent_outcome.classify(
                    run_result,
                    usage,
                    response_format,
                    agent_outcome.AnswerCheck(ok, parsed, validation_error, evaluator_fault),
                )
                status_code = agent_outcome.http_status(outcome)
                if outcome.failure is not None:
                    result_body = agent_outcome.failure_body(outcome)
                    if status_code == 503:
                        response.headers["Retry-After"] = str(_EVALUATOR_RETRY_AFTER_S)
                else:
                    result_body = {
                        "answer": run_result["answer"],
                        "session_id": run_result["chat_id"],
                        "response_id": uuid.uuid4().hex,
                        "usage": usage,
                        "agent_config_hash": agent_config_hash(agent),
                        "request_id": request_id,
                    }
                    if response_format is not None:
                        result_body["parsed"] = parsed
                    if run_result.get("review") is not None:
                        result_body["review"] = run_result["review"]
                    result_body.update(
                        await asyncio.to_thread(snapshot_for_chat, run_result["chat_id"], agent, user["id"], "api")
                        or {}
                    )

                # A SYNC turn that finished here is never seen by the worker, so
                # this is the only place its run can be closed. A 422 closes the
                # run too rather than abandoning it: it spent tokens and holds a
                # session id (the C13 note above), and leaving it `queued`
                # forever would show a phantom in-flight run on every surface.
                if run_id:
                    # `ok` alone is not enough here: `validate()` returns
                    # `(True, None, None)` as a no-op pass-through when no
                    # `response_format` was requested at all, so `parsed` is
                    # always `None` in that case anyway — the explicit
                    # `response_format is not None` guard documents that
                    # this is never persisted as a *coincidentally* empty
                    # outcome. A validation FAILURE (`ok` is False) must
                    # never persist the raw/invalid shape either.
                    #
                    # A wait that timed out with a partial answer in hand is
                    # served above, but it is not the turn's FINAL answer — the
                    # turn is still generating server-side — so it is never
                    # recorded as the run's outcome (the worker skips validation
                    # on timed-out legs for the same reason).
                    persist_outcome = response_format is not None and ok and not run_result.get("timed_out")
                    _close_sync_run(
                        run_id,
                        agent,
                        run_result,
                        usage,
                        status_code,
                        result_body,
                        outcome=parsed if persist_outcome else None,
                    )
                    cancelled_body = _cancelled_sync_body(run_id, run_result, usage)
                    if cancelled_body is not None:
                        status_code, result_body = 409, cancelled_body

    response.status_code = status_code

    _fulfil_idempotency(idem_key, user, agent, request_hash, result_body, status_code)

    return result_body


def _fulfil_idempotency(
    idem_key: str | None, user: dict, agent: dict, request_hash: str, result_body: dict, status_code: int
) -> None:
    if not idem_key:
        return
    idempotency_repo().fulfill(
        idem_key,
        user["id"],
        agent["id"],
        request_hash,
        json.dumps(result_body),
        status_code,
        ttl_s=_SERVICE_FAULT_REPLAY_TTL_S if status_code in (429, 503) else _idempotency_ttl_s(),
    )


async def _outlast_cancellation(future: asyncio.Future) -> Any:
    while not future.done():
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.wait({future})
    if future.cancelled() or future.exception() is not None:
        return None
    return future.result()


def _accept_despite_cancellation(fulfil_accepted: Callable[[dict], None], accepted: dict) -> None:
    try:
        fulfil_accepted(accepted)
    except Exception:
        logger.warning(
            "agent job %s: could not record the accepted response of a cancelled request", accepted, exc_info=True
        )


async def _durable_agent_response(
    body: AgentResponseRequest,
    user: dict,
    agent: dict,
    run_id: str | None,
    effective_input: str,
    origin: str | None,
    timeout_s: int,
    request_id: str,
    response: Response,
    fulfil_accepted: Callable[[dict], None],
) -> tuple[int, dict]:
    payload: dict[str, Any] = {
        "mode": "fresh",
        "owner_user_id": user["id"],
        "owner_email": user["email"],
        "agent_id": agent["id"],
        "prompt": effective_input,
        "metadata": body.metadata or {},
        "response_format": body.response_format,
        "origin": origin,
    }
    if body.mandate is not None:
        payload["mandate"] = body.mandate.model_dump()
        payload["mandate_id"] = uuid.uuid4().hex
    create = asyncio.ensure_future(asyncio.to_thread(agent_jobs.create_job, payload, run_id=run_id))
    cancelled: asyncio.CancelledError | None = None
    with _abandon_run_on_dispatch_failure(run_id):
        try:
            job = await asyncio.shield(create)
        except asyncio.CancelledError as exc:
            job = await _outlast_cancellation(create)
            if job is None:
                raise
            cancelled = exc
    accepted: dict = {"job_id": job["id"]}
    if run_id:
        accepted["run_id"] = job.get("run_id") or run_id
    if cancelled is not None:
        _accept_despite_cancellation(fulfil_accepted, accepted)
        raise cancelled
    if body.background:
        return 202, accepted
    loop = asyncio.get_running_loop()
    try:
        finished = await agent_jobs.wait_for_terminal(job["id"], loop.time() + timeout_s)
    except asyncio.CancelledError:
        _accept_despite_cancellation(fulfil_accepted, accepted)
        raise
    if finished is None:
        return 202, accepted
    return _durable_sync_response(finished, agent, request_id, body.response_format, response)


def _durable_sync_response(
    job: dict, agent: dict, request_id: str, response_format: Any, response: Response
) -> tuple[int, dict]:
    if job["status"] == "done":
        result = (job.get("payload_json") or {}).get("result") or {}
        body = {
            "answer": result.get("answer"),
            "session_id": result.get("session_id"),
            "response_id": uuid.uuid4().hex,
            "usage": result.get("usage") or {},
            "agent_config_hash": agent_config_hash(agent),
            "request_id": request_id,
        }
        if response_format is not None:
            body["parsed"] = result.get("parsed")
        body.update({key: result[key] for key in SNAPSHOT_KEYS if key in result})
        return 200, body
    error = str(job.get("error") or "")
    cancelled = agent_outcome.parse_cancelled_error(error)
    if cancelled is not None:
        return 409, agent_outcome.cancelled_response_body(cancelled)
    if error.startswith(_CONCURRENCY_CAP_ERROR_PREFIX):
        raise HTTPException(
            status_code=429,
            detail={"code": "concurrency_cap", "hint": error[len(_CONCURRENCY_CAP_ERROR_PREFIX) :]},
        )
    serialized = _serialize_error(error)
    if isinstance(serialized, dict) and serialized.get("code") == "message_too_long":
        return 422, {"detail": {"code": "message_too_long"}}
    if isinstance(serialized, dict) and error.startswith(_MANDATE_REFUSED_ERROR_PREFIX):
        raise HTTPException(
            status_code=int(serialized.get("status") or 422),
            detail={"code": serialized.get("code"), "message": serialized.get("message")},
        )
    if isinstance(serialized, dict):
        if error.startswith(_SCHEMA_VALIDATION_ERROR_PREFIX):
            return 422, serialized
        if error.startswith(_EVALUATOR_UNAVAILABLE_ERROR_PREFIX):
            response.headers["Retry-After"] = str(_EVALUATOR_RETRY_AFTER_S)
            return 503, serialized
        return agent_outcome.turn_failed_status(serialized.get("code")), serialized
    code = "outcome_unknown" if error in UNKNOWN_OUTCOME_ERRORS else "job_failed"
    return 502, {"code": code, "message": error}


def _raise_for_existing_idempotency_row(row: dict, request_hash: str) -> None:
    """Shared 409 decision for a live idempotency-key row that isn't a
    fulfilled replay hit yet: an in-flight reservation
    (`response_body IS NULL`, still within `RESERVATION_TTL_S`) is
    `idempotency_key_in_flight`; ANY row (reservation or fulfilled) whose
    `request_hash` doesn't match the incoming request is
    `idempotency_key_reuse`. A fulfilled row with a matching hash is left
    for the caller to replay — this only raises, it never returns a value."""
    if row["request_hash"] != request_hash:
        raise HTTPException(status_code=409, detail={"code": "idempotency_key_reuse"})
    if row.get("response_body") is None:
        raise HTTPException(status_code=409, detail={"code": "idempotency_key_in_flight"})


def usage_accumulator_flush() -> None:
    """Flush the broker's batched `llm_usage` ledger before summing this
    session's usage — a just-finished turn's rows may still be sitting in
    the in-memory buffer otherwise. A thin, mockable indirection over
    `app.api.broker_agent_policy.usage_accumulator.flush()` (deferred
    import: this router must not carry an import-time dependency on the
    broker module)."""
    try:
        from app.api.broker_agent_policy import usage_accumulator

        usage_accumulator.flush()
    except Exception:
        logger.exception("usage_accumulator.flush() failed — usage totals may undercount this response")


#: `?period=YYYY-MM` query param format — same shape `llm_usage_repo()`'s
#: `strftime(created_at, '%Y-%m')` / `to_char(created_at, 'YYYY-MM')`
#: comparisons expect on both backends.
_PERIOD_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def _current_year_month() -> str:
    return datetime.now(UTC).strftime("%Y-%m")


@router.get("/agents/{slug}/usage")
async def get_agent_usage(
    slug: str,
    period: str | None = None,
    principal: AgentRuntimePrincipal = Depends(require_agent_usage_principal),
) -> dict:
    """Per-agent monthly token usage against its budget (Task 8, `agnes
    agent usage` / MCP `agent_usage`), plus a per-caller breakdown for the
    agent's owner or an admin (C2.4, per-caller usage attribution).

    `period` defaults to the current UTC month (`YYYY-MM`); an explicitly
    passed value that doesn't match that shape is `400
    {"code": "invalid_period"}`. Auth is `require_agent_usage_principal`:
    owner-or-runnable-grantee (same chain every other
    `/api/v1/agents/{slug}/...` runtime route uses) PLUS an admin
    inspection fallback that the other routes deliberately do NOT have (see
    that dependency's docstring).

    The usage-shaped fields (`input_tokens`/`output_tokens`/
    `cache_read_tokens`/`cache_creation_tokens`) mirror Anthropic's own
    usage object. `total_tokens` is `input + output + cache_creation`
    (EXCLUDING `cache_read_tokens`, which is informational only) — the
    exact quantity `app.api.broker_agent_policy.check_budget` compares
    against `token_budget_monthly`, so `budget_remaining` (`budget_limit -
    total_tokens`, floored at 0, `None` for an unbounded agent) lines up
    with when a call against this agent would actually start 429ing with
    `budget_exhausted`. These AGGREGATE fields are visible to anyone this
    principal admits (owner, runnable grantee, or admin) — they say nothing
    about who spent the tokens, only how much the AGENT (budget's own unit)
    has spent.

    `by_caller` is the new field: a list of `{caller_user_id, input_tokens,
    output_tokens, cache_read_tokens, cache_creation_tokens, total_tokens}`
    — one entry per distinct caller who ran this agent that month
    (`caller_user_id` is `None` for a row with no recorded caller: pre-C2.4
    rows, or the DuckDB backend, which has no column to distinguish callers
    at all — see `LlmUsageRepository.usage_breakdown_by_caller_for_month`).
    Present ONLY for the agent's owner or an admin — a plain runnable
    grantee (shared the agent, C2.3, but not its owner) gets `by_caller:
    null`: they may see how much the agent as a whole has spent, never a
    breakdown that would reveal OTHER callers' usage.

    Flushes the broker's batched usage ledger first (best-effort — see
    `usage_accumulator_flush`) so a just-finished call's rows aren't
    missing from the sum, same as the `/responses` sync path does before
    building its own `usage` field.
    """
    agent = principal.agent

    year_month = period if period is not None else _current_year_month()
    if not _PERIOD_RE.match(year_month):
        raise HTTPException(status_code=400, detail={"code": "invalid_period", "message": "period must be YYYY-MM"})

    usage_accumulator_flush()
    breakdown = llm_usage_repo().usage_breakdown_for_month(agent["id"], year_month)

    budget_limit = agent.get("token_budget_monthly")
    budget_remaining = max(0, budget_limit - breakdown["total_tokens"]) if budget_limit is not None else None

    is_owner_or_admin = principal.user["id"] == agent.get("owner_user_id") or admin_reach(principal.user["id"])
    by_caller = (
        llm_usage_repo().usage_breakdown_by_caller_for_month(agent["id"], year_month) if is_owner_or_admin else None
    )

    return {
        "period": year_month,
        "agent_slug": slug,
        "input_tokens": breakdown["input_tokens"],
        "output_tokens": breakdown["output_tokens"],
        "cache_read_tokens": breakdown["cache_read_tokens"],
        "cache_creation_tokens": breakdown["cache_creation_tokens"],
        "total_tokens": breakdown["total_tokens"],
        "budget_limit": budget_limit,
        "budget_remaining": budget_remaining,
        "by_caller": by_caller,
    }


@dataclasses.dataclass(frozen=True)
class AgentToolsInspection:
    agent: dict[str, Any]
    person_id: str
    viewer: Literal["owner", "person"]
    authority: Any = None


def require_agent_self_inspection_principal(
    slug: str,
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> AgentToolsInspection:
    from app.api.mcp_policy import caller_authority
    from app.auth.session_principal import AgentPrincipal

    if isinstance(user, AgentPrincipal):
        agent = agents_repo().get_by_id(user.agent_id)
        if agent is None or agent.get("deleted_at") is not None:
            raise HTTPException(status_code=404, detail={"code": "agent_not_found"})
        if slug not in (user.agent_id, agent.get("slug")):
            raise HTTPException(status_code=403, detail={"code": "agent_self_only"})
        person_id = str(user.caller_user_id or user.owner_user_id)
        viewer = "owner" if person_id == str(agent.get("owner_user_id")) else "person"
        return AgentToolsInspection(agent=agent, person_id=person_id, viewer=viewer, authority=caller_authority(user))
    principal = require_agent_runtime_principal(slug, request, user, conn)
    viewer = "owner" if str(user["id"]) == str(principal.agent.get("owner_user_id")) else "person"
    return AgentToolsInspection(agent=principal.agent, person_id=str(user["id"]), viewer=viewer)


@router.get("/agents/{slug}/tools", response_model=ToolsetOut)
def get_agent_tools(
    slug: str,
    surface: Literal["interactive", "api"] = "interactive",
    inspection: AgentToolsInspection = Depends(require_agent_self_inspection_principal),
) -> ToolsetOut:
    """The passthrough tools this agent has for YOU, each with a reason when one is missing.

    Evaluated for the caller's own identity the way a run starts, without
    starting one: no session, token or upstream call is made and no rate-limit
    allowance is used. `check` is `ok`, `failed` (could not be checked; never
    read it as an empty list) or `not_supported` (this instance's engine is not
    checked yet). Reasons are fixed codes with fixed text, never URLs or
    policy details. `surface` decides how an approval-gated tool reads: on
    `api` a tool that needs approval and has none is `limited`.
    """
    return resolve_agent_toolset(
        inspection.agent,
        evaluated_user_id=inspection.person_id,
        surface=surface,
        viewer=inspection.viewer,
        authority=inspection.authority,
    )


# ── agent runs ─────────────────────────────────────────────────────────
#
# Reads over `agent_runs` (wave 1 of the agent-operations-surface design).
# Owner-scoped through the SAME `require_agent_runtime_principal` chain every
# other `/api/v1/agents/{slug}/...` route uses, so a run is visible exactly
# to whoever may run the agent.
#
# NOTE ON THE PATH for the cross-agent attention query: the design note
# proposed `GET /api/v1/agents/attention`, which cannot work — `agents_admin`
# owns the `/api/v1/agents` prefix, declares `GET /{agent_id}`, and is
# registered BEFORE this router in `app/main.py`, so `/agents/attention`
# resolves as `agent_id="attention"` and 404s. It lives at
# `/api/v1/agent-runs/attention` instead, which also reads better: "what
# needs me" spans an owner's agents rather than belonging to any one of them.


async def _conversation_links(user: Any, rows: list[dict[str, Any]]) -> ConversationLinks:
    return await asyncio.to_thread(
        ConversationLinks.resolve, viewer_email(user), [row.get("session_id") for row in rows]
    )


async def _enrich_run_waits(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    waited = [str(row["id"]) for row in rows if yielded_to_wait(row)]
    if not waited:
        return rows
    from src.repositories import agent_tasks_repo

    try:
        waiting = await asyncio.to_thread(agent_tasks_repo().still_waiting_runs, waited)
    except Exception:
        logger.warning("agent runs: could not read which waiting tasks still wait", exc_info=True)
        return rows
    return [{**row, TASK_STILL_WAITING: str(row["id"]) in waiting} if str(row["id"]) in waited else row for row in rows]


RUN_AWAITS = "awaits"
_AWAITS_BY_STATE = {"awaiting_answer": "answer", "awaiting_approval": "approval"}


def _run_awaits(row: dict[str, Any]) -> str | None:
    from app.chat.session_status import read_session_status

    status = read_session_status(str(row["session_id"]))
    if not status:
        return None
    turn = status.get("turn_id")
    if turn and row.get("turn_id") and turn != row["turn_id"]:
        return None
    return _AWAITS_BY_STATE.get(str(status.get("state")))


async def _enrich_run_awaits(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for row in rows:
        if row.get("status") == "running" and row.get("session_id"):
            row = {**row, RUN_AWAITS: await asyncio.to_thread(_run_awaits, row)}
        out.append(row)
    return out


async def _enrich_runs(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return await _enrich_run_awaits(await _enrich_run_waits(await _enrich_run_costs(rows)))


async def _enrich_run_costs(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from src.routed_usage import routed_run_usage

    summaries = await asyncio.to_thread(routed_run_usage, rows)
    result = []
    for row in rows:
        summary = summaries.get(str(row["id"]))
        if summary is None:
            result.append(row)
            continue
        usage = summary["usage"]
        result.append(
            {
                **row,
                "tokens_input": usage["input_tokens"],
                "tokens_output": usage["output_tokens"],
                "tokens_cache_read": usage["cache_read_tokens"],
                "tokens_cache_creation": usage["cache_creation_tokens"],
                "cost_usd": summary["cost_usd"],
                "cost_complete": summary["cost_complete"],
                "cost_accounting": summary["cost_accounting"],
            }
        )
    return result


_WEB_CANCELLABLE_STATUSES = frozenset({"queued", "running"})


@dataclasses.dataclass(frozen=True)
class RunViewer:
    user_id: str
    is_admin: bool
    cancel_enabled: bool
    agent_credential: bool = False
    principals: dict[str, str | None] = dataclasses.field(default_factory=dict)
    existing_copilot_runs: frozenset[str] = frozenset()


def run_viewer(user: dict[str, Any], is_admin: bool, request: Request | None = None) -> RunViewer:
    from app.chat.agent_run_cancel import enabled

    agent_credential = isinstance(user, PRINCIPAL_TYPES) or agent_id_from_request(request) is not None
    config = getattr(request.app.state, "chat_config", None) if request is not None else None
    return RunViewer(
        user_id=user["id"],
        is_admin=is_admin,
        cancel_enabled=enabled(config),
        agent_credential=agent_credential,
    )


def run_cancel_status(row: dict[str, Any]) -> str | None:
    if row.get("cancel_requested_at") is None:
        return None
    return "stopped" if row.get("cancel_confirmed_at") is not None else "requested"


def run_can_cancel(row: dict[str, Any], viewer: RunViewer | None) -> bool:
    if viewer is None or viewer.agent_credential:
        return False
    if not viewer.cancel_enabled and row.get("id") not in viewer.existing_copilot_runs:
        return False
    if row.get("trigger_kind") == "chat" or row.get("cancel_requested_at") is not None:
        return False
    if row.get("status") not in _WEB_CANCELLABLE_STATUSES:
        return False
    if viewer.is_admin:
        return True
    principal_id = None
    if row.get("session_id"):
        principal_id = run_provenance(row, {"owner_user_id": row.get("owner_user_id")}, viewer.principals).principal_id
    return _cancel_basis(row, viewer.user_id, False, principal_id) is not None


def _serialize_run(
    row: dict[str, Any], links: ConversationLinks | None = None, viewer: RunViewer | None = None
) -> dict[str, Any]:
    """Public shape of one run.

    `needs_attention` is computed here rather than stored — see
    `src.agent_runs.needs_attention` for why a boolean column would be a
    second source of truth.
    """
    report_kind, headline = run_report(row)
    return {
        "id": row["id"],
        "agent_id": row["agent_id"],
        "trigger_kind": row["trigger_kind"],
        "trigger_ref": row.get("trigger_ref"),
        "triggered_by_user_id": row.get("triggered_by_user_id"),
        "status": row["status"],
        "needs_attention": needs_attention(row),
        # In the set the owner's badge counts — the mark and the Dismiss key
        # off this, not `needs_attention` (see `src.agent_runs.asks_owner`).
        "asks_owner": asks_owner(row),
        "attention_reason": attention_text(row),
        "denied_tool": denied_tool(row),
        "summary": row.get("summary"),
        "report_kind": report_kind,
        "headline": headline,
        "session_id": row.get("session_id"),
        "url": links.url_for(row.get("session_id")) if links is not None else None,
        "job_id": row.get("job_id"),
        "error_code": row.get("error_code"),
        "error_message": row.get("error_message"),
        "usage": {
            "input": row.get("tokens_input"),
            "output": row.get("tokens_output"),
            "cache_read": row.get("tokens_cache_read"),
            "cache_creation": row.get("tokens_cache_creation"),
        },
        "cost_usd": row.get("cost_usd"),
        "cost_complete": row.get("cost_complete"),
        "cost_accounting": row.get("cost_accounting"),
        "started_at": row["started_at"].isoformat() if row.get("started_at") else None,
        "finished_at": row["finished_at"].isoformat() if row.get("finished_at") else None,
        "duration_ms": row.get("duration_ms"),
        "acknowledged_at": row["acknowledged_at"].isoformat() if row.get("acknowledged_at") else None,
        "stuck_dismissed_at": row["stuck_dismissed_at"].isoformat() if row.get("stuck_dismissed_at") else None,
        # Who stopped it asking — a person, or a later successful run of the
        # same schedule (`src.agent_runs.cleared_by`). Never the raw user id.
        "cleared_by": cleared_by(row),
        # The one next step for a failed or waiting run (`src.agent_runs.fix_for`).
        "fix": run_fix(row),
        "end_reason": end_reason(row),
        "awaits": row.get(RUN_AWAITS),
        "compactions": row.get("compactions"),
        "end_detail": public_end_detail(row.get("end_detail")),
        "review": _shown_review(row),
        "cancel_status": run_cancel_status(row),
        "can_cancel": run_can_cancel(row, viewer),
        "content_withheld": False,
        "started_by": _started_by(row, viewer.user_id) if viewer is not None else None,
    }


_WITHHELD_RUN_FIELDS = (
    "trigger_ref",
    "awaits",
    "triggered_by_user_id",
    "attention_reason",
    "denied_tool",
    "summary",
    "report_kind",
    "headline",
    "session_id",
    "job_id",
    "error_message",
    "cost_usd",
    "cost_complete",
    "cost_accounting",
    "cleared_by",
    "fix",
    "url",
    "end_reason",
    "compactions",
    "end_detail",
    "review",
)


def _shown_review(row: dict[str, Any]) -> dict[str, Any] | None:
    from connectors.llm.routing import routing_enabled

    review = public_review(row)
    return review if review is not None and routing_enabled() else None


def _withhold_content(serialized: dict[str, Any]) -> dict[str, Any]:
    return {
        **serialized,
        **dict.fromkeys(_WITHHELD_RUN_FIELDS),
        "usage": dict.fromkeys(("input", "output", "cache_read", "cache_creation")),
        "content_withheld": True,
    }


_CHAT_TEXT_RUN_FIELDS = ("attention_reason", "summary", "headline", "error_message", "end_detail")


def _withhold_chat_text(serialized: dict[str, Any]) -> dict[str, Any]:
    return {**serialized, **dict.fromkeys(_CHAT_TEXT_RUN_FIELDS), "content_withheld": True}


async def _chats_shown(user: dict[str, Any], rows: list[dict[str, Any]]) -> set[str]:
    from app.auth.session_sensitivity import chats_shown_in_full

    return await asyncio.to_thread(
        functools.partial(chats_shown_in_full, via="agent_runs"),
        user,
        [str(r["session_id"]) for r in rows if r.get("session_id")],
    )


def _chat_text_shown(run: dict[str, Any], shown: set[str]) -> bool:
    return not run.get("session_id") or str(run["session_id"]) in shown


def _started_by(run: dict[str, Any], caller_id: str) -> str:
    by = run.get("triggered_by_user_id")
    if by and by == caller_id:
        return "you"
    if run.get("trigger_kind") == "schedule" and (not by or by == run.get("owner_user_id")):
        return "owner"
    return "someone"


def _owner_name(owner_id: str) -> str | None:
    info = users_repo().get_info_by_ids([owner_id]).get(owner_id) or {}
    return info.get("name") or info.get("email")


def _run_content_readable(
    run: dict[str, Any],
    principal: AgentRuntimePrincipal,
    cache: dict[str, str | None],
    *,
    sees_all: bool,
    touched: bool,
    by_agent_pat: bool,
) -> bool:
    if principal.via_agent_chat:
        return not touched and ran_as_owner(run, principal.agent, cache)
    if touched:
        return not by_agent_pat and started_and_ran_as(run, principal.agent, principal.user["id"], cache)
    return sees_all or started_and_ran_as(run, principal.agent, principal.user["id"], cache)


def _caller_sees_all_runs(principal: AgentRuntimePrincipal, conn: duckdb.DuckDBPyConnection) -> bool:
    return principal.agent["owner_user_id"] == principal.user["id"] or is_super_admin(principal.user["id"], conn)


def _encode_cursor(row: dict[str, Any]) -> str:
    """Opaque keyset cursor. The endpoint owns the encoding so the repo's
    pagination stays explicit `(before_started_at, before_id)` params."""
    raw = f"{row['started_at'].isoformat()}|{row['id']}"
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")


def _decode_cursor(cursor: str) -> tuple[datetime, str]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8")
        stamp, _, run_id = raw.partition("|")
        if not run_id:
            raise ValueError("missing run id")
        return datetime.fromisoformat(stamp), run_id
    except Exception as exc:
        raise HTTPException(status_code=400, detail={"code": "invalid_cursor"}) from exc


def _load_own_run(agent: dict[str, Any], run_id: str) -> dict[str, Any]:
    """Fetch a run, 404ing when it belongs to a different agent.

    404 rather than 403 for a run that exists under someone else's agent —
    the same not-leaking-existence posture `GET /api/v1/jobs/{job_id}`
    documents, and the reason the agent check is not left to the caller.
    """
    row = agent_runs_repo().get(run_id)
    if row is None or row["agent_id"] != agent["id"]:
        raise HTTPException(status_code=404, detail={"code": "run_not_found"})
    return row


class RunFixOut(BaseModel):
    """The next step for a failed or waiting run — see `src.agent_runs.fix_for`."""

    kind: Literal["section", "retry", "admin", "conversation", "agent"]
    label: str
    href: str | None = None
    reason: str | None = None


class RunUsageOut(BaseModel):
    input: int | None = None
    output: int | None = None
    cache_read: int | None = None
    cache_creation: int | None = None


EndReasonName = Literal[
    "not_started",
    "waiting_for_input",
    "cancelled",
    "timed_out",
    "budget_exhausted",
    "max_turns",
    "context_exhausted",
    "error",
    "output_truncated",
    "refused",
    "interrupted",
    "background_wait",
    "task_waiting",
    "task_waited",
    "completed",
    "unknown",
]


class AgentRunEndDetailOut(BaseModel):
    """What the engine reported when the turn ended. Only closed vocabularies and
    counts; never message text, tool names or error strings."""

    engine: Literal["claude-code", "copilot", "kai-agent", "agnes-tools"] | None = None
    local_cause: str | None = None
    result_subtype: str | None = None
    stop_reason: str | None = None
    terminal_reason: str | None = None
    num_turns: int | None = None
    is_error: bool | None = None
    api_error_status: int | None = None
    context_exhausted: bool = False
    background_tasks_pending: int | None = None
    compactions_complete: bool = False
    sandbox_restarts: int | None = None


class AgentRunReviewOut(BaseModel):
    """The run review of the run's answer (`agents.run_review`), shown while the
    `llm_model_routing` switch is on. Never the reviewer's reasons."""

    status: Literal["reviewed", "failed", "skipped"] = Field(
        description="`reviewed` when the delivered answer got a verdict; `failed` or `skipped` when its review did not run and it was delivered unreviewed."
    )
    verdicts: list[Literal["approve", "revise"]] = Field(
        description="Each review's verdict in order: the first on the proposed answer, a second on the revised one."
    )
    revised: bool = Field(description="The delivered answer is the revision the first review asked for.")
    reviewer: str | None = Field(default=None, description="The model that reviewed the answer.")
    cost_usd: float = Field(description="What the reviewer's calls cost; part of the run's `cost_usd`.")
    duration_ms: int


class AgentRunOut(BaseModel):
    """Public shape of one run — mirrors :func:`_serialize_run`."""

    id: str
    agent_id: str
    trigger_kind: str
    trigger_ref: str | None = None
    triggered_by_user_id: str | None = None
    status: str
    needs_attention: bool
    asks_owner: bool = False
    attention_reason: str | None = None
    denied_tool: str | None = None
    summary: str | None = None
    report_kind: Literal["none", "findings", "question", "problem"] | None = None
    headline: str | None = Field(default=None, max_length=140)
    session_id: str | None = None
    url: str | None = None
    job_id: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    usage: RunUsageOut
    cost_usd: float | None = None
    cost_complete: bool | None = Field(
        default=None,
        description="Whether every selected model call has complete priced usage. Null for legacy accounting; a stopped run can still have incomplete cost.",
    )
    cost_accounting: Literal["recorded", "partial", "unavailable"] | None = Field(
        default=None,
        description="Recorded sums committed call prices; partial is only the measured portion; unavailable has no measured cost and cost_usd is null. Null preserves legacy accounting. These are estimates, not invoices.",
    )
    started_at: str | None = None
    finished_at: str | None = None
    duration_ms: int | None = None
    acknowledged_at: str | None = None
    stuck_dismissed_at: str | None = None
    cleared_by: Literal["person", "later_success"] | None = None
    fix: RunFixOut | None = None
    end_reason: EndReasonName | None = None
    awaits: Literal["answer", "approval"] | None = Field(
        default=None,
        description="What a running run waits for from the person in its conversation: an answer to its question or an OK for a tool. Null otherwise.",
    )
    compactions: int | None = None
    end_detail: AgentRunEndDetailOut | None = None
    review: AgentRunReviewOut | None = None
    cancel_status: Literal["requested", "stopped"] | None = None
    can_cancel: bool = False
    content_withheld: bool = False
    started_by: Literal["you", "owner", "someone"] | None = Field(
        default=None,
        description="Who started the run, from the caller's side: the caller, the agent's owner (scheduled runs), or anyone else.",
    )


class AgentRunListOut(BaseModel):
    """Body of `GET /api/v1/agents/{slug}/runs` — one page of this agent's runs."""

    data: list[AgentRunOut]
    has_more: bool
    next_cursor: str | None = None
    owner_name: str | None = Field(
        default=None, description="The agent owner's display name, for callers the agent is shared with."
    )


class AgentRunDetailOut(AgentRunOut):
    """Body of `GET /api/v1/agents/{slug}/runs/{run_id}` — adds the prompt the
    run was given and its recorded external outcome, neither shown on the list."""

    prompt: str | None = None
    outcome: Any = None


@router.get("/agents/{slug}/runs", response_model=AgentRunListOut)
async def list_agent_runs(
    slug: str,
    status: str | None = None,
    trigger_kind: str | None = None,
    trigger_ref: str | None = None,
    limit: int = 50,
    cursor: str | None = None,
    mine: bool = False,
    *,
    request: Request,
    principal: AgentRuntimePrincipal = Depends(require_agent_run_read_principal),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    """This agent's runs, newest first — every trigger in one list.

    A person the agent is shared with sees what a run said (its prompt,
    summary, errors and usage) only for runs they started themselves; for
    everyone else's runs the row says only that the run happened, its status
    and its timestamps (`content_withheld: true`). The agent's owner and an
    Admin see every run in full.

    One list rather than a page per trigger kind, because "how did it go" is
    the same question whatever started the run; `trigger_kind` is a filter,
    not a separate surface. `trigger_ref` narrows further to ONE cause — the
    runs a single schedule produced, which is what the activity view asks for
    when a row is opened. Deliberately unvalidated: it is a foreign id, so an
    unknown one is an empty page rather than a 400, the same way an unknown
    agent id would be. `mine=true` keeps only the runs the caller started.

    Keyset-paginated (`cursor` from `next_cursor`) rather than OFFSET, so a
    run opened mid-scroll cannot shift the page boundary and hide a row.
    An unknown `status`/`trigger_kind` is a `400` rather than a silently
    empty page — a typo that returns "no runs" reads as "nothing happened".
    """
    if status is not None and status not in RUN_STATUSES:
        raise HTTPException(
            status_code=400,
            detail={"code": "invalid_status", "hint": f"one of: {', '.join(sorted(RUN_STATUSES))}"},
        )
    if trigger_kind is not None and trigger_kind not in TRIGGER_KINDS:
        raise HTTPException(
            status_code=400,
            detail={"code": "invalid_trigger_kind", "hint": f"one of: {', '.join(sorted(TRIGGER_KINDS))}"},
        )
    before_started_at, before_id = _decode_cursor(cursor) if cursor else (None, None)
    page_size = max(1, min(int(limit), MAX_RUN_LIMIT))
    # Ask for ONE more than we will return, so `has_more` is a fact rather
    # than an inference from a full page. Inferring it means the last page
    # always claims there is another one, and the caller (the CLI prints
    # "more — raise --limit") passes that lie straight to a person.
    rows = agent_runs_repo().list_for_agent(
        principal.agent["id"],
        status=status,
        trigger_kind=trigger_kind,
        trigger_ref=trigger_ref,
        triggered_by_user_id=principal.user["id"] if mine else None,
        limit=page_size + 1,
        before_started_at=before_started_at,
        before_id=before_id,
    )
    has_more = len(rows) > page_size
    rows = await _enrich_runs(rows[:page_size])
    links = await _conversation_links(principal.user, rows)
    sees_all = _caller_sees_all_runs(principal, conn)
    touched = await asyncio.to_thread(
        session_audience.withheld_from_admins_ids, [str(r["session_id"]) for r in rows if r.get("session_id")]
    )
    by_agent_pat = agent_id_from_request(request) is not None
    cache: dict[str, str | None] = {}
    viewer = run_viewer(principal.user, admin_reach(principal.user["id"], conn), request)
    if principal.via_agent_chat:
        viewer = dataclasses.replace(viewer, agent_credential=True)
    if not viewer.cancel_enabled:
        from app.chat.agent_run_cancel import existing_copilot_runs

        viewer = dataclasses.replace(viewer, existing_copilot_runs=await asyncio.to_thread(existing_copilot_runs, rows))
    owner_id = principal.agent.get("owner_user_id")
    shown = await _chats_shown(principal.user, rows)
    readable = await asyncio.to_thread(
        lambda: [
            _run_content_readable(
                r,
                principal,
                cache,
                sees_all=sees_all,
                touched=r.get("session_id") in touched,
                by_agent_pat=by_agent_pat,
            )
            for r in rows
        ]
    )
    return {
        "data": [
            (
                _serialize_run(r, links, viewer)
                if _chat_text_shown(r, shown)
                else _withhold_chat_text(_serialize_run(r, links, viewer))
            )
            if readable[index]
            else _withhold_content(_serialize_run(r, links, viewer))
            for index, r in enumerate(rows)
        ],
        "owner_name": _owner_name(owner_id) if owner_id and owner_id != principal.user["id"] else None,
        "has_more": has_more,
        # Only meaningful when `has_more`; None once the list is exhausted so
        # a caller paging on a non-null cursor terminates.
        "next_cursor": _encode_cursor(rows[-1]) if (rows and has_more) else None,
    }


@router.get("/agents/{slug}/runs/{run_id}", response_model=AgentRunDetailOut)
async def get_agent_run(
    slug: str,
    run_id: str,
    request: Request,
    principal: AgentRuntimePrincipal = Depends(require_agent_run_read_principal),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    """One run, including the prompt it was given.

    The prompt is on the detail read only, never in the list: a runs table
    shows what happened, and repeating every prompt inline would make the
    list both wide and expensive. A person the agent is shared with gets the
    prompt, summary and outcome only for a run they started themselves; for
    anyone else's run they are `null` and `content_withheld` is true.
    """
    row = _load_own_run(principal.agent, run_id)
    row = (await _enrich_runs([row]))[0]
    links = await _conversation_links(principal.user, [row])
    viewer = run_viewer(principal.user, admin_reach(principal.user["id"], conn), request)
    if principal.via_agent_chat:
        viewer = dataclasses.replace(viewer, agent_credential=True)
    if not viewer.cancel_enabled:
        from app.chat.agent_run_cancel import existing_copilot_runs

        viewer = dataclasses.replace(
            viewer, existing_copilot_runs=await asyncio.to_thread(existing_copilot_runs, [row])
        )
    readable = await asyncio.to_thread(
        _run_content_readable,
        row,
        principal,
        {},
        sees_all=_caller_sees_all_runs(principal, conn),
        touched=await asyncio.to_thread(session_audience.withheld_from_admins, row.get("session_id")),
        by_agent_pat=agent_id_from_request(request) is not None,
    )
    if not readable:
        return {**_withhold_content(_serialize_run(row, links, viewer)), "prompt": None, "outcome": None}
    if not _chat_text_shown(row, await _chats_shown(principal.user, [row])):
        return {**_withhold_chat_text(_serialize_run(row, links, viewer)), "prompt": None, "outcome": None}
    return {**_serialize_run(row, links, viewer), "prompt": row.get("prompt"), "outcome": row.get("outcome_json")}


TRANSCRIPT_DEFAULT_PAGE_SIZE = 50
TRANSCRIPT_MAX_PAGE_SIZE = 200
RUN_TRANSCRIPT_FORBIDDEN = "run_transcript_forbidden"
_RUN_TRANSCRIPT_FORBIDDEN_MESSAGE = (
    "Only the agent owner (for runs under the owner's own permissions), the person who started the run, "
    "or an Admin can read its transcript."
)


class RunTranscriptMessageOut(BaseModel):
    id: str
    role: str
    created_at: str | None = None
    parts: list[dict[str, Any]]
    parts_omitted: int = 0


class RunTranscriptPurchaseOut(BaseModel):
    id: str
    state: str
    amount_atomic: int
    amount_usd: str
    network: str | None = None
    merchant_origin: str | None = None
    reserved_at: str | None = None
    resolved_at: str | None = None
    refusal: str | None = None


class AgentRunTranscriptOut(BaseModel):
    """Body of `GET /api/v1/agents/{slug}/runs/{run_id}/transcript`."""

    run_id: str
    status: str
    session_id: str | None = None
    turn_id: str | None = None
    complete: bool
    scope: Literal["turn", "unavailable"]
    history: Literal["exact", "ambiguous", "missing"]
    messages: list[RunTranscriptMessageOut]
    messages_truncated: bool = False
    next_cursor: str | None = None
    purchases: list[RunTranscriptPurchaseOut]
    purchases_truncated: bool = False
    unattributed_purchases: int = 0
    content_hidden_after: str | None = None


def _iso(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else (str(value) if value is not None else None)


def _transcript_messages(
    run: dict[str, Any], scope: str, after_id: str | None, page_size: int, vis: Any = None
) -> tuple[list[dict[str, Any]], bool, str | None, bool]:
    session_id = run.get("session_id")
    if scope == "unavailable" or not session_id:
        return [], False, None, False
    repo = chat_message_repo()
    if after_id is not None and not repo.turn_has_message(session_id, run["turn_id"], after_id):
        raise_invalid_cursor()
    rows = repo.list_messages_for_turn(session_id, run["turn_id"], after_id=after_id, limit=page_size + 1)
    more = len(rows) > page_size
    hidden = False
    if vis is not None:
        from src.session_sensitivity.projection import project_chat_messages

        shown, _, hidden = project_chat_messages(rows[:page_size], vis.checked)
        rows, more = (shown, False) if hidden else (shown + rows[page_size:], more)
    budget = transcript_parts.PAGE_CHAR_BUDGET
    out: list[dict[str, Any]] = []
    used = 0
    cut = False
    for row in rows[:page_size]:
        message = transcript_parts.transcript_message(
            {
                "id": row.id,
                "role": row.role,
                "created_at": _iso(row.created_at),
                "content": row.content,
                "parts": row.parts,
                "tool_calls": row.tool_calls,
            }
        )
        size = transcript_parts.serialized_size(message)
        if out and used + size > budget:
            cut = True
            break
        if not out and size > budget:
            message = transcript_parts.fit_message(message, budget)
            size = transcript_parts.serialized_size(message)
        out.append(message)
        used += size
    next_cursor = encode_id_cursor(out[-1]["id"], scope=run["id"]) if out and (cut or more) else None
    return out, cut, next_cursor, hidden


def _transcript_purchases(run: dict[str, Any], scope: str) -> tuple[list[dict[str, Any]], bool, int]:
    session_id = run.get("session_id")
    if scope == "unavailable" or not session_id:
        return [], False, 0
    cap = transcript_parts.MAX_PURCHASES
    repo = wallet_repo()
    rows = repo.purchases_for_turn(session_id, run["turn_id"], limit=cap + 1)
    unattributed = repo.count_unattributed_purchases(session_id)
    purchases = [
        {
            "id": r["id"],
            "state": r["state"],
            "amount_atomic": int(r["amount_atomic"]),
            "amount_usd": atomic_to_usd(int(r["amount_atomic"])),
            "network": r.get("network"),
            "merchant_origin": r.get("merchant_origin"),
            "reserved_at": _iso(r.get("reserved_at")),
            "resolved_at": _iso(r.get("resolved_at")),
            "refusal": r.get("refusal"),
        }
        for r in rows[:cap]
    ]
    return purchases, len(rows) > cap, unattributed


@router.get("/agents/{slug}/runs/{run_id}/transcript", response_model=AgentRunTranscriptOut)
async def get_agent_run_transcript(
    slug: str,
    run_id: str,
    request: Request,
    cursor: str | None = None,
    limit: int | None = None,
    principal: AgentRuntimePrincipal = Depends(require_agent_run_transcript_principal),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    """What one run said and did: its messages, the tool calls with their
    results, and the purchases it made.

    Readable by the person who started the run (when the run ran as them),
    by the agent's owner for runs that ran under the owner's own permissions,
    and by an Admin; anyone else who may run the agent gets
    `403 run_transcript_forbidden`. Still requires the right to run the agent
    (or Admin) and chat access. Header values that look like credentials are
    masked; nothing else in arguments or results is. Paged by `cursor`;
    purchases come on the first page only.
    """
    check_limit(limit, TRANSCRIPT_MAX_PAGE_SIZE)
    if limit is not None and limit < 1:
        raise HTTPException(
            status_code=400,
            detail={"error": "invalid_query", "message": f"limit must be between 1 and {TRANSCRIPT_MAX_PAGE_SIZE}"},
        )
    run = _load_own_run(principal.agent, run_id)
    user = principal.user
    provenance = await asyncio.to_thread(run_provenance, run, principal.agent)
    basis = transcript_basis(provenance, user["id"], conn)
    if principal.via_agent_chat and basis == BASIS_ADMIN:
        basis = None
    audit_params = {"agent_id": principal.agent["id"], "run_id": run_id, "session_id": run.get("session_id")}
    touched_by_pat = (agent_id_from_request(request) is not None or principal.via_agent_chat) and (
        getattr(provenance.session, "knowledge_repository_touched_at", None) is not None
        or getattr(provenance.session, "private_since", None) is not None
    )
    if basis is None or touched_by_pat or session_audience.hidden_under_view_as(provenance.session, user):
        log_safe(
            user_id=user["id"],
            action="agent_run.transcript_denied",
            resource=f"agent_run:{run_id}",
            params=audit_params,
            result="denied",
        )
        raise HTTPException(
            status_code=403, detail={"code": RUN_TRANSCRIPT_FORBIDDEN, "message": _RUN_TRANSCRIPT_FORBIDDEN_MESSAGE}
        )
    vis = transcript_visibility(run, user, basis)
    if vis is not None and vis.kind == "none":
        log_safe(
            user_id=user["id"],
            action="agent_run.transcript_denied",
            resource=f"agent_run:{run_id}",
            params={**audit_params, "reason": vis.reason},
            result="denied",
        )
        pending = vis.reason in ("pending", "unchecked_tail")
        raise HTTPException(
            status_code=403,
            detail={
                "code": "transcript_pending" if pending else "transcript_restricted",
                "message": _RUN_TRANSCRIPT_PENDING if pending else _RUN_TRANSCRIPT_RESTRICTED,
            },
        )
    try:
        after_id = decode_id_cursor(cursor, scope=run_id)
    except ValueError:
        raise_invalid_cursor()
    scope = transcript_scope(run)
    messages, messages_truncated, next_cursor, hidden = _transcript_messages(
        run, scope, after_id, limit or TRANSCRIPT_DEFAULT_PAGE_SIZE, vis
    )
    purchases, purchases_truncated, unattributed = (
        _transcript_purchases(run, scope) if after_id is None else ([], False, 0)
    )
    log_safe(
        user_id=user["id"],
        action="agent_run.transcript_view",
        resource=f"agent_run:{run_id}",
        params={**audit_params, "basis": basis, "scope": scope},
        result="success",
    )
    return {
        "run_id": run_id,
        "status": run["status"],
        "session_id": run.get("session_id"),
        "turn_id": run.get("turn_id"),
        "complete": run["status"] in TERMINAL_STATUSES,
        "scope": scope,
        "history": transcript_history(provenance, scope),
        "messages": messages,
        "messages_truncated": messages_truncated,
        "next_cursor": next_cursor,
        "purchases": purchases,
        "purchases_truncated": purchases_truncated,
        "unattributed_purchases": unattributed,
        **({"content_hidden_after": vis.through_key or ""} if hidden else {}),
    }


_RUN_TRANSCRIPT_PENDING = (
    "Session analysis has not checked this conversation for sensitive content yet, so its messages are not shown."
)
_RUN_TRANSCRIPT_RESTRICTED = (
    "Session analysis marked this conversation as sensitive, so only a super admin can read its messages."
)


def _owned_run_for_acknowledgement(principal: AgentRuntimePrincipal, run_id: str) -> dict:
    row = _load_own_run(principal.agent, run_id)
    if principal.agent.get("owner_user_id") != principal.user["id"]:
        if row.get("triggered_by_user_id") != principal.user["id"]:
            raise HTTPException(status_code=404, detail={"code": "run_not_found"})
        raise HTTPException(status_code=403, detail={"code": "agent_run_acknowledge_owner_only"})
    return row


@router.post("/agents/{slug}/runs/{run_id}/acknowledge", response_model=AgentRunOut)
async def acknowledge_agent_run(
    slug: str,
    run_id: str,
    principal: AgentRuntimePrincipal = Depends(require_agent_runtime_principal),
) -> dict:
    """Mark that a human has seen this run's question or failure.

    Does NOT change `status`: acknowledging is about the reader, not about
    rewriting what the run did, so a failed run stays failed and simply
    stops asking. Idempotent — a second call is not a second event.

    A run still queued or running past the stuck threshold is dismissed as
    stuck instead: it stops counting as needing you, and how it ends still
    reaches you.

    Owner only: the owner's session or PAT, or this agent's own agent PAT. A
    run asks its owner, so only its owner may say it has been seen; a grantee
    who may RUN a shared agent, admin included, may not silence the owner's
    notice. One they started themselves is `403 agent_run_acknowledge_owner_only`;
    anyone else's run is a `404 run_not_found`.
    """

    def dismiss() -> dict:
        row = _owned_run_for_acknowledgement(principal, run_id)
        repo = agent_runs_repo()
        if row.get("status") in ACTIVE_STATUSES:
            repo.dismiss_stuck(row["id"], principal.user["id"], principal.user["id"])
        else:
            repo.acknowledge(row["id"], principal.user["id"])
        if row.get("trigger_kind") == "schedule" and row.get("status") not in ACTIVE_STATUSES:
            resolve_if_settled(
                row.get("trigger_ref"),
                principal.user["id"],
                f"Dismissed by {person_name(principal.user)}",
                by_user_id=str(principal.user["id"]),
            )
        return _load_own_run(principal.agent, run_id)

    acknowledged = await asyncio.to_thread(dismiss)
    acknowledged = (await _enrich_runs([acknowledged]))[0]
    return _serialize_run(acknowledged, await _conversation_links(principal.user, [acknowledged]))


@router.delete("/agents/{slug}/runs/{run_id}/acknowledge", status_code=204)
async def unacknowledge_agent_run(
    slug: str,
    run_id: str,
    principal: AgentRuntimePrincipal = Depends(require_agent_runtime_principal),
) -> Response:
    """Take back a Dismiss: the run asks its owner again.

    Undoes only what `POST .../acknowledge` did: a finished schedule run the
    caller themselves dismissed. Anything else (a run nobody dismissed, one
    dismissed by someone else, a chat turn) is left as it is, so the call is
    idempotent and can never reopen a notice the owner did not close. The
    run's `status` is untouched.

    Owner only, with the same rules as the acknowledge it undoes.
    """

    def reopen() -> None:
        row = _owned_run_for_acknowledgement(principal, run_id)
        agent_runs_repo().unacknowledge(row["id"], principal.user["id"])

    await asyncio.to_thread(reopen)
    return Response(status_code=204)


class ScheduleRunOut(BaseModel):
    """A schedule's newest run, narrowed to what a listing shows — the same
    whitelist `app.services.agent_activity._RUN_FIELDS` applies."""

    id: str
    status: str
    summary: str | None = None
    session_id: str | None = None
    job_id: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    attention_reason: str | None = None
    cost_usd: float | None = None
    duration_ms: int | None = None
    started_at: str | None = None
    finished_at: str | None = None
    acknowledged_at: str | None = None
    stuck_dismissed_at: str | None = None
    needs_attention: bool
    asks_owner: bool = False
    fix: RunFixOut | None = None
    end_reason: EndReasonName | None = None


class ConnectionIssueOut(BaseModel):
    """A per-user connection a schedule's agent reaches that would not pass
    `enforce_per_user_credential` right now, and the card that fixes it."""

    id: str
    name: str
    auth_kind: str | None = None
    kind: str  # expired | not_connected
    href: str


class AttentionSummaryOut(BaseModel):
    """One schedule's line in the Needs-you panel — see
    `app.services.agent_activity._attention_summary`."""

    count: int
    first_at: str | None = None
    last_at: str | None = None
    last_status: str | None = None
    all_failed: bool = False
    last_error_code: str | None = None
    last_message: str | None = None
    denied_tool: str | None = None
    fix: RunFixOut | None = None


class ScheduleRowOut(BaseModel):
    """One row of the owner-wide schedule listing — the assembly
    `app.services.agent_activity.owner_schedules` produces, typed for clients."""

    id: str
    name: str
    schedule: str
    schedule_label: str | None = None
    timezone: str | None = None
    prompt: str | None = None
    enabled: bool
    agent_id: str
    agent_name: str | None = None
    agent_slug: str | None = None
    agent_kind: str
    agent_initials: str
    agent_is_draft: bool
    next_run_at: str | None = None
    last_dispatch_status: str | None = None
    last_run_at: str | None = None
    last_job_id: str | None = None
    last_run: ScheduleRunOut | None = None
    last_success: ScheduleRunOut | None = Field(
        default=None,
        description="The schedule's newest succeeded run, only when `include_last_success` is set.",
    )
    previous_success: ScheduleRunOut | None = Field(
        default=None,
        description="The succeeded run before `last_success`, only when `include_last_success` is set.",
    )
    attention_count: int
    attention_run_ids: list[str]
    attention_summary: AttentionSummaryOut | None = None
    run_count: int = 0
    connection_issues: list[ConnectionIssueOut]


class OwnerSchedulesOut(BaseModel):
    data: list[ScheduleRowOut]
    runs_available: bool
    attention_total: int
    lapsed_connections: list[ConnectionIssueOut]


@router.get("/agent-schedules", response_model=OwnerSchedulesOut)
async def list_owner_schedules(
    user: dict = Depends(get_current_user),
    include_last_success: bool = Query(
        False,
        description="Also return each schedule's newest succeeded run as `last_success` and the one before it as `previous_success`.",
    ),
) -> dict:
    """Every schedule you own, across every agent — the activity view's read.

    Not `/api/v1/agents/schedules`, for the reason the module note above gives
    about `/agents/attention`: `agents_admin` owns that prefix and declares
    `GET /{agent_id}`, so the path would resolve as `agent_id="schedules"` and
    404. This sits beside `/agent-runs/attention`, which spans an owner's
    agents the same way.

    The row shape, and why `last_dispatch_status` and `last_run` are two
    separate fields rather than one, live in `app.services.agent_activity` —
    the `/agents/schedules` page server-renders from the same assembly, and the
    two must not be able to drift.
    """
    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(status_code=403, detail={"code": "session_required"})
    from app.services.per_user_connections import connection_statuses

    # Same posture as the page (`_connection_statuses_or_none`): a broken
    # connections read costs the warning, never the list.
    try:
        connections: list[dict] | None = await asyncio.to_thread(connection_statuses, user)
    except Exception:
        logger.exception("agent-schedules: reading per-user connections failed")
        connections = None
    result = await asyncio.to_thread(
        owner_schedules, user["id"], connections=connections, with_last_success=include_last_success
    )
    # No re-serialisation: `owner_schedules` already hands back wire-ready rows
    # (timestamps as strings, the run narrowed to what a listing shows). It did
    # not always, and the page — which consumes the same rows and does NOT run
    # them through a serializer — raised a 500 the moment a schedule had a
    # recorded run. One shape, produced once.
    return {
        "data": result.rows,
        "runs_available": result.runs_available,
        # The badge's number: how many schedules here have a run still asking
        # (distinct causes, not runs), and the owner's lapsed connections the
        # rows' `connection_issues` are drawn from.
        "attention_total": result.attention_total,
        "lapsed_connections": result.lapsed_connections,
    }


#: What an external outcome can say happened to a run's work. Closed on
#: purpose: the reconcile ladder reads only `result`, but `kind` is part of the
#: feedback row's identity (`user_id="external:<run_id>:<kind>"`), so an open string
#: would let one outcome be filed under unboundedly many keys.
RUN_OUTCOME_KINDS = ("pr_merged", "pr_closed", "reverted", "reopened", "custom")

#: Bound on the free-text note (and the reference URL). A note lands in
#: `chat_message_feedback.comment`, which the admin queue and the conversation
#: export both carry.
_RUN_OUTCOME_TEXT_MAX = 2000


class RunOutcomeRequest(BaseModel):
    """Body of `POST /api/v1/agents/{slug}/runs/{run_id}/outcome`."""

    result: Literal["success", "failure"]
    kind: Literal["pr_merged", "pr_closed", "reverted", "reopened", "custom"]
    url: str | None = Field(default=None, max_length=_RUN_OUTCOME_TEXT_MAX)
    note: str | None = Field(default=None, max_length=_RUN_OUTCOME_TEXT_MAX)

    @field_validator("url")
    @classmethod
    def _http_url_only(cls, value: str | None) -> str | None:
        # The reference is rendered as a link wherever runs are shown; only an
        # http(s) URL may become one (no `javascript:` / `data:` scheme).
        if value is None or value == "":
            return None
        lowered = value.strip().lower()
        if not lowered.startswith(("https://", "http://")):
            raise ValueError("url must be an http(s) URL")
        return value.strip()


class RunOutcomeResponse(AgentRunOut):
    """Body of `POST /api/v1/agents/{slug}/runs/{run_id}/outcome`."""

    outcome: dict[str, Any] | None = None
    feedback_id: str
    turn_id: str


def _outcome_turn_id(run: dict[str, Any], feedback_user_id: str) -> str | None:
    """The turn an external outcome is filed against: the run's LAST turn.

    "The run's", not "the session's": a chat-triggered run is one TURN of a
    long-lived session (`app/chat/agent_run_chat.py`), so several runs share
    a session and its newest turn may belong to a later run. The run's turns
    are the ones written inside its own window, `[started_at, finished_at]`
    (open-ended while it is still running).

    If this outcome kind was already reported on one of those turns, that
    turn is reused: idempotency is per `(run, kind)`, and a still-running run
    that grew a turn since the first report would otherwise split one outcome
    across two rows.
    """
    session_id = run.get("session_id")
    if not session_id:
        return None
    window = {"since": _aware(run.get("started_at")), "until": _aware(run.get("finished_at"))}
    messages = chat_message_repo()
    # Each lookup is one indexed query for the newest matching turn — never a
    # page of the session's tail, which a long-lived session outgrows.
    existing = chat_message_feedback_repo().list_for_sessions([session_id]).get(session_id) or []
    reported = [str(r["turn_id"]) for r in existing if r.get("user_id") == feedback_user_id and r.get("turn_id")]
    if reported:
        reused = messages.latest_turn_id(session_id, among=reported, **window)
        if reused:
            return reused
    return messages.latest_turn_id(session_id, **window)


def _aware(value: Any) -> datetime | None:
    if isinstance(value, datetime) and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value if isinstance(value, datetime) else None


@router.post("/agents/{slug}/runs/{run_id}/outcome", response_model=RunOutcomeResponse)
async def record_agent_run_outcome(
    slug: str,
    run_id: str,
    body: RunOutcomeRequest,
    request: Request,
    principal: AgentRuntimePrincipal = Depends(require_agent_runtime_principal),
) -> dict:
    """Record what became of a run's work — its PR merged, closed, reverted.

    The retrospective half of an autonomous agent (autonomous-coding-agents
    design §G): the signal lands days after the run, from whoever watches the
    outcome (a retrospective schedule, CI, a person). It is written twice, on
    purpose:

    - as a `chat_message_feedback` row on the run's own last turn,
      `user_id="external:<run_id>:<kind>"`, `source="external_outcome"` — so session
      analysis reconciles it on its own rung (after a human thumb, before
      everything inferred) through the existing late-feedback sweep, with no
      new LLM call;
    - merged into `agent_runs.outcome_json` as `{"external_outcome": {kind,
      result, url, recorded_at}}` — so the run itself says how it went.

    Owner only: the owner's session or PAT, or this agent's own agent PAT
    (the principal already refuses another agent's PAT). A grantee who may
    RUN a shared agent may not rescore it. Idempotent per `(run, kind)`: a
    re-report updates the same feedback row.

    `409 run_has_no_session` when the run never reached a conversation turn
    (queued, dispatch failed) — there is nothing for session analysis to
    attach the outcome to.
    """
    agent = principal.agent
    if agent.get("owner_user_id") != principal.user["id"]:
        raise HTTPException(status_code=403, detail={"code": "agent_outcome_owner_only"})
    run = _load_own_run(agent, run_id)

    # The run is part of the identity: two runs of one session can share a
    # turn, and one run's `pr_closed` must never overwrite another's.
    # Session analysis recognises these rows by `source`, not by this id.
    feedback_user_id = f"external:{run['id']}:{body.kind}"
    session_id = run.get("session_id")
    turn_id = _outcome_turn_id(run, feedback_user_id)
    if not session_id or not turn_id:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "run_has_no_session",
                "hint": "this run never reached a conversation turn, so there is nothing to attach an outcome to",
            },
        )

    feedback = chat_message_feedback_repo().upsert(
        session_id=session_id,
        turn_id=turn_id,
        user_id=feedback_user_id,
        verdict="up" if body.result == "success" else "down",
        comment=body.note or body.url,
        source="external_outcome",
        external_ref=body.url,
    )
    outcome = {
        "kind": body.kind,
        "result": body.result,
        "url": body.url,
        "recorded_at": datetime.now(UTC).isoformat(),
    }
    agent_runs_repo().merge_outcome(run["id"], {"external_outcome": outcome})

    # Written here rather than left to the fallback middleware because the
    # handler can say more — which outcome, on which session — and never the
    # note or the URL (free text / a reference into someone's repository).
    log_safe(
        user_id=principal.user["id"],
        action="agent.run_outcome.record",
        resource=f"agent_run:{run['id']}",
        params={
            "agent_id": agent["id"],
            "run_id": run["id"],
            "session_id": session_id,
            "kind": body.kind,
            "result": body.result,
            "has_url": body.url is not None,
            "has_note": bool(body.note),
            "via_agent_pat": agent_id_from_request(request) is not None,
        },
        result="success",
    )

    updated = _load_own_run(agent, run_id)
    updated = (await _enrich_runs([updated]))[0]
    return {
        **_serialize_run(updated, await _conversation_links(principal.user, [updated])),
        "outcome": updated.get("outcome_json"),
        "feedback_id": feedback["id"],
        "turn_id": turn_id,
    }


@router.get("/agent-runs/attention")
async def list_agent_run_attention(
    limit: int = 50,
    user: dict = Depends(get_current_user),
) -> dict:
    """Unacknowledged questions, failures and needs_attention runs across every agent you own.

    The one query behind the rail's attention badge. Scoped to
    `owner_user_id` — an agent shared TO you surfaces its runs on the
    agent's own page (above), but it is its owner who gets asked about them.
    """
    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(status_code=403, detail={"code": "session_required"})
    repo = agent_runs_repo()
    rows = repo.list_attention_for_owner(user["id"], limit=limit)
    rows = await _enrich_runs(rows)
    links = await _conversation_links(user, rows)
    return {"count": repo.count_attention_for_owner(user["id"]), "data": [_serialize_run(r, links) for r in rows]}


RECENT_RUNS_MAX_DAYS = 14


class AgentRunRecentOut(BaseModel):
    """Body of `GET /api/v1/agent-runs/recent` — the caller's agent runs since a moment."""

    since: str
    data: list[AgentRunOut]


@router.get("/agent-runs/recent", response_model=AgentRunRecentOut)
async def list_recent_agent_runs(
    since: datetime = Query(..., description="Start of the window, e.g. the caller's local midnight."),
    limit: int = Query(default=MAX_RUN_LIMIT, ge=1, le=MAX_RUN_LIMIT),
    user: dict = Depends(get_current_user),
) -> dict:
    """What your own agents did since a moment, for Home's Done for you.

    Every run of an agent you own that started or finished at or after
    `since`, newest first, whatever started it except a chat turn (a person
    typing at the agent is not work the agent did on its own). Scoped to
    `owner_user_id`, like `GET /agent-runs/attention`: an agent shared with
    you reports to its owner. `since` without a timezone is read as UTC and
    is clamped to the last fourteen days, so Done for you can show last
    week whole. A person only: an agent's or a
    sandbox's credential gets `403 session_required`.
    """
    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(status_code=403, detail={"code": "session_required"})
    now = datetime.now(UTC)
    moment = since if since.tzinfo else since.replace(tzinfo=UTC)
    moment = min(max(moment, now - timedelta(days=RECENT_RUNS_MAX_DAYS)), now)
    rows = await asyncio.to_thread(
        lambda: agent_runs_repo().list_recent_for_owner(user["id"], since=moment, limit=limit)
    )
    rows = await _enrich_runs(rows)
    links = await _conversation_links(user, rows)
    shown = await _chats_shown(user, rows)
    return {
        "since": moment.isoformat(),
        "data": [
            _serialize_run(r, links) if _chat_text_shown(r, shown) else _withhold_chat_text(_serialize_run(r, links))
            for r in rows
        ],
    }


class AttentionAcknowledgeRequest(BaseModel):
    """Body of `POST /api/v1/agent-runs/attention/acknowledge`."""

    #: Narrow to one schedule's runs — a row's Dismiss. Omitted: every run
    #: asking you, across every agent you own ("Dismiss all").
    schedule_id: str | None = Field(default=None, max_length=200)


class AttentionAcknowledgeOut(BaseModel):
    acknowledged: int
    count: int


@router.post("/agent-runs/attention/acknowledge", response_model=AttentionAcknowledgeOut)
async def acknowledge_agent_run_attention(
    body: AttentionAcknowledgeRequest | None = None,
    user: dict = Depends(require_session_token),
) -> dict:
    """Dismiss every run asking you, or one schedule's, in one request.

    The same set `GET /agent-runs/attention` lists (the repo reuses its
    predicate verbatim), so it can only clear what the badge is counting.
    A `schedule_id` that is not yours clears nothing and says so
    (`acknowledged: 0`), rather than a 404 that would confirm it exists.
    Acknowledging never changes a run's status. `count` is the badge's
    number afterwards — the same field the sibling GET returns.

    An interactive session only — no PAT of any kind, and deliberately no CLI
    or MCP surface (`_AGENT_RUN_ACK_REASON` in
    tests/test_documentation_api_triple_surface.py). Dismissing is a reader's
    "I have seen this"; a tool an agent can call would let it silence the
    notices that exist to reach its owner, all of them in one call.
    """
    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(status_code=403, detail={"code": "session_required"})
    repo = agent_runs_repo()
    schedule_id = body.schedule_id if body else None
    acknowledged = repo.acknowledge_attention_for_owner(user["id"], user["id"], trigger_ref=schedule_id)
    resolve_schedule_attention(
        schedule_id, f"Dismissed by {person_name(user)}", owner_id=user["id"], by_user_id=str(user["id"])
    )
    return {"acknowledged": acknowledged, "count": repo.count_attention_for_owner(user["id"])}


AGENT_RUN_CANCEL_SWITCH = "agent_run_cancel"
RUN_NOT_FOUND = "run_not_found"
RUN_ALREADY_FINISHED = "run_already_finished"
RUN_IS_CHAT_TURN = "run_is_chat_turn"
_CANCEL_STATUS = {"stopped": 200, "already_cancelled": 200, "requested": 202}


class AgentRunCancelRunOut(BaseModel):
    id: str
    status: str
    session_id: str | None = None
    dispatched: bool
    confirmed: bool
    completion_verified: bool


class AgentRunExposureOut(BaseModel):
    count: int
    amount_usd: str | None = None


class AgentRunPaymentsOut(BaseModel):
    paid: AgentRunExposureOut
    remaining_exposure: AgentRunExposureOut
    reserved: AgentRunExposureOut
    refused: int
    amounts_visible: bool


class AgentRunCancelOut(BaseModel):
    """Body of `POST /api/v1/agent-runs/{run_id}/cancel`."""

    state: Literal["stopped", "requested", "already_cancelled"]
    run: AgentRunCancelRunOut
    payments: AgentRunPaymentsOut


def _cancel_basis(
    run: dict[str, Any], caller_id: str, caller_is_admin: bool, session_principal_id: str | None = None
) -> str | None:
    ran_as_caller = not run.get("session_id") or session_principal_id == caller_id
    starter = run.get("triggered_by_user_id") or None
    if ran_as_caller and starter is not None and starter == caller_id:
        return "starter"
    if ran_as_caller and run.get("owner_user_id") == caller_id and starter in (None, caller_id):
        return "owner"
    if caller_is_admin:
        return "admin"
    return None


def _session_principal_id(run: dict[str, Any]) -> str | None:
    if not run.get("session_id"):
        return None
    return run_provenance(run, {"owner_user_id": run.get("owner_user_id")}).principal_id


def _run_payments(run: dict[str, Any], caller_id: str, caller_is_admin: bool) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    if run.get("session_id") and run.get("turn_id"):
        rows = wallet_repo().turn_exposure(run["session_id"], run["turn_id"])
    visible = caller_is_admin or all(r["funding_user_id"] == caller_id for r in rows)

    def bucket(state: str) -> dict[str, Any]:
        picked = [r for r in rows if r["state"] == state]
        amount = sum(r["amount_atomic"] for r in picked)
        return {
            "count": sum(r["count"] for r in picked),
            "amount_usd": atomic_to_usd(amount) if visible else None,
        }

    return {
        "paid": bucket("settled"),
        "remaining_exposure": bucket("signed"),
        "reserved": bucket("reserved"),
        "refused": sum(r["count"] for r in rows if r["state"] in ("refused", "released")),
        "amounts_visible": visible,
    }


def _cancel_run_block(decision: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": decision["run_id"],
        "status": decision.get("status"),
        "session_id": decision.get("session_id"),
        "dispatched": bool(decision.get("dispatched")),
        "confirmed": bool(decision.get("confirmed")),
        "completion_verified": bool(decision.get("completion_verified")),
    }


def _cancel_not_found() -> HTTPException:
    return HTTPException(status_code=404, detail={"code": RUN_NOT_FOUND})


@router.post(
    "/agent-runs/{run_id}/cancel",
    response_model=AgentRunCancelOut,
    responses={202: {"model": AgentRunCancelOut, "description": "Stop requested, not yet confirmed"}},
)
async def cancel_agent_run(
    run_id: str,
    request: Request,
    response: Response,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    """Request a stop of one agent run, by its id.

    Allowed for the person who started the run, the agent's owner for runs
    under the owner's own permissions, and an Admin. Anyone else, and any
    agent credential, gets a uniform `404 run_not_found`. `200 stopped` means
    the run was never handed to a runner and is closed; `202 requested` means
    it was dispatched and a stop was signalled, confirmed only on evidence (it
    may stay `requested` on a provider that cannot verify termination);
    `200 already_cancelled` is a repeat after confirmation. A run that already
    finished on its own verified end of turn answers `409 run_already_finished`;
    a chat turn answers `409 run_is_chat_turn` (use Stop in the conversation).
    `payments` lists what the run's turn bought: `paid` (settled),
    `remaining_exposure` (signed, not yet settled), `reserved` and `refused`;
    amounts are shown to the person who funded them and to an Admin, counts
    to everyone else. `409 feature_disabled` when run cancellation is disabled
    for ordinary runs; `501` on a DuckDB app-state instance.
    """
    runs = agent_runs_repo()
    from app.chat.agent_run_cancel import enabled

    cancel_enabled = enabled(getattr(request.app.state, "chat_config", None))
    audit = {"run_id": run_id}
    if isinstance(user, PRINCIPAL_TYPES) or agent_id_from_request(request) is not None:
        log_safe(user_id=None, action="agent_run.cancel", resource=f"agent_run:{run_id}", params=audit, result="denied")
        raise _cancel_not_found()
    run = await asyncio.to_thread(runs.get, run_id)
    caller_is_admin = await asyncio.to_thread(admin_reach, user["id"], conn)
    principal_id = await asyncio.to_thread(_session_principal_id, run) if run else None
    basis = _cancel_basis(run, user["id"], caller_is_admin, principal_id) if run else None
    if run is None or basis is None:
        log_safe(
            user_id=user["id"], action="agent_run.cancel", resource=f"agent_run:{run_id}", params=audit, result="denied"
        )
        raise _cancel_not_found()
    if not cancel_enabled:
        from app.chat.agent_run_cancel import existing_copilot_run

        if not await asyncio.to_thread(existing_copilot_run, run_id):
            raise HTTPException(
                status_code=409, detail={"code": "feature_disabled", "feature": AGENT_RUN_CANCEL_SWITCH}
            )
    audit = {"run_id": run_id, "agent_id": run.get("agent_id"), "basis": basis}
    if run.get("trigger_kind") == "chat":
        log_safe(
            user_id=user["id"],
            action="agent_run.cancel",
            resource=f"agent_run:{run_id}",
            params={**audit, "state": RUN_IS_CHAT_TURN},
            result="denied",
        )
        raise HTTPException(status_code=409, detail={"code": RUN_IS_CHAT_TURN})
    from app.chat import agent_run_cancel

    decision = await asyncio.to_thread(agent_run_cancel.request_cancel, run_id, user["id"])
    state = decision["state"]
    log_safe(
        user_id=user["id"],
        action="agent_run.cancel",
        resource=f"agent_run:{run_id}",
        params={**audit, "state": state},
        result="success" if state in _CANCEL_STATUS else "denied",
    )
    if state == "finished":
        raise HTTPException(
            status_code=409,
            detail={"code": RUN_ALREADY_FINISHED, "run": _cancel_run_block(decision)},
        )
    if state not in _CANCEL_STATUS:
        raise _cancel_not_found()
    refreshed = await asyncio.to_thread(runs.get, run_id) or run
    payments = await asyncio.to_thread(
        _run_payments, refreshed, user["id"], caller_is_admin and user_reaches_private_content(user["id"], conn)
    )
    response.status_code = _CANCEL_STATUS[state]
    return {"state": state, "run": _cancel_run_block(decision), "payments": payments}


@router.get("/jobs/{job_id}")
async def get_agent_job(
    job_id: str,
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    """Owner-scoped job read. 404 (not 403) when the job exists but belongs
    to someone else — existence is not leaked to a non-owner, matching the
    posture `app/api/agents_admin.py` documents for `{id}` routes.

    Defense-in-depth (mirrors `require_agent_runtime_principal`'s binding
    on the responses endpoint): when the presented credential is an agent
    PAT, ALSO 404 unless the job's own payload `agent_id` matches the PAT's
    `agent_id` claim — an owner's agent-A PAT must not be able to read a job
    that was created against agent B, even though both jobs belong to the
    same owner user.
    """
    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(status_code=404, detail={"code": "job_not_found"})

    job = _owned_job_or_404(job_id, request, user)

    # Self-audited rather than left to AuditFallbackMiddleware: PAT
    # resolution can independently write its own `token.first_use_new_ip`
    # row earlier in this same request
    # (MCP transport auth records no client IP, so the localhost self-call
    # `agent_job_get` makes looks like a new IP to the token) -- relying on
    # AuditFallbackMiddleware alone would then see a nonzero counter and
    # silently skip this route's declared `agent.job_read` action exactly for
    # the PAT-over-MCP path this tool exists for. Writing it here makes the
    # disclosure audit unconditional on what else fired first.
    log_safe(
        user_id=user.get("id"),
        action="agent.job_read",
        resource=f"/api/v1/jobs/{{job_id}} job_id={job_id}",
    )
    return _serialize_job(job)


@router.get("/jobs/{job_id}/files", response_model=SessionFilesResponse)
async def list_agent_job_files(
    job_id: str,
    request: Request,
    user: dict = Depends(get_current_user),
) -> SessionFilesResponse:
    """List the files an `agent_ask` / `POST /responses` job's run produced.

    Same two sources `GET /api/chat/sessions/{chat_id}/files` merges: files
    the turn-end harvest already copied into `agent_artifacts` (survives the
    sandbox), overlaid with whatever the live host sandbox still holds for a
    `docker`-provider session. Scoped to the job's owner via
    `_owned_job_or_404` — the exact same rule `GET /api/v1/jobs/{job_id}`
    uses, including the agent-PAT cross-agent check.

    A job that has not reached a session yet (still `queued`/`running` in
    `"fresh"` mode) returns an EMPTY list rather than 404: the job is real,
    it simply has not written anything yet. Exempt from audit (`exempt:
    self`, see `src/audit_posture.py`) — like its sibling `GET /api/v1/
    sessions/{session_id}/artifacts`, this lists filenames and sizes only,
    never file content.
    """
    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(status_code=404, detail={"code": "job_not_found"})

    job = _owned_job_or_404(job_id, request, user)
    _require_chat_access(user)
    chat_id = _job_session_id(job)
    if chat_id is None:
        return SessionFilesResponse(files=[], truncated=False)
    return await _list_session_files(request, user, chat_id)


@router.get(
    "/jobs/{job_id}/files/download",
    responses={200: {"content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}}},
)
async def download_agent_job_file(
    job_id: str,
    request: Request,
    path: str = Query(..., description="Session-relative file path, as returned by GET /api/v1/jobs/{job_id}/files."),
    user: dict = Depends(get_current_user),
) -> Response:
    """Download one file produced by an `agent_ask` / `POST /responses` job's run.

    Same owner scoping as `list_agent_job_files` (`_owned_job_or_404`), and
    the same serving posture as `GET /api/chat/sessions/{chat_id}/files/
    download`: served from the live engine sandbox or host sandbox
    (whichever this instance's `chat.provider` uses) when it still has the
    file, from the harvested copy otherwise. 404 uniformly for an unknown
    job, a job belonging to someone else (or a different agent than an
    agent-PAT's own scope), a job with no session yet, and a path that does
    not resolve inside that session — these cases are never distinguished
    in the response.

    The declared `application/octet-stream` response content type is for
    OpenAPI/generated-client purposes only — FastAPI otherwise advertises
    every response-model-less route as `application/json` regardless of what
    it actually returns, which would tell a generated client to expect JSON
    from a binary download (Devin Review on #3082).

    Self-audited (`agent.job_file_download`) for the same reason `GET
    /api/v1/jobs/{job_id}` is: this route is self-called by the
    `agent_job_file_download` MCP tool over a PAT/agent-PAT, and relying on
    `AuditFallbackMiddleware` alone risks the same same-request `token.
    first_use_new_ip` counter race that route's own comment documents.
    """
    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(status_code=404, detail={"code": "job_not_found"})

    job = _owned_job_or_404(job_id, request, user)
    _require_chat_access(user)
    rel = _validate_rel_path(path)
    chat_id = _job_session_id(job)
    if chat_id is None:
        raise HTTPException(status_code=404, detail={"code": "file_not_found"})

    log_safe(
        user_id=user.get("id"),
        action="agent.job_file_download",
        resource=f"/api/v1/jobs/{{job_id}}/files/download job_id={job_id}",
        params={"path": rel},
    )

    return await _serve_session_file(request, user, chat_id, rel)


_FILE_NOT_FOUND_HINT = (
    "The file is not in the session workspace or among its harvested copies. A file larger than "
    "chat.agent_api_artifact_max_bytes (25 MiB by default), or beyond chat.agent_api_artifact_max_files "
    "(20 by default) per run, is not kept once the sandbox ends."
)

_LINK_OUTSIDE_OUTPUTS_HINT = (
    "Only files under outputs/ can be linked. Write the file under outputs/ and link that path."
)


def _file_not_found(hint: str = _FILE_NOT_FOUND_HINT) -> HTTPException:
    return HTTPException(status_code=404, detail={"code": "file_not_found", "hint": hint})


class SessionFileLinkRequest(BaseModel):
    path: str = Field(..., description="Session-relative file path, as returned by the files listing.")


class SessionFileLinkResponse(BaseModel):
    url: str
    expires_at: str


async def _list_session_files(
    request: Request, user: dict, chat_id: str, *, live: bool = True, include_delegated: bool = True
) -> SessionFilesResponse:
    return await list_session_files_for_chat(
        getattr(request.app.state, "chat_repo", None),
        _chat_config(request),
        user,
        chat_id,
        live=live,
        include_delegated=include_delegated,
    )


async def _serve_session_file(
    request: Request, user: dict, chat_id: str, rel: str, within_outputs: bool = False
) -> Response:
    turn_marks.note_session_outputs(chat_id)
    upload = await asyncio.to_thread(_chat_upload_file, user["email"], chat_id, rel)
    if upload is not None:
        return DisconnectAwareFileResponse(
            path=str(upload),
            media_type=_download_media_type(upload.name),
            headers=_attachment_headers(upload.name),
        )
    cfg = _chat_config(request)
    return await download_file_for_chat(user, chat_id, rel, cfg, within_outputs)


def _session_not_found() -> HTTPException:
    return HTTPException(status_code=404, detail={"code": "session_not_found"})


def _owned_chat_session_or_404(session_id: str, request: Request, user: dict, *, mint: bool = False) -> Any:
    if isinstance(user, PRINCIPAL_TYPES) or not isinstance(user, dict) or not user.get("email"):
        raise _session_not_found()
    _require_chat_access(user)
    try:
        validate_chat_session_id(session_id)
    except ValueError:
        raise _session_not_found() from None
    repo = getattr(request.app.state, "chat_repo", None)
    if repo is None:
        raise _session_not_found()
    session = repo.get_session(session_id)
    if session is None or session.user_email != user["email"]:
        raise _session_not_found()
    if mint and getattr(session, "delegated_from", None) != request_chat_session_id(request, user):
        refuse_driving_another_session(request, user, session_id)
    if session_audience.hidden_under_view_as(session, user):
        raise _session_not_found()
    pat_agent_id = agent_id_from_request(request)
    if pat_agent_id is not None and not _agent_pat_reaches(repo, session, pat_agent_id):
        raise _session_not_found()
    return session


def _agent_pat_reaches(repo: Any, session: Any, pat_agent_id: str) -> bool:
    if pat_agent_id == getattr(session, "agent_id", None):
        return True
    parent_id = getattr(session, "delegated_from", None)
    if not parent_id:
        return False
    parent = repo.get_session(parent_id)
    return (
        parent is not None
        and getattr(parent, "user_email", None) == session.user_email
        and getattr(parent, "agent_id", None) == pat_agent_id
    )


@router.get("/sessions/{session_id}/files", response_model=SessionFilesResponse)
async def list_agent_session_files(
    session_id: str,
    request: Request,
    live: bool = Query(
        True,
        description="false skips the live engine sandbox call and lists only files already harvested or uploaded.",
    ),
    user: dict = Depends(get_current_user),
) -> SessionFilesResponse:
    """List the files an agent session produced.

    The key a SYNCHRONOUS `agent_ask` / `POST /api/v1/agents/{slug}/responses`
    answer hands back is its `session_id` (a `200` carries no `job_id`), so
    this is the route that reaches a quick answer's files; the job-keyed
    `GET /api/v1/jobs/{job_id}/files` serves the same listing for a
    background run. Same two sources and the same `SessionFilesResponse` shape.
    Owner-only: 404 uniformly for an unknown session, someone else's session,
    and (agent-PAT caller) a session of a different agent. Exempt from audit
    (`exempt:self`) like the job listing: filenames and sizes only.

    Files of sessions opened from this one in another agent are listed
    too, each entry carrying the `session_id` it lives in; download or link
    such a file with that id. An entry of the session itself has no
    `session_id`. Delegated sessions are discoverable on the Postgres backend
    only.
    """
    _owned_chat_session_or_404(session_id, request, user)
    return await _list_session_files(request, user, session_id, live=live)


@router.get(
    "/sessions/{session_id}/files/download",
    response_class=Response,
    responses={200: {"content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}}},
)
async def download_agent_session_file(
    session_id: str,
    request: Request,
    path: str = Query(
        ..., description="Session-relative file path, as returned by GET /api/v1/sessions/{session_id}/files."
    ),
    user: dict = Depends(get_current_user),
) -> Response:
    """Download one file an agent session produced.

    Same owner scoping as `list_agent_session_files` and the same serving
    posture as the job download: attachment + nosniff, from the live sandbox
    when it still has the file, from the harvested copy otherwise; 404 for
    anything that does not resolve. Self-audited (`agent.session_file_download`)
    because the MCP tool self-calls it over a PAT, where a same-request
    `token.first_use_new_ip` row would make the middleware skip the declared
    action.
    """
    _owned_chat_session_or_404(session_id, request, user)
    rel = _validate_rel_path(path)
    log_safe(
        user_id=user.get("id"),
        action="agent.session_file_download",
        resource=f"/api/v1/sessions/{{session_id}}/files/download session_id={session_id}",
        params={"path": rel},
    )
    try:
        return await _serve_session_file(request, user, session_id, rel)
    except HTTPException as exc:
        if exc.status_code == 404:
            raise _file_not_found() from None
        raise


@router.post("/sessions/{session_id}/files/link", response_model=SessionFileLinkResponse)
async def create_agent_session_file_link(
    session_id: str,
    body: SessionFileLinkRequest,
    request: Request,
    user: dict = Depends(get_current_user),
) -> SessionFileLinkResponse:
    """Mint a short-lived signed link a browser can open without a token.

    Owner-only, same scoping as the files listing. Only a deliverable can be
    linked: the file must exist under `outputs/`; a path elsewhere answers
    `404 file_not_found` with a hint saying so.
    The link is `GET /api/v1/files/shared/{token}` on the instance's public
    URL (`PUBLIC_URL` / `server.public_url` / `AGNES_BASE_URL` / `SERVER_URL`
    when it is an absolute http(s) origin; the request's own host is never
    used, and `409 public_url_not_pinned` is returned when no such origin is
    configured). The token is signed with
    the server key, carries only the owner, session and path, expires after
    `agent_runtime.file_link_ttl_s` seconds (default 600, clamped 60-86400),
    and is re-checked against the live session on every use. The audit row
    records the path, never the token.
    """
    _owned_chat_session_or_404(session_id, request, user, mint=True)
    rel = _validate_rel_path(body.path)
    if not rel.startswith(OUTPUTS_PREFIX):
        raise _file_not_found(_LINK_OUTSIDE_OUTPUTS_HINT)
    if not await file_exists_for_chat(user, session_id, rel, _chat_config(request), within_outputs=True):
        raise _file_not_found()
    origin = shareable_origin()
    if origin is None:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "public_url_not_pinned",
                "message": "This instance has no public URL pinned, so a link a remote client can open cannot be built.",
                "hint": "Ask an admin to set server.public_url in /admin/server-config.",
            },
        )
    token, expires_at = mint_file_link_token(
        user_id=user["id"],
        email=user["email"],
        session_id=session_id,
        path=rel,
        parent_token_id=request_credential_lineage_claims(request).get(PARENT_TOKEN_ID_CLAIM),
        anchor_claims=request_credential_anchor_claims(request),
    )
    log_safe(
        user_id=user.get("id"),
        action="agent.session_file_link",
        resource=f"/api/v1/sessions/{{session_id}}/files/link session_id={session_id}",
        params={"path": rel},
    )
    return SessionFileLinkResponse(
        url=f"{origin}/api/v1/files/shared/{token}",
        expires_at=expires_at.isoformat(),
    )


_SHARED_LINK_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex",
}

_LINK_EXPIRED_TEXT = "This link has expired. Ask the agent or {brand} for a new one."

_LINK_EXPIRED_HTML = (
    '<!doctype html><html lang="en"><head><meta charset="utf-8">'
    '<meta name="viewport" content="width=device-width, initial-scale=1">'
    '<meta name="robots" content="noindex"><title>Link expired</title></head>'
    "<body><h1>Link expired</h1><p>This download link has expired. "
    "Ask the agent or {brand} for a new one.</p></body></html>"
)


def _link_not_found() -> HTTPException:
    return HTTPException(status_code=404, detail={"code": "link_not_found"}, headers=_SHARED_LINK_HEADERS)


def _link_expired_response(request: Request) -> Response:
    accept = request.headers.get("accept", "")
    if "text/html" in accept:
        return HTMLResponse(with_brand(_LINK_EXPIRED_HTML, html=True), status_code=410, headers=_SHARED_LINK_HEADERS)
    return PlainTextResponse(with_brand(_LINK_EXPIRED_TEXT), status_code=410, headers=_SHARED_LINK_HEADERS)


def _shared_link_owner(claims: dict) -> dict | None:
    owner = users_repo().get_by_id(claims["sub"])
    if owner is None or not bool(owner.get("active", True)) or owner.get("email") != claims["email"]:
        return None
    if session_revoked(owner, claims.get("iat")):
        return None
    if not file_link_parent_alive(claims, owner):
        return None
    if not can_access(owner["id"], ResourceType.CHAT.value, "chat"):
        return None
    return owner


@shared_files_router.get(
    "/files/shared/{token}",
    response_class=Response,
    responses={
        200: {"content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}},
        410: {"content": {"text/html": {"schema": {"type": "string"}}, "text/plain": {"schema": {"type": "string"}}}},
    },
)
async def download_shared_agent_file(token: str, request: Request) -> Response:
    """Serve a file through a signed link from `POST /api/v1/sessions/{session_id}/files/link`.

    Carries no credential header by design: the link itself is the
    credential. A wrong, tampered or other-typed token, a session that is no
    longer the minting user's, and a path that no longer resolves all answer
    the same uniform 404. The one exception is a token whose signature is
    valid but whose lifetime has run out: it answers `410` with a short fixed
    page (HTML when the client accepts it, plain text otherwise) telling the
    reader to ask for a new link, and nothing else. Every response carries
    `Cache-Control: no-store`, `Referrer-Policy: no-referrer` and
    `X-Robots-Tag: noindex`. Read-only: nothing is mutated, so no CSRF token
    applies. Self-audited (`agent.session_file_shared_download`) as the
    minting user; the token never enters the audit row.
    """
    claims = verify_file_link_token(token)
    if claims is None:
        if file_link_expired(token):
            return _link_expired_response(request)
        raise _link_not_found()
    try:
        rel = _validate_rel_path(claims["path"])
        validate_chat_session_id(claims["sid"])
    except (HTTPException, ValueError):
        raise _link_not_found() from None
    if not rel.startswith(OUTPUTS_PREFIX):
        raise _link_not_found()
    owner = await asyncio.to_thread(_shared_link_owner, claims)
    if owner is None:
        raise _link_not_found()
    repo = getattr(request.app.state, "chat_repo", None)
    session = repo.get_session(claims["sid"]) if repo is not None else None
    if session is None or session.user_email != owner["email"]:
        raise _link_not_found()
    if not await file_exists_for_chat(owner, claims["sid"], rel, _chat_config(request), within_outputs=True):
        raise _link_not_found()
    log_safe(
        user_id=owner["id"],
        action="agent.session_file_shared_download",
        resource=f"/api/v1/files/shared session_id={claims['sid']}",
        params={"path": rel, "via": "signed_link"},
    )
    try:
        served = await _serve_session_file(request, owner, claims["sid"], rel, within_outputs=True)
    except HTTPException:
        raise _link_not_found() from None
    served.headers.update(_SHARED_LINK_HEADERS)
    return served

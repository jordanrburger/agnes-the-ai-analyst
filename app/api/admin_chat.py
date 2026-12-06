"""Admin observability for chat sessions."""

from __future__ import annotations

import asyncio
import logging
import secrets
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from app.auth.access import require_admin
from app.auth.dependencies import _get_db
from app.auth.super_admin import can_read_transcripts, require_super_admin, require_transcript_access, super_admin_mode
from app.chat.llm_main import live_config
from app.chat.readiness import (
    ENV_ANTHROPIC,
    PROVIDER_KEYS,
    get_llm_runtime_diagnostic,
    secret_status,
    test_anthropic_key,
    test_docker_sandbox,
    test_gateway_credentials,
    test_vertex_credentials,
    test_wif_credentials,
)
from app.chat.runtime_workspace import workspace_dir
from app.coordination.base import CoordinationUnavailable
from app.coordination.factory import coordination
from src.audit_helpers import log_safe
from src.repositories import audit_repo

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/admin/chat", tags=["admin-chat"])


# WS auth tickets for the admin tail route ride the coordination backend
# (single-use KV with TTL) — same mechanism as the chat-WS ticket pattern in
# `app/api/chat.py`: a short-TTL one-shot token gates the WebSocket open.
# Without this, the tail route streamed any session's run.log to any
# anonymous WS caller — a confidentiality bypass. Riding the coordination
# backend (rather than a module-level dict) makes tickets visible across
# replicas when `coordination.backend=redis` is configured.
_ADMIN_TICKET_TTL_SEC = 60
_ADMIN_TICKET_KEY_PREFIX = "admin-tail-ticket:"


def _issue_admin_ticket(user_id: str) -> str:
    ticket = secrets.token_urlsafe(32)
    coordination().kv_set(f"{_ADMIN_TICKET_KEY_PREFIX}{ticket}", user_id, ttl_s=_ADMIN_TICKET_TTL_SEC)
    return ticket


def _consume_admin_ticket(ticket: str) -> str | None:
    return coordination().kv_delete(f"{_ADMIN_TICKET_KEY_PREFIX}{ticket}")


class AdminChatSession(BaseModel):
    id: str
    user_email: str
    state: str
    pid: int | None
    started_at: str
    last_activity: str
    crash_count: int


class AdminChatSessionList(BaseModel):
    sessions: list[AdminChatSession]
    warning: Literal["chat_disabled"] | None = None


class AdminChatTailTicket(BaseModel):
    ticket: str
    ws_url: str


@router.get(
    "",
    response_model=AdminChatSessionList,
    response_model_exclude_unset=True,
    responses={200: {"content": {"text/html": {"schema": {"type": "string"}}}}},
)
async def list_active(request: Request, admin: dict = Depends(require_admin)):
    """List active chat sessions (or render the dashboard shell).

    Content-negotiated: browsers (``Accept: text/html``) get the React
    page shell, which then re-fetches this endpoint with
    ``Accept: application/json`` to populate the table.  Programmatic
    callers get the JSON payload directly.

    Single-endpoint design (per Task B.3 + architect finding #8) — the
    dashboard URL must match the JSON URL so admins typing /admin/chat
    in the address bar see something, not a 404.
    """
    accept = request.headers.get("accept", "")
    if "text/html" in accept and "application/json" not in accept:
        from app.web import spa

        shell = next(r for r in spa.SPA_ROUTES if r.spa and r.path == router.prefix)
        return await run_in_threadpool(spa.render_shell, request, admin, shell, spa.SPA_ROUTES)
    mgr = getattr(request.app.state, "chat_manager", None)
    if mgr is None:
        return AdminChatSessionList(sessions=[], warning="chat_disabled")
    return AdminChatSessionList(
        sessions=[
            AdminChatSession(
                id=live.chat_id,
                user_email=live.user_email,
                state=live.state.value,
                pid=live.handle.pid if live.handle else None,
                started_at=live.started_at.isoformat(),
                last_activity=live.last_activity.isoformat(),
                crash_count=live.crash_count,
            )
            for live in mgr.list_live()
        ]
    )


class ChatSecretsBody(BaseModel):
    anthropic_api_key: str | None = None


class ChatSecretState(BaseModel):
    set: bool
    required: bool


class ChatLlmRuntime(BaseModel):
    """The last classified LLM-credential failure chat hit at runtime."""

    reason: str
    detail: str = ""
    status_code: int | None = None
    at: str | None = None


class ChatReadinessResponse(BaseModel):
    """Presence-only chat readiness; never carries a secret value."""

    anthropic_api_key_source: Literal["page", "server", "unset"] = "unset"
    anthropic_api_key_server_fallback: bool = False
    enabled: bool
    provider: str
    llm_provider: str
    follows_main: bool = False
    gateway_provider: str | None = None
    runs_without_claude: bool = False
    secrets: dict[str, ChatSecretState]
    missing: list[str]
    ready: bool
    unmetered_caps: list[str] = []
    llm_runtime: ChatLlmRuntime | None = None


class ChatSecretsSaveResponse(BaseModel):
    changed: list[str]
    restart_required: bool
    status: ChatReadinessResponse


class ChatProbeResult(BaseModel):
    ok: bool
    detail: str = ""


class ChatSecretsTestResponse(BaseModel):
    anthropic_api_key: ChatProbeResult
    docker_sandbox: ChatProbeResult | None = None


@router.get("/readiness", response_model=ChatReadinessResponse)
async def chat_readiness(request: Request, _admin: dict = Depends(require_admin)):
    """Presence-only readiness snapshot (no secret values leak).

    ``llm_runtime`` carries the last classified LLM-credential failure the chat
    broker hit at runtime (``{reason, detail, status_code, at}``) or ``None``
    when healthy — so the admin banner distinguishes an invalid/expired key, an
    unfunded account, and a provider outage instead of guessing from an opaque
    chat error (#884)."""
    status = secret_status(live_config(getattr(request.app.state, "chat_config", None)))
    status["llm_runtime"] = get_llm_runtime_diagnostic(request.app.state)
    from app.secrets import server_env_value

    status["anthropic_api_key_source"] = _anthropic_key_source()
    status["anthropic_api_key_server_fallback"] = server_env_value(ENV_ANTHROPIC) is not None
    return status


def _anthropic_key_source() -> Literal["page", "server", "unset"]:
    from app.secrets import overlay_token_present, server_env_value

    if overlay_token_present(ENV_ANTHROPIC):
        return "page"
    return "server" if server_env_value(ENV_ANTHROPIC) is not None else "unset"


@router.post("/secrets", response_model=ChatSecretsSaveResponse)
async def set_chat_secrets(
    body: ChatSecretsBody,
    request: Request,
    admin: dict = Depends(require_super_admin),
    conn=Depends(_get_db),
):
    """Persist chat provider secrets to the env-overlay (survives restart).

    Only non-empty values are written; omitted / blank fields leave the
    existing secret untouched (so the UI can save one key without clobbering
    the other). Setting a key updates ``os.environ`` immediately, but the
    startup gates already decided whether to build ``ChatManager`` — so a
    restart is required to actually turn chat on. Audited without the value.
    """
    from app.secrets import persist_overlay_token

    changed: list[str] = []
    if body.anthropic_api_key and body.anthropic_api_key.strip():
        persist_overlay_token(ENV_ANTHROPIC, body.anthropic_api_key.strip())
        changed.append("anthropic_api_key")
    if not changed:
        raise HTTPException(422, detail="no secret provided")

    try:
        audit_repo().log(
            user_id=admin.get("id"),
            action="chat.secrets.update",
            resource="chat",
            params={"changed": changed},  # names only — never the values
            result="success",
        )
    except Exception:
        logger.exception("failed to audit chat.secrets.update")

    return {
        "changed": changed,
        "restart_required": True,
        "status": secret_status(live_config(getattr(request.app.state, "chat_config", None))),
    }


@router.delete("/secrets/anthropic_api_key", status_code=204)
async def remove_chat_key(admin: dict = Depends(require_super_admin)) -> None:
    """Remove the chat key saved from the admin page. A key set in the server's own
    environment can't be removed here (it would come back on restart): 409."""
    from app.secrets import overlay_token_present, persist_overlay_token

    if not overlay_token_present(ENV_ANTHROPIC):
        raise HTTPException(
            409,
            detail={
                "error": "set_on_server",
                "hint": "The chat key is set on the server itself. Ask whoever runs it to remove it.",
            },
        )
    from app.secrets_vault import VaultKeyInvalidError

    try:
        persist_overlay_token(ENV_ANTHROPIC, None)
    except VaultKeyInvalidError as exc:
        raise HTTPException(
            409,
            detail={
                "error": "vault_key_invalid",
                "hint": "The server's secrets key is misconfigured, so the chat key can't be removed. "
                "Ask whoever runs the server to fix AGNES_VAULT_KEY.",
            },
        ) from exc
    log_safe(
        user_id=admin.get("id"),
        action="chat.secrets.update",
        resource="chat",
        params={"removed": ["anthropic_api_key"]},
        result="success",
    )


@router.post("/secrets/test", response_model=ChatSecretsTestResponse, response_model_exclude_none=True)
async def test_chat_secrets(request: Request, _admin: dict = Depends(require_admin)):
    """Live-probe the currently-configured credentials. Per-key ``{ok, detail}``.

    The ``anthropic_api_key`` slot probes whatever the LLM provider/auth mode
    actually uses: the static key in ``api_key`` mode, the workload-identity
    federation (mint a token + confirm the API accepts it) in
    ``workload_identity`` mode, Google ADC + a Vertex completion when
    ``chat.llm.provider`` is ``vertex``, or a completion through the chat LLM
    gateway with its vault key when it is ``gateway`` — so the admin "test connection"
    surface works in every mode. The slot name stays ``anthropic_api_key``
    for UI compatibility; the detail string identifies which probe ran.

    The sandbox slot is provider-aware: ``docker_sandbox`` (sidecar + daemon +
    image, via the apps-runner probe) on a docker deployment; any other
    deployment gets only the anthropic probe, and a red row for a credential the instance will never use is
    noise, not a signal.
    """
    chat_config = live_config(getattr(request.app.state, "chat_config", None))
    llm_auth = getattr(chat_config, "llm_auth", "api_key")
    llm_provider = getattr(chat_config, "llm_provider", "anthropic")
    status = secret_status(chat_config)
    if status["runs_without_claude"] and PROVIDER_KEYS in status["missing"]:
        anthropic_probe = {"ok": False, "detail": "the provider chat's models come from has no key"}
    elif status["runs_without_claude"]:
        anthropic_probe = {
            "ok": True,
            "detail": "chat runs only on models from named providers and needs no Claude key",
        }
    elif getattr(chat_config, "follows_main", False) and llm_provider != "vertex":
        anthropic_probe = await _test_main_key(chat_config)
    elif llm_provider == "vertex":
        anthropic_probe = await test_vertex_credentials(
            getattr(chat_config, "vertex_project_id", ""),
            getattr(chat_config, "vertex_region", ""),
        )
    elif llm_provider == "gateway":
        anthropic_probe = await test_gateway_credentials()
    elif llm_auth == "workload_identity":
        anthropic_probe = await test_wif_credentials()
    else:
        anthropic_probe = await test_anthropic_key()
    result: dict = {"anthropic_api_key": anthropic_probe}
    if getattr(chat_config, "provider", "docker") == "docker":
        result["docker_sandbox"] = await test_docker_sandbox(getattr(chat_config, "docker_image", ""))
    return result


async def _test_main_key(chat_config: Any) -> dict:
    from app.chat.llm_main import NOT_CLAUDE, main_anthropic_key, refusal_message

    if getattr(chat_config, "llm_provider", "") != "anthropic":
        return {"ok": False, "detail": refusal_message(NOT_CLAUDE, getattr(chat_config, "main_kind", ""))}
    key = await asyncio.to_thread(main_anthropic_key)
    if not key:
        return {"ok": False, "detail": "the main AI provider has no key"}
    return await test_anthropic_key(key)


@router.delete("/{chat_id}", status_code=204)
async def admin_kill(chat_id: str, request: Request, _admin: dict = Depends(require_admin)):
    mgr = getattr(request.app.state, "chat_manager", None)
    if mgr is None:
        raise HTTPException(503, detail="chat_disabled")
    await mgr.kill(chat_id, reason="admin_kill")


@router.get("/{chat_id}/debug")
async def admin_debug(
    chat_id: str,
    request: Request,
    _admin: dict = Depends(require_transcript_access),
) -> dict:
    """Admin-only introspection of per-session in-process counters.

    Used by the E2E suite (notably ``tests/e2e/test_bq_budget.py``) to
    read counters that previously had to be poked via ``docker exec
    python -c ...`` against module globals. Under a remote-sandbox
    provider there is no ``docker exec`` into the runner, so the test
    reads from this endpoint
    instead. The shape is intentionally narrow: just the counters the
    suite needs to assert on.
    """
    try:
        from app.api.query import session_bq_bytes

        bq_bytes = session_bq_bytes(chat_id)
    except Exception:
        bq_bytes = 0
    # session_state — live-manager view, if attached
    mgr = getattr(request.app.state, "chat_manager", None)
    live = None
    if mgr is not None:
        live = next(
            (s for s in mgr.list_live() if s.chat_id == chat_id),
            None,
        )
    return {
        "chat_id": chat_id,
        "bq_bytes": bq_bytes,
        "live": (
            {
                "state": live.state.value,
                "crash_count": live.crash_count,
                "started_at": live.started_at.isoformat(),
                "last_activity": live.last_activity.isoformat(),
            }
            if live is not None
            else None
        ),
    }


@router.post("/{chat_id}/tail-ticket")
async def tail_ticket(
    chat_id: str,
    request: Request,
    admin: dict = Depends(require_transcript_access),
) -> AdminChatTailTicket:
    """Issue a short-TTL one-shot ticket for the tail WebSocket.

    The WebSocket itself can't carry the admin's session cookie/Authorization
    reliably across browsers (Safari in particular strips cookies on WS
    upgrades from `fetch`), so we mint a ticket here under the normal admin
    auth flow and the JS hands it to the WS as a query parameter.

    POST, not GET, for two reasons that are the same reason: minting a
    credential is a state change, and the brokered admin-READ surface
    (``app/api/broker.py``) replays every ``GET``/``HEAD`` admin route under
    the caller's resolved identity precisely BECAUSE "never mutate on GET" is
    supposed to hold. As a GET this route was the counterexample — a chat
    sandbox could ask the broker for it and get back a live ticket for
    ``/admin/chat/{any_chat_id}/tail``, i.e. read another user's live session.
    The sandbox runs an agent that any document it reads can prompt-inject, so
    that is a real path, not a theoretical one. Guarded by
    ``tests/test_broker_routes.py::test_no_admin_get_route_mints_a_credential``.
    """
    # Verify the session exists so 404 surfaces here rather than mid-WS.
    repo = getattr(request.app.state, "chat_repo", None)
    if repo is None:
        raise HTTPException(status_code=503, detail="chat_disabled")
    session = repo.get_session(chat_id)
    if session is None:
        raise HTTPException(status_code=404, detail="session_not_found")
    if _withheld_from_admins(session):
        await run_in_threadpool(_log_tail_withheld, admin["id"], chat_id)
        raise HTTPException(status_code=403, detail="transcript_withheld")
    if await run_in_threadpool(_scoring_withheld, session, admin["id"]):
        await run_in_threadpool(_log_tail_withheld, admin["id"], chat_id)
        raise HTTPException(status_code=403, detail="transcript_withheld")
    if _tail_unrated(admin, chat_id):
        raise HTTPException(status_code=403, detail=_TAIL_PENDING)
    ticket = _issue_admin_ticket(admin["id"])
    return AdminChatTailTicket(ticket=ticket, ws_url=f"/admin/chat/{chat_id}/tail?ticket={ticket}")


@router.websocket("/{chat_id}/tail")
async def admin_tail(ws: WebSocket, chat_id: str, ticket: str = ""):
    # Ticket auth BEFORE accept() — invalid callers get close(4401) without
    # ever seeing protocol-upgrade success. A coordination-backend blip
    # (e.g. Redis unreachable) surfaces as 4503 rather than propagating an
    # uncaught exception out of the WS handler.
    try:
        user_id = _consume_admin_ticket(ticket)
    except CoordinationUnavailable:
        await ws.close(code=4503, reason="coordination_unavailable")
        return
    if user_id is None:
        await asyncio.to_thread(
            log_safe,
            user_id=None,
            action="chat.session.tail_rejected",
            resource=f"chat_session:{chat_id}",
            params={"reason": "invalid_or_expired_ticket"},
            result="denied",
            client_kind="web",
        )
        await ws.close(code=4401, reason="invalid_or_expired_ticket")
        return
    if super_admin_mode() and not await asyncio.to_thread(can_read_transcripts, user_id):
        await asyncio.to_thread(
            log_safe,
            user_id=user_id,
            action="chat.session.tail_rejected",
            resource=f"chat_session:{chat_id}",
            params={"reason": "transcript_access_required"},
            result="denied",
            client_kind="web",
        )
        await ws.close(code=4403, reason="transcript_access_required")
        return
    repo = getattr(ws.app.state, "chat_repo", None)
    if repo is None:
        await ws.close(code=4404)
        return
    s = repo.get_session(chat_id)
    if s is None:
        await ws.close(code=4404)
        return
    if _withheld_from_admins(s):
        await asyncio.to_thread(_log_tail_withheld, user_id, chat_id)
        await ws.close(code=4403, reason="transcript_withheld")
        return
    if await asyncio.to_thread(_scoring_withheld, s, user_id):
        await asyncio.to_thread(_log_tail_withheld, user_id, chat_id)
        await ws.close(code=4403, reason="transcript_withheld")
        return
    if await asyncio.to_thread(_tail_unrated_for, user_id, chat_id):
        await ws.close(code=4403, reason="transcript_pending")
        return
    await ws.accept()
    # The admin is now streaming ANOTHER user's live chat log. The ticket
    # issuance (a separate POST) records that permission was granted; only
    # this row records that the content was actually watched, which is the
    # event a "who read whose conversation" question is really asking about.
    await asyncio.to_thread(
        log_safe,
        user_id=user_id,
        action="chat.session.tail_view",
        resource=f"chat_session:{chat_id}",
        params={"subject_email": s.user_email},
        result="success",
        client_kind="web",
    )
    chat_data_dir = getattr(ws.app.state, "chat_data_dir", None)
    if chat_data_dir is None:
        await ws.send_json({"type": "no_log", "reason": "chat_data_dir_not_configured"})
        await ws.close()
        return
    try:
        log_path = await asyncio.to_thread(workspace_dir, s) / "run.log"
    except ValueError:
        await ws.send_json({"type": "no_log"})
        await ws.close()
        return
    if not log_path.exists():
        await ws.send_json({"type": "no_log"})
        await ws.close()
        return
    with log_path.open("r") as f:
        f.seek(0, 2)  # tail: start from end
        try:
            while True:
                batch = []
                while len(batch) < _TAIL_BATCH_LINES and (line := f.readline()):
                    batch.append(line)
                if not batch:
                    await asyncio.sleep(0.5)
                    continue
                if await asyncio.to_thread(_repository_touched_now, repo, chat_id):
                    await ws.close(code=4403, reason="transcript_withheld")
                    return
                if await asyncio.to_thread(_scoring_withheld_now, repo, chat_id, user_id):
                    await ws.close(code=4403, reason="transcript_withheld")
                    return
                for line in batch:
                    await ws.send_json({"type": "line", "text": line.rstrip()})
        except WebSocketDisconnect:
            return


_TAIL_BATCH_LINES = 200

_TAIL_PENDING = {
    "code": "transcript_pending",
    "message": "Session analysis has not checked a live conversation for sensitive content, so its log is not "
    "shown while session sensitivity is on.",
}


def _tail_unrated(actor: dict, chat_id: str) -> bool:
    from app.auth.session_sensitivity import reads_as_participant, sensitivity_on

    return sensitivity_on() and not reads_as_participant(actor, chat_id)


def _tail_unrated_for(user_id: str, chat_id: str) -> bool:
    from src.repositories import users_repo

    return _tail_unrated(users_repo().get_by_id(user_id) or {"id": user_id}, chat_id)


def _repository_touched_now(repo, chat_id: str) -> bool:
    try:
        current = repo.get_session(chat_id)
    except Exception:  # noqa: BLE001
        return True
    return current is None or _withheld_from_admins(current)


def _scoring_withheld(session, viewer_user_id: str) -> bool:
    from dataclasses import replace

    from app.auth.admin_gate import run_with_gate_state
    from app.auth.scoring_identity import ScoringAuthorityLost, _check_authority, binding_of_session, session_is_scoring

    binding = binding_of_session(session)
    if binding is None:
        return session_is_scoring(session)
    try:
        run_with_gate_state(None, _check_authority, replace(binding, initiator_user_id=viewer_user_id))
    except ScoringAuthorityLost:
        return True
    return False


def _log_tail_withheld(user_id: str, chat_id: str) -> None:
    log_safe(
        user_id=user_id,
        action="chat.session.tail_rejected",
        resource=f"chat_session:{chat_id}",
        params={"reason": "transcript_withheld"},
        result="denied",
        client_kind="web",
    )


def _scoring_withheld_now(repo, chat_id: str, viewer_user_id: str) -> bool:
    try:
        current = repo.get_session(chat_id)
        return current is None or _scoring_withheld(current, viewer_user_id)
    except Exception:  # noqa: BLE001
        return True


def _withheld_from_admins(session) -> bool:
    return (
        getattr(session, "knowledge_repository_touched_at", None) is not None
        or getattr(session, "private_since", None) is not None
    )

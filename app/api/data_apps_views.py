"""Agent-readable views of a hosted data app.

``GET  /api/data-apps/{slug}/views``              lists the views (and tabs) the app declares
``POST /api/data-apps/{slug}/views/{view}/read``  runs one with bound parameters
``GET  /api/data-apps/{slug}/agent-access``       the app's agent access state and description
``PUT  /api/data-apps/{slug}/agent-access``       the owner or an admin turns it on or off
``POST /api/data-apps/{slug}/agent-access/sync``  re-reads the description from the deployed version

Views are served only while the app's agent access is on and its description is synced.

Authorization: the caller must be able to open the app (``can_view_data_app``)
and, for an agent session, so must the agent's owner. Only a person (session or
user PAT) or a live agent session may call; every other restricted principal is
refused. The SQL then runs through the ``/api/query`` path as the principal the
caller acts as (``src.data_apps.views_service.resolve_acting_identity``).
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.api.data_apps import _get_row_or_404
from app.auth.data_app_viewer import data_app_role
from app.auth.dependencies import get_current_user, reject_keboola_header_credential
from app.auth.rate_limit import limiter as _rate_limiter
from app.auth.session_principal import PRINCIPAL_TYPES, AgentPrincipal
from src.audit_helpers import client_kind_from_user, log_safe
from src.data_apps import views_service
from src.data_apps.identity import data_identity_of
from src.data_apps.views import ViewsError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/data-apps", tags=["data-apps"])


class _ReadViewBody(BaseModel):
    parameters: dict[str, Any] = Field(default_factory=dict)


def _gate() -> None:
    if not views_service.switch_enabled():
        raise HTTPException(status_code=404, detail="agent_data_app_access_disabled")


def _authorize(user: Any, row: dict) -> None:
    if isinstance(user, PRINCIPAL_TYPES) and not isinstance(user, AgentPrincipal):
        raise HTTPException(status_code=403, detail="forbidden")
    try:
        allowed = views_service.caller_can_reach_app(user, row)
    except views_service.ViewAccessError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    if not allowed:
        raise HTTPException(status_code=403, detail="forbidden")


def _views_error(exc: ViewsError) -> HTTPException:
    status = (
        422
        if exc.code.startswith(("view", "tab", "about", "metric", "chart")) or exc.code.endswith("parameter")
        else 400
    )
    if exc.code in ("unknown_parameter", "invalid_parameter", "missing_parameter"):
        status = 422
    return HTTPException(status_code=status, detail={"error": exc.code, **exc.detail})


def _access_error(exc: views_service.ViewAccessError) -> HTTPException:
    detail: Any = {"error": exc.code, **exc.detail} if exc.detail else exc.code
    return HTTPException(status_code=exc.status, detail=detail)


def _agent_id(user: Any) -> str | None:
    return user.agent_id if isinstance(user, AgentPrincipal) else None


@router.get("/{slug}/views")
async def list_data_app_views(slug: str, user: Any = Depends(get_current_user)):
    _gate()
    row = _get_row_or_404(slug, user=user)
    _authorize(user, row)
    try:
        await run_in_threadpool(views_service.require_agent_ready, row)
        return await run_in_threadpool(views_service.list_views, row)
    except ViewsError as exc:
        raise _views_error(exc) from exc
    except views_service.ViewAccessError as exc:
        raise _access_error(exc) from exc


@router.post("/{slug}/views/{view}/read", dependencies=[Depends(reject_keboola_header_credential)])
@_rate_limiter.limit("60/minute")
async def read_data_app_view(
    request: Request,
    slug: str,
    view: str,
    payload: _ReadViewBody,
    user: Any = Depends(get_current_user),
):
    _gate()
    row = _get_row_or_404(slug, user=user)
    _authorize(user, row)
    try:
        await run_in_threadpool(views_service.require_agent_ready, row)
        result, identity = await run_in_threadpool(views_service.run_view, row, view, payload.parameters, user)
    except ViewsError as exc:
        raise _views_error(exc) from exc
    except views_service.ViewAccessError as exc:
        raise _access_error(exc) from exc
    client_kind = client_kind_from_user(user)
    log_safe(
        user_id=identity.user_id,
        action="data_app.agent_view_read",
        resource=f"data_app:{slug}",
        params={
            "view": view,
            "agent_id": _agent_id(user),
            "acting_as": identity.kind,
            "acting_user_id": identity.user_id,
            "data_identity": data_identity_of(row),
            "surface": client_kind,
            "row_count": result["row_count"],
            "truncated": result["truncated"],
        },
        result="success",
        client_kind=client_kind,
    )
    return result


class _AgentAccessBody(BaseModel):
    enabled: bool


def _authorize_manage(user: Any, row: dict) -> dict:
    if not isinstance(user, dict):
        raise HTTPException(status_code=403, detail="forbidden")
    if data_app_role(user["id"], row) not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="forbidden")
    return user


@router.get("/{slug}/agent-access")
async def get_data_app_agent_access(slug: str, user: Any = Depends(get_current_user)):
    _gate()
    row = _get_row_or_404(slug, user=user)
    _authorize(user, row)

    def _load() -> dict:
        return views_service.public_state(views_service.agent_access_state(row))

    return await run_in_threadpool(_load)


@router.put("/{slug}/agent-access")
async def set_data_app_agent_access(slug: str, payload: _AgentAccessBody, user: Any = Depends(get_current_user)):
    _gate()
    row = _get_row_or_404(slug, user=user)
    actor = _authorize_manage(user, row)
    state = await run_in_threadpool(views_service.set_agent_access, row, payload.enabled, actor["id"])
    client_kind = client_kind_from_user(user)
    log_safe(
        user_id=actor["id"],
        action="data_app.agent_access_set",
        resource=f"data_app:{slug}",
        params={"enabled": payload.enabled, "status": state["status"], "surface": client_kind},
        result="success",
        client_kind=client_kind,
    )
    return state


@router.post("/{slug}/agent-access/sync")
async def sync_data_app_agent_access(slug: str, user: Any = Depends(get_current_user)):
    _gate()
    row = _get_row_or_404(slug, user=user)
    actor = _authorize_manage(user, row)
    state, ok = await run_in_threadpool(views_service.sync_agent_access, row, actor["id"])
    client_kind = client_kind_from_user(user)
    log_safe(
        user_id=actor["id"],
        action="data_app.agent_access_synced",
        resource=f"data_app:{slug}",
        params={
            "status": state["status"],
            "problem_count": len(state["problems"]),
            "view_count": len(state["views"]),
            "metric_count": len(state["metrics"]),
            "chart_count": len(state["charts"]),
            "surface": client_kind,
        },
        result="success" if ok else "failure",
        client_kind=client_kind,
    )
    if not ok:
        raise HTTPException(
            status_code=422, detail={"error": "agent_access_manifest_invalid", "problems": state["problems"]}
        )
    return state

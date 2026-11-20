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
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from app.api.data_apps import _get_row_or_404
from app.auth.data_app_viewer import data_app_role
from app.auth.dependencies import get_current_user, reject_keboola_header_credential, require_person_credential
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


class AgentAccessStateOut(BaseModel):
    model_config = ConfigDict(extra="allow")

    app: str
    enabled: bool
    status: str
    problems: list[Any] = Field(default_factory=list)
    synced_at: str | None = None
    about: str = ""
    metrics: list[dict[str, Any]] = Field(default_factory=list)
    charts: list[dict[str, Any]] = Field(default_factory=list)
    views: list[dict[str, Any]] = Field(default_factory=list)
    tabs: list[dict[str, Any]] = Field(default_factory=list)
    untrusted_data: bool = True
    notice: str | None = None


class ViewsListOut(BaseModel):
    model_config = ConfigDict(extra="allow")

    app: str
    declared: bool
    views: list[dict[str, Any]] = Field(default_factory=list)
    tabs: list[dict[str, Any]] = Field(default_factory=list)
    untrusted_data: bool = True
    notice: str | None = None


class ViewReadOut(BaseModel):
    model_config = ConfigDict(extra="allow")

    app: str
    view: str
    acting_as: dict[str, Any]
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    truncated: bool
    untrusted_data: bool = True
    notice: str | None = None


def _gate() -> None:
    if not views_service.switch_enabled():
        raise HTTPException(status_code=404, detail="agent_data_app_access_disabled")


def _refuse_restricted_principal(user: Any) -> None:
    if isinstance(user, PRINCIPAL_TYPES) and not isinstance(user, AgentPrincipal):
        raise HTTPException(status_code=403, detail="forbidden")


def _authorize(user: Any, row: dict) -> None:
    try:
        allowed = views_service.caller_can_reach_app(user, row)
    except views_service.ViewAccessError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    if not allowed:
        raise HTTPException(status_code=404, detail="data_app_not_found")


_UNPROCESSABLE_CODES = frozenset(
    {
        "about_invalid",
        "chart_duplicate",
        "chart_invalid",
        "chart_metric_unknown",
        "chart_tab_unknown",
        "invalid_parameter",
        "metric_duplicate",
        "metric_invalid",
        "metric_tab_unknown",
        "metric_view_unknown",
        "missing_parameter",
        "tab_duplicate",
        "tab_invalid",
        "unknown_parameter",
        "view_description_invalid",
        "view_name_duplicate",
        "view_name_invalid",
        "view_parameter_duplicate",
        "view_parameter_invalid",
        "view_parameter_unused",
        "view_parameters_invalid",
        "view_row_limit_invalid",
        "view_source_invalid",
        "view_sql_invalid",
        "view_sql_not_a_select",
        "view_sql_placeholder_unsupported",
        "view_sql_undeclared_parameter",
        "view_table_invalid",
        "view_table_with_parameters",
        "view_tab_unknown",
        "views_file_invalid_json",
        "views_file_invalid_shape",
        "views_file_too_large",
        "views_file_too_many_charts",
        "views_file_too_many_metrics",
        "views_file_too_many_tabs",
        "views_file_too_many_views",
    }
)

_VIEWS_ERROR_STATUS: dict[str, int] = {
    **{code: 422 for code in _UNPROCESSABLE_CODES},
    "views_file_unreadable": 502,
}


def _views_error(exc: ViewsError) -> HTTPException:
    status = _VIEWS_ERROR_STATUS.get(exc.code, 500)
    return HTTPException(status_code=status, detail={"error": exc.code, **exc.detail})


def _access_error(exc: views_service.ViewAccessError) -> HTTPException:
    detail: Any = {"error": exc.code, **exc.detail} if exc.detail else exc.code
    return HTTPException(status_code=exc.status, detail=detail)


def _agent_id(user: Any) -> str | None:
    return user.agent_id if isinstance(user, AgentPrincipal) else None


@router.get("/{slug}/views", response_model=ViewsListOut)
async def list_data_app_views(slug: str, user: Any = Depends(get_current_user)):
    _gate()
    _refuse_restricted_principal(user)
    row = _get_row_or_404(slug, user=user)
    _authorize(user, row)
    try:
        declaration = await run_in_threadpool(views_service.require_agent_ready, row)
        return await run_in_threadpool(views_service.list_views, row, declaration)
    except ViewsError as exc:
        raise _views_error(exc) from exc
    except views_service.ViewAccessError as exc:
        raise _access_error(exc) from exc


@router.post(
    "/{slug}/views/{view}/read",
    response_model=ViewReadOut,
    dependencies=[Depends(reject_keboola_header_credential)],
)
@_rate_limiter.limit("60/minute")
async def read_data_app_view(
    request: Request,
    slug: str,
    view: str,
    payload: _ReadViewBody,
    user: Any = Depends(get_current_user),
):
    _gate()
    _refuse_restricted_principal(user)
    row = _get_row_or_404(slug, user=user)
    _authorize(user, row)
    client_kind = client_kind_from_user(user)
    caller_user_id = views_service.caller_person_id(user)
    try:
        declaration = await run_in_threadpool(views_service.require_agent_ready, row)
        result, identity = await run_in_threadpool(
            views_service.run_view, row, view, payload.parameters, user, declaration=declaration
        )
    except ViewsError as exc:
        raise _views_error(exc) from exc
    except views_service.ViewAccessError as exc:
        if exc.status in (403, 409):
            log_safe(
                user_id=caller_user_id,
                action="data_app.agent_view_read",
                resource=f"data_app:{slug}",
                params={
                    "view": view,
                    "agent_id": _agent_id(user),
                    "caller_user_id": caller_user_id,
                    "data_identity": data_identity_of(row),
                    "surface": client_kind,
                    "refusal": exc.code,
                },
                result="denied",
                client_kind=client_kind,
            )
        raise _access_error(exc) from exc
    log_safe(
        user_id=identity.user_id,
        action="data_app.agent_view_read",
        resource=f"data_app:{slug}",
        params={
            "view": view,
            "agent_id": _agent_id(user),
            "caller_user_id": caller_user_id,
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


def _authorize_manage(user: dict, row: dict) -> dict:
    _authorize(user, row)
    if data_app_role(user["id"], row) not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="forbidden")
    return user


def _caller_manages(user: Any, row: dict) -> bool:
    return isinstance(user, dict) and data_app_role(user["id"], row) in ("owner", "admin")


@router.get("/{slug}/agent-access", response_model=AgentAccessStateOut)
async def get_data_app_agent_access(slug: str, user: Any = Depends(get_current_user)):
    _gate()
    _refuse_restricted_principal(user)
    row = _get_row_or_404(slug, user=user)
    _authorize(user, row)
    manages = _caller_manages(user, row)

    def _load() -> dict:
        state = views_service.public_state(views_service.agent_access_state(row))
        if manages or state["status"] == "ready":
            return {**state, "untrusted_data": True, "notice": views_service.UNTRUSTED_NOTICE}
        return {
            "app": state["app"],
            "enabled": state["enabled"],
            "status": state["status"],
            "problems": [],
            "synced_at": None,
            "about": "",
            "metrics": [],
            "charts": [],
            "views": [],
            "tabs": [],
            "untrusted_data": True,
            "notice": views_service.UNTRUSTED_NOTICE,
        }

    return await run_in_threadpool(_load)


@router.put(
    "/{slug}/agent-access",
    response_model=AgentAccessStateOut,
    dependencies=[Depends(reject_keboola_header_credential)],
)
async def set_data_app_agent_access(
    slug: str, payload: _AgentAccessBody, user: dict = Depends(require_person_credential)
):
    _gate()
    row = _get_row_or_404(slug, user=user)
    actor = _authorize_manage(user, row)
    try:
        state = await run_in_threadpool(views_service.set_agent_access, row, payload.enabled, actor["id"])
    except views_service.ViewAccessError as exc:
        raise _access_error(exc) from exc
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


@router.post(
    "/{slug}/agent-access/sync",
    response_model=AgentAccessStateOut,
    dependencies=[Depends(reject_keboola_header_credential)],
)
async def sync_data_app_agent_access(slug: str, user: dict = Depends(require_person_credential)):
    _gate()
    row = _get_row_or_404(slug, user=user)
    actor = _authorize_manage(user, row)
    try:
        state, ok = await run_in_threadpool(views_service.sync_agent_access, row, actor["id"])
    except views_service.ViewAccessError as exc:
        raise _access_error(exc) from exc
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

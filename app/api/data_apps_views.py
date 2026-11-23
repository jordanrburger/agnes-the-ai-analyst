from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from app.api.data_apps import _feature_gate, _get_row_or_404
from app.auth.data_app_viewer import can_manage_data_app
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


class _CallActionBody(BaseModel):
    parameters: dict[str, Any] = Field(default_factory=dict)


class ActionResultOut(BaseModel):
    model_config = ConfigDict(extra="allow")

    app: str
    action: str
    acting_as: dict[str, Any]
    status_code: int
    ok: bool
    body: Any = None
    truncated: bool
    untrusted_data: bool = True
    notice: str | None = None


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
    actions: list[dict[str, Any]] = Field(default_factory=list)
    allowed_agents: list[dict[str, Any]] | None = Field(
        default=None,
        description="The agents allowed to read the app, for its owner and admins; null means every agent, and is also what everyone else sees.",
    )
    handoffs_approved: bool | None = Field(
        default=None,
        description="Whether the agents in `allowed_agents` may hand questions to each other without a further approval, for its owner and admins.",
    )
    untrusted_data: bool = True
    notice: str | None = None


class ViewsListOut(BaseModel):
    model_config = ConfigDict(extra="allow")

    app: str
    declared: bool
    views: list[dict[str, Any]] = Field(default_factory=list)
    tabs: list[dict[str, Any]] = Field(default_factory=list)
    actions: list[dict[str, Any]] = Field(default_factory=list)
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
    _feature_gate()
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
        "action_invalid",
        "action_name_invalid",
        "action_description_invalid",
        "action_method_invalid",
        "action_path_invalid",
        "action_parameters_invalid",
        "action_parameter_duplicate",
        "action_path_undeclared_parameter",
        "action_path_parameter_invalid",
        "action_tab_unknown",
        "action_name_duplicate",
        "identity_headers_invalid",
        "identity_header_name_invalid",
        "identity_header_value_invalid",
        "identity_headers_missing",
        "views_file_too_many_actions",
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


_RUN_SURFACES = {"schedule": "cron", "webhook": "trigger", "trigger": "trigger", "handoff": "handoff"}


def _surface(user: Any, client_kind: str) -> str:
    session_id = user.session_id if isinstance(user, AgentPrincipal) else None
    if not session_id:
        return client_kind
    try:
        from src.repositories import agent_runs_repo

        repo = agent_runs_repo()
        run_id = repo.live_run_id_for_session(session_id)
        run = repo.get(run_id) if run_id else None
    except Exception:
        return client_kind
    return _RUN_SURFACES.get((run or {}).get("trigger_kind"), client_kind)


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
    surface = await run_in_threadpool(_surface, user, client_kind)
    caller_user_id = views_service.caller_person_id(user)
    try:
        declaration = await run_in_threadpool(views_service.require_agent_ready, row)
        result, identity = await run_in_threadpool(
            views_service.run_view, row, view, payload.parameters, user, declaration=declaration
        )
    except ViewsError as exc:
        raise _views_error(exc) from exc
    except HTTPException as exc:
        if exc.status_code == 403:
            log_safe(
                user_id=caller_user_id,
                action="data_app.agent_view_read",
                resource=f"data_app:{slug}",
                params={
                    "view": view,
                    "agent_id": _agent_id(user),
                    "surface": surface,
                    "refusal": "forbidden",
                },
                result="denied",
                client_kind=client_kind,
            )
            raise HTTPException(status_code=403, detail="forbidden") from exc
        raise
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
                    "surface": surface,
                    "refusal": exc.code,
                },
                result="denied",
                client_kind=client_kind,
            )
        raise _access_error(exc) from exc
    log_safe(
        user_id=caller_user_id or identity.user_id,
        action="data_app.agent_view_read",
        resource=f"data_app:{slug}",
        params={
            "view": view,
            "agent_id": _agent_id(user),
            "caller_user_id": caller_user_id,
            "acting_as": identity.kind,
            "acting_user_id": identity.user_id,
            "data_identity": data_identity_of(row),
            "surface": surface,
            "row_count": result["row_count"],
            "truncated": result["truncated"],
        },
        result="success",
        client_kind=client_kind,
    )
    return result


def _settle_woken_app(slug: str, user: Any) -> tuple[str, bool]:
    from app.api.data_apps import release_op_lease, settle_readiness, try_acquire_op_lease

    acquired, holder = try_acquire_op_lease(slug)
    if not acquired:
        return "deploying", False
    try:
        return settle_readiness(_get_row_or_404(slug, user=user))
    finally:
        release_op_lease(slug, holder)


@router.post(
    "/{slug}/actions/{action}/call",
    response_model=ActionResultOut,
    dependencies=[Depends(reject_keboola_header_credential)],
)
@_rate_limiter.limit("30/minute")
async def call_data_app_action(
    request: Request,
    slug: str,
    action: str,
    payload: _CallActionBody,
    user: Any = Depends(get_current_user),
):
    _gate()
    _refuse_restricted_principal(user)
    row = _get_row_or_404(slug, user=user)
    _authorize(user, row)
    client_kind = client_kind_from_user(user)
    surface = await run_in_threadpool(_surface, user, client_kind)
    caller_user_id = views_service.caller_person_id(user)
    base_params = {
        "action": action,
        "agent_id": _agent_id(user),
        "caller_user_id": caller_user_id,
        "surface": surface,
    }
    try:
        declaration = await run_in_threadpool(views_service.require_agent_ready, row)
        try:
            result, identity = await run_in_threadpool(
                lambda: views_service.run_action(row, action, payload.parameters, user, declaration=declaration)
            )
        except views_service.ViewAccessError as exc:
            if exc.code != "app_not_running" or exc.detail.get("state") not in ("sleeping", "deploying"):
                raise
            if exc.detail.get("state") == "sleeping":
                from app.api.data_apps_proxy import _trigger_wake

                await _trigger_wake(row)
            state, ready = await run_in_threadpool(_settle_woken_app, slug, user)
            if not (ready and state == "running"):
                await run_in_threadpool(
                    lambda: log_safe(
                        user_id=caller_user_id,
                        action="data_app.agent_action_call",
                        resource=f"data_app:{slug}",
                        params={**base_params, "refusal": "app_waking"},
                        result="denied",
                        client_kind=client_kind,
                    )
                )
                raise HTTPException(
                    status_code=409,
                    detail={
                        "error": "app_waking",
                        "message": "The app was asleep and is starting. Call the action again in about 30 seconds.",
                    },
                    headers={"Retry-After": "30"},
                ) from exc
            row = await run_in_threadpool(_get_row_or_404, slug, user=user)
            await run_in_threadpool(_authorize, user, row)
            declaration = await run_in_threadpool(views_service.require_agent_ready, row)
            result, identity = await run_in_threadpool(
                lambda: views_service.run_action(row, action, payload.parameters, user, declaration=declaration)
            )
    except ViewsError as exc:
        raise _views_error(exc) from exc
    except views_service.ViewAccessError as exc:
        if exc.status in (403, 409, 502):
            log_safe(
                user_id=caller_user_id,
                action="data_app.agent_action_call",
                resource=f"data_app:{slug}",
                params={**base_params, "refusal": exc.code},
                result="denied" if exc.status != 502 else "failure",
                client_kind=client_kind,
            )
        raise _access_error(exc) from exc
    log_safe(
        user_id=caller_user_id or identity.user_id,
        action="data_app.agent_action_call",
        resource=f"data_app:{slug}",
        params={
            **base_params,
            "acting_as": identity.kind,
            "acting_user_id": identity.user_id,
            "data_identity": data_identity_of(row),
            "status_code": result["status_code"],
        },
        result="success" if result["ok"] else "failure",
        client_kind=client_kind,
    )
    return result


class _AgentAccessBody(BaseModel):
    enabled: bool | None = None
    allowed_agents: list[str] | None = Field(
        default=None,
        description="Agent ids allowed to read the app; null lets every agent read it. Omit to leave it unchanged.",
    )
    handoffs_approved: bool | None = Field(
        default=None,
        description="Let the agents in `allowed_agents` hand questions to each other without a further approval. "
        "Needs a list of agents; omit to leave it unchanged.",
    )


def _authorize_manage(user: dict, row: dict) -> dict:
    _authorize(user, row)
    if not can_manage_data_app(user["id"], row):
        raise HTTPException(status_code=403, detail="forbidden")
    return user


def _caller_manages(user: Any, row: dict) -> bool:
    return isinstance(user, dict) and can_manage_data_app(user["id"], row)


@router.get("/{slug}/agent-access", response_model=AgentAccessStateOut)
async def get_data_app_agent_access(slug: str, user: Any = Depends(get_current_user)):
    _gate()
    _refuse_restricted_principal(user)
    row = _get_row_or_404(slug, user=user)
    _authorize(user, row)
    manages = _caller_manages(user, row)

    def _load() -> dict:
        state = views_service.public_state(views_service.agent_access_state(row))
        if manages:
            return {**state, "untrusted_data": True, "notice": views_service.UNTRUSTED_NOTICE}
        if state["status"] == "ready":
            return {
                **state,
                "allowed_agents": None,
                "handoffs_approved": None,
                "untrusted_data": True,
                "notice": views_service.UNTRUSTED_NOTICE,
            }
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
    response_model_exclude_unset=True,
    dependencies=[Depends(reject_keboola_header_credential)],
)
async def set_data_app_agent_access(
    slug: str, payload: _AgentAccessBody, user: dict = Depends(require_person_credential)
):
    _gate()
    row = _get_row_or_404(slug, user=user)
    actor = _authorize_manage(user, row)
    agents_given = "allowed_agents" in payload.model_fields_set
    if payload.enabled is None and not agents_given and payload.handoffs_approved is None:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "nothing_to_change",
                "message": "Send `enabled`, `allowed_agents`, `handoffs_approved` or a combination.",
            },
        )
    agents = payload.allowed_agents if agents_given else views_service.UNSET
    try:
        state = await run_in_threadpool(
            lambda: views_service.set_agent_access(
                row, payload.enabled, actor["id"], agents=agents, handoffs_approved=payload.handoffs_approved
            )
        )
    except views_service.ViewAccessError as exc:
        raise _access_error(exc) from exc
    client_kind = client_kind_from_user(user)
    allowed = state.get("allowed_agents")
    log_safe(
        user_id=actor["id"],
        action="data_app.agent_access_set",
        resource=f"data_app:{slug}",
        params={
            "enabled": payload.enabled,
            "status": state["status"],
            "agents": None if allowed is None else len(allowed),
            "handoffs_approved": state.get("handoffs_approved"),
            "surface": _surface(user, client_kind),
        },
        result="success",
        client_kind=client_kind,
    )
    return state


@router.post(
    "/{slug}/agent-access/sync",
    response_model=AgentAccessStateOut,
    response_model_exclude_unset=True,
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
            "surface": _surface(user, client_kind),
        },
        result="success" if ok else "failure",
        client_kind=client_kind,
    )
    if not ok:
        raise HTTPException(
            status_code=422, detail={"error": "agent_access_manifest_invalid", "problems": state["problems"]}
        )
    return state

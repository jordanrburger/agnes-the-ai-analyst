from __future__ import annotations

import logging
from datetime import datetime
from itertools import batched
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from app.api.artifacts import _actor, _list_filters, _require_reader_data_parity, _service, _translate
from app.api.artifacts_models import ArtifactQueryResult
from app.artifacts import access as pub_access
from app.artifacts.access import human_id
from app.auth.dependencies import get_current_user, require_person_credential
from src.artifacts.data_reads import read_once_per_request
from src.artifacts.errors import ArtifactError
from src.audit_helpers import log_safe
from src.models.home_pins import HOME_PIN_LIMIT
from src.repositories import artifacts_repo, home_pins_repo
from src.repositories.home_pins_pg import HomePinLimitReached

CANDIDATE_LIMIT = 200
CHAT_PIN_QUERY = "value"
CHAT_PIN_ARTIFACT_LIMIT = 20
FROM_QUERY_PER_MINUTE = 10
logger = logging.getLogger(__name__)

UnavailableReason = Literal[
    "removed", "no_access", "query_gone", "no_live_data", "held", "usage_off", "metrics_off", "metric_gone", "app_off"
]
PinKind = Literal["artifact", "usage", "metric", "app"]
UsageScope = Literal["personal", "instance"]


def _require_home_dashboard(request: Request, user: Any = Depends(get_current_user)) -> None:
    from app.instance_config import get_home_dashboard_enabled

    if not get_home_dashboard_enabled(request):
        raise HTTPException(status_code=404, detail={"error": "not_found"})


router = APIRouter(
    prefix="/api/me/home",
    tags=["me-home"],
    dependencies=[
        Depends(_require_home_dashboard),
        Depends(pub_access.require_artifacts_enabled),
        Depends(require_person_credential),
    ],
)


class HomePin(BaseModel):
    id: str
    artifact_id: str
    query_name: str
    position: int
    kind: PinKind = "artifact"
    usage_scope: UsageScope | None = Field(
        default=None, description="For a usage number: whether it counts only the caller or the whole instance."
    )
    artifact_title: str | None = None
    query_description: str | None = None
    available: bool
    unavailable_reason: UnavailableReason | None = None
    last_value: ArtifactQueryResult | None = Field(
        default=None,
        description="The query's last stored result as this caller may read it, only with `with_values`; never runs the query.",
    )


class HomePinList(BaseModel):
    pins: list[HomePin]
    limit: int = HOME_PIN_LIMIT


class HomePinCreate(BaseModel):
    artifact_id: str = Field(min_length=1, max_length=200)
    query_name: str = Field(min_length=1, max_length=200)


class HomePinUsage(BaseModel):
    key: str = Field(min_length=1, max_length=200, description="A usage number's key from `tile-candidates`.")


class HomePinMetric(BaseModel):
    metric_id: str = Field(min_length=1, max_length=500, description="A metric's id from `tile-candidates`.")


class HomePinApp(BaseModel):
    app: str = Field(min_length=1, max_length=200, description="A hosted app's slug from `tile-candidates`.")
    metric: str = Field(min_length=1, max_length=200, description="A metric the app declares, from `tile-candidates`.")


class HomePinFromQuery(BaseModel):
    sql: str = Field(min_length=1, max_length=20_000, description="The read-only statement the chat answer ran.")
    title: str | None = Field(default=None, max_length=500, description="The tile's name; defaults to a generic one.")


class HomePinOrder(BaseModel):
    ids: list[str] = Field(max_length=HOME_PIN_LIMIT)


class TileCandidate(BaseModel):
    artifact_id: str
    artifact_title: str | None = None
    query_name: str
    description: str | None = None
    data_mode: Literal["shared", "viewer"]
    pinned: bool
    artifact_updated_at: datetime | None = None


class UsageCandidate(BaseModel):
    key: str
    label: str
    description: str
    scope: UsageScope
    period_days: int
    pinned: bool


class MetricCandidate(BaseModel):
    metric_id: str
    label: str
    description: str
    category: str | None = None
    unit: str | None = None
    pinned: bool


class AppCandidate(BaseModel):
    app: str
    app_name: str
    metric: str
    label: str
    description: str
    unit: str | None = None
    history: bool = False
    pinned: bool
    last_value: ArtifactQueryResult | None = Field(
        default=None,
        description="For a number already on Home: its last stored result, never a fresh read of the app.",
    )


class TileCandidateList(BaseModel):
    candidates: list[TileCandidate]
    usage: list[UsageCandidate] = Field(
        default_factory=list,
        description="Counted usage numbers the caller may pin; empty while Home is off.",
    )
    metrics: list[MetricCandidate] = Field(
        default_factory=list,
        description=(
            "Semantic-layer metrics the caller may read and pin; empty while the "
            "`home_semantic_metric_numbers` switch is off."
        ),
    )
    apps: list[AppCandidate] = Field(
        default_factory=list,
        description=(
            "Numbers hosted apps declare as metrics that the caller may read and pin; empty while the "
            "`agent_data_app_access` switch is off."
        ),
    )


def _repo() -> Any:
    return home_pins_repo()


def _live() -> Any:
    from src.artifacts.ledger_access import attribute
    from src.artifacts.live_data import live_data_service

    return attribute(live_data_service(), "home_pins")


def _head_queries(pub: dict, live: Any = None) -> dict[str, str | None]:
    try:
        manifest = (live or _live()).manifest(pub)
    except ArtifactError:
        return {}
    return {q.name: q.description for q in manifest.queries}


def _usage_view(user: Any, base: dict) -> HomePin:
    from app.services import home_usage_numbers as usage

    number = usage.find(base["query_name"])
    if number is None:
        return HomePin(**base, kind="usage", available=False, unavailable_reason="removed")
    info: dict[str, Any] = {"kind": "usage", "usage_scope": number.scope, "artifact_title": usage.USAGE_SOURCE}
    info["query_description"] = number.label
    if not usage.enabled():
        return HomePin(**base, **info, available=False, unavailable_reason="usage_off")
    if not usage.may_see(user, number):
        return HomePin(**base, **info, available=False, unavailable_reason="no_access")
    return HomePin(**base, **info, available=True)


def _metric_view(user: Any, base: dict) -> HomePin:
    from app.services import home_metric_numbers as metrics

    metric = metrics.find(base["query_name"])
    if metric is None:
        return HomePin(**base, kind="metric", available=False, unavailable_reason="metric_gone")
    info: dict[str, Any] = {
        "kind": "metric",
        "artifact_title": metrics.SOURCE,
        "query_description": metrics.label(metric),
    }
    if not metrics.enabled():
        return HomePin(**base, **info, available=False, unavailable_reason="metrics_off")
    if not metrics.may_read(user, metric):
        return HomePin(**base, **info, available=False, unavailable_reason="no_access")
    return HomePin(**base, **info, available=True)


def _app_view(user: Any, base: dict) -> HomePin:
    from app.services import home_app_numbers as apps

    info: dict[str, Any] = {"kind": "app", "artifact_title": apps.SOURCE}
    try:
        resolved = apps.resolve(user, base["artifact_id"], base["query_name"], pin_id=base["id"])
    except apps.AppNumberUnavailable as exc:
        return HomePin(**base, **info, available=False, unavailable_reason=exc.reason)
    info["artifact_title"] = apps.app_name(resolved.row)
    info["query_description"] = resolved.metric.label
    return HomePin(**base, **info, available=True)


def _view(user: Any, row: dict) -> HomePin:
    base = {
        "id": row["id"],
        "artifact_id": row["artifact_id"],
        "query_name": row["query_name"],
        "position": row["position"],
    }
    if row.get("kind") == "usage":
        return _usage_view(user, base)
    if row.get("kind") == "metric":
        return _metric_view(user, base)
    if row.get("kind") == "app":
        return _app_view(user, base)
    pub = artifacts_repo().get(row["artifact_id"])
    if pub is None or pub.get("status") == "trashed":
        return HomePin(**base, available=False, unavailable_reason="removed")
    level = pub_access.effective_level(user, pub)
    if level is None:
        return HomePin(**base, available=False, unavailable_reason="no_access")
    from src.artifacts.code_review import as_seen_at

    pub = as_seen_at(pub, level)
    title = pub.get("title")
    if (pub.get("data_mode") or "none") not in ("shared", "viewer"):
        return HomePin(**base, artifact_title=title, available=False, unavailable_reason="no_live_data")
    queries = _head_queries(pub)
    if row["query_name"] not in queries:
        return HomePin(**base, artifact_title=title, available=False, unavailable_reason="query_gone")
    if pub.get("data_mode") == "viewer" and _held(pub):
        return HomePin(**base, artifact_title=title, available=False, unavailable_reason="held")
    return HomePin(**base, artifact_title=title, query_description=queries[row["query_name"]], available=True)


def _held(pub: dict) -> bool:
    from src.artifacts.code_review import viewer_hold

    return viewer_hold(pub, pub.get("head_version"), schedule=False) is not None


def _pin_list(user: Any, rows: list[dict]) -> HomePinList:
    return HomePinList(pins=[_view(user, row) for row in rows])


def _usage_value(user: Any, key: str) -> ArtifactQueryResult | None:
    from app.services import home_usage_numbers as usage

    number = usage.find(key)
    if number is None or not usage.enabled() or not usage.may_see(user, number):
        return None
    if number.scope == "instance":
        from app.api.activity import audit_filtered_read

        audit_filtered_read(user, "home.usage.read", {"key": key})
    return ArtifactQueryResult.model_validate(usage.value(number, human_id(user)))


def _app_value(user: Any, pin: Any, *, run: bool, force: bool = False) -> ArtifactQueryResult | None:
    row = next((p for p in _repo().list_for_user(human_id(user)) if p["id"] == pin.id), None)
    if row is None:
        return None
    return _app_row_value(user, row, run=run, force=force)


def _app_row_value(user: Any, row: dict, *, run: bool, force: bool = False) -> ArtifactQueryResult | None:
    from app.services import home_app_numbers as apps

    try:
        resolved = apps.resolve(user, row["artifact_id"], row["query_name"], pin_id=row["id"])
    except apps.AppNumberUnavailable:
        return None
    reading = apps.current(user, row, resolved, force=force, run=run)
    if reading.value is None and not run:
        return None
    return ArtifactQueryResult.model_validate(apps.result(resolved, reading))


def _last_value(user: Any, pin: HomePin, request: Request) -> ArtifactQueryResult | None:
    from app.artifacts.reader_auth import browser_reader
    from src.artifacts.agent_access import LEGACY_SNAPSHOT, read_query

    if pin.kind == "usage":
        return _usage_value(user, pin.query_name)
    if pin.kind == "metric":
        return None
    if pin.kind == "app":
        return _app_value(user, pin, run=False)

    pub = artifacts_repo().get(pin.artifact_id)
    if pub is None:
        return None
    level = pub_access.agent_read_level(user, pub, pub["id"])
    if level is None:
        return None
    try:
        _require_reader_data_parity(user, pub)
        result = read_query(
            pub,
            pin.query_name,
            level=level,
            viewer=user,
            policy=LEGACY_SNAPSHOT,
            schedule_review=False,
            http_request=request,
            compute=False,
            reader=browser_reader(request, user),
        )
    except (ArtifactError, HTTPException):
        return None
    return ArtifactQueryResult.model_validate(result)


@router.get("/pins", response_model=HomePinList)
@read_once_per_request
def list_pins(
    request: Request,
    with_values: bool = Query(False, description="Also return each available pin's last stored result."),
    user: Any = Depends(get_current_user),
    svc: Any = Depends(_service),
) -> HomePinList:
    out = _pin_list(user, _repo().list_for_user(human_id(user)))
    if with_values:
        for pin in out.pins:
            if pin.available:
                pin.last_value = _last_value(user, pin, request)
    return out


def add_home_pin(
    source: dict,
    user: Any,
    request: Request | None = None,
    svc: Any = None,
    *,
    allow_monitoring_credential: bool = False,
) -> tuple[dict, bool]:
    from app.auth.session_principal import PRINCIPAL_TYPES
    from src.service_accounts import is_person

    if isinstance(user, PRINCIPAL_TYPES) or not is_person(user):
        raise HTTPException(status_code=403, detail={"error": "person_credential_required"})
    if allow_monitoring_credential:
        from src.monitoring.credentials import require_monitoring_credential

        require_monitoring_credential(request, user)
    elif request is not None:
        require_person_credential(request, user)
    uid = human_id(user)
    kind = source.get("kind")
    if kind == "metric":
        from app.services import home_metric_numbers as metrics

        metric = metrics.find(source["metric_id"])
        if not metrics.enabled() or metric is None or not metrics.may_read(user, metric):
            raise HTTPException(status_code=404, detail={"error": "metric_not_found"})
        existing = next(
            (p for p in _repo().list_for_user(uid) if p.get("kind") == "metric" and p["query_name"] == metric["id"]),
            None,
        )
        if existing is not None:
            return existing, False
        current = metrics.value(user, uid, metric, request)
        if current["error"]:
            raise HTTPException(status_code=422, detail={"error": "metric_not_a_number", "message": current["error"]})
        artifact_id, query_name = "", metric["id"]
        resource, params = f"metric:{metric['id']}", {"metric_id": metric["id"]}
    elif kind == "app":
        from app.services import home_app_numbers as apps

        try:
            app_resolved = apps.resolve(user, source["app"], source["metric"])
        except apps.AppNumberUnavailable:
            raise HTTPException(status_code=404, detail={"error": "app_number_not_found"}) from None
        artifact_id, query_name = app_resolved.row["slug"], app_resolved.metric.name
        resource, params = f"data_app:{artifact_id}", {"app": artifact_id, "metric": query_name}
    elif kind == "usage":
        from app.services import home_usage_numbers as usage

        number = usage.find(source["key"])
        if not usage.enabled() or number is None or not usage.may_see(user, number):
            raise HTTPException(status_code=404, detail={"error": "usage_number_not_found"})
        artifact_id, query_name = "", number.key
        resource, params = f"usage:{number.key}", {"usage_key": number.key}
    elif kind == "artifact":
        from src.artifacts.code_review import as_seen_at

        pub = artifacts_repo().get(source["artifact_id"])
        if pub is not None and pub.get("status") == "trashed":
            pub = _restore_chat_pin(svc if svc is not None else _service(), user, pub)
        level = pub_access.effective_level(user, pub) if pub is not None and pub.get("status") != "trashed" else None
        if pub is None or level is None:
            raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})
        if (pub.get("data_mode") or "none") not in ("shared", "viewer"):
            raise HTTPException(status_code=400, detail={"error": "no_live_data"})
        if source["query_name"] not in _head_queries(as_seen_at(pub, level)):
            raise HTTPException(status_code=400, detail={"error": "unknown_query"})
        artifact_id, query_name = pub["id"], source["query_name"]
        resource, params = f"artifact:{pub['id']}", {"query_name": query_name}
    else:
        raise HTTPException(status_code=422, detail={"error": "invalid_pin_source"})
    try:
        row, created = _repo().add(uid, artifact_id, query_name, limit=HOME_PIN_LIMIT, kind=kind)
    except HomePinLimitReached:
        raise HTTPException(
            status_code=409, detail={"error": "pin_limit", "message": f"at most {HOME_PIN_LIMIT} pins"}
        ) from None
    if kind == "app":
        apps.bind(row["id"], app_resolved)
    if created:
        log_safe(
            user_id=uid,
            action="home.pin.add",
            resource=resource,
            params={"pin_id": row["id"], **params},
        )
        record_pin_change(user, row, "added")
    return row, created


def record_pin_change(user: Any, row: dict, change: str) -> None:
    from src.product_events import emit as product_events

    kind = row.get("kind") or "artifact"
    target = row.get("artifact_id") if kind == "artifact" else row.get("query_name")
    product_events.record(
        "home.pin_changed",
        actor=user,
        object_id=str(target) if target else None,
        source_ref=("home_pin", f"{row['id']}:{change}"),
        attrs={"change": change, "kind": kind},
    )


def _sync_monitored_pins(user_id: str) -> None:
    from app.switches import switch_value

    if not switch_value("monitored_indicators"):
        return
    from src.monitoring.home_pins import sync_existing_home_pins
    from src.monitoring.notifications import reconcile_safely

    sync_existing_home_pins(user_id)
    reconcile_safely(user_id=user_id)


@router.post("/pins", response_model=HomePin, status_code=201)
def create_pin(
    body: HomePinCreate,
    request: Request,
    response: Response,
    user: Any = Depends(get_current_user),
    svc: Any = Depends(_service),
) -> HomePin:
    uid = human_id(user)
    row, created = add_home_pin({"kind": "artifact", **body.model_dump()}, user, request, svc)
    if not created:
        response.status_code = 200
    _sync_monitored_pins(uid)
    return _view(user, row)


@router.post("/pins/usage", response_model=HomePin, status_code=201)
def create_usage_pin(
    body: HomePinUsage,
    request: Request,
    response: Response,
    user: Any = Depends(get_current_user),
    svc: Any = Depends(_service),
) -> HomePin:
    """Pin one counted usage number to the caller's Home; no artifact is involved."""
    uid = human_id(user)
    row, created = add_home_pin({"kind": "usage", **body.model_dump()}, user, request, svc)
    if not created:
        response.status_code = 200
    _sync_monitored_pins(uid)
    return _view(user, row)


@router.get("/pins/{pin_id}/value", response_model=ArtifactQueryResult, response_model_exclude_unset=True)
@read_once_per_request
def pin_value(pin_id: str, request: Request, user: Any = Depends(get_current_user)) -> dict:
    """One artifact pin's value as its owner may read it now: the report's shared result, or the owner's own kept
    per-reader result, computed on a first read exactly like a refresh. It never computes a query on every read, so
    loading Home spends none of the owner's daily opens. `404 pin_not_found` for a pin that is not the caller's
    artifact pin, `404 artifact_not_found` when the artifact is gone or no longer readable; otherwise the same
    answers and errors as `GET /api/artifacts/{id}/data/{name}` gives without computing on read."""
    from app.artifacts.reader_auth import browser_reader
    from src.artifacts.agent_access import LEGACY_SNAPSHOT, read_query

    row = next((p for p in _repo().list_for_user(human_id(user)) if p["id"] == pin_id), None)
    if row is None or (row.get("kind") or "artifact") != "artifact":
        raise HTTPException(status_code=404, detail={"error": "pin_not_found"})
    pub = artifacts_repo().get(row["artifact_id"])
    level = None
    if pub is not None and pub.get("status") != "trashed":
        level = pub_access.agent_read_level(user, pub, pub["id"])
    if pub is None or level is None:
        raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})
    try:
        _require_reader_data_parity(user, pub)
        return read_query(
            pub,
            row["query_name"],
            level=level,
            viewer=user,
            policy=LEGACY_SNAPSHOT,
            http_request=request,
            reader=browser_reader(request, user),
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.get(
    "/candidates/{artifact_id}/{name}/value", response_model=ArtifactQueryResult, response_model_exclude_unset=True
)
@read_once_per_request
def candidate_value(artifact_id: str, name: str, request: Request, user: Any = Depends(get_current_user)) -> dict:
    """One query's value for a preview in Add a number, as the caller may read it now: the report's shared result,
    or the caller's own kept per-reader result, computed on a first read exactly like a refresh. It never computes a
    query on every read, so browsing the gallery spends none of the caller's daily opens. `404 artifact_not_found`
    when the artifact is gone or not readable; otherwise the same answers and errors as
    `GET /api/artifacts/{id}/data/{name}` gives without computing on read."""
    from app.artifacts.reader_auth import browser_reader
    from src.artifacts.agent_access import LEGACY_SNAPSHOT, read_query

    pub = artifacts_repo().get(artifact_id)
    level = None
    if pub is not None and pub.get("status") != "trashed":
        level = pub_access.agent_read_level(user, pub, artifact_id)
    if pub is None or level is None:
        raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})
    try:
        _require_reader_data_parity(user, pub)
        return read_query(
            pub,
            name,
            level=level,
            viewer=user,
            policy=LEGACY_SNAPSHOT,
            http_request=request,
            reader=browser_reader(request, user),
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.get("/usage/{key}", response_model=ArtifactQueryResult)
def usage_number(key: str, user: Any = Depends(get_current_user), svc: Any = Depends(_service)) -> ArtifactQueryResult:
    """One counted usage number for the last 30 days, with the 30 days before as `previous` where it applies."""
    result = _usage_value(user, key)
    if result is None:
        raise HTTPException(status_code=404, detail={"error": "usage_number_not_found"})
    return result


@router.post("/pins/metric", response_model=HomePin, status_code=201)
def create_metric_pin(
    body: HomePinMetric,
    request: Request,
    response: Response,
    user: Any = Depends(get_current_user),
    svc: Any = Depends(_service),
) -> HomePin:
    """Pin one semantic-layer metric to the caller's Home; no artifact is involved.

    `422 metric_not_a_number` when the metric's current result is not one number or a series of
    `(period, number)` rows, with the reason in `message`.
    """
    uid = human_id(user)
    row, created = add_home_pin({"kind": "metric", **body.model_dump()}, user, request, svc)
    if not created:
        response.status_code = 200
    _sync_monitored_pins(uid)
    return _view(user, row)


@router.post("/pins/app", response_model=HomePin, status_code=201)
def create_app_pin(
    body: HomePinApp,
    request: Request,
    response: Response,
    user: Any = Depends(get_current_user),
    svc: Any = Depends(_service),
) -> HomePin:
    """Pin one number a hosted app declares as a metric to the caller's Home; no artifact is involved.

    `404 app_number_not_found` for an unknown app or metric, an app the caller cannot open, an app whose agent
    access is off or not synced, a metric that needs input, or the `agent_data_app_access` switch off.
    """
    uid = human_id(user)
    row, created = add_home_pin({"kind": "app", **body.model_dump()}, user, request, svc)
    if not created:
        response.status_code = 200
    _sync_monitored_pins(uid)
    return _view(user, row)


@router.get("/apps/{slug}/numbers/{metric}", response_model=ArtifactQueryResult)
def app_number(
    slug: str,
    metric: str,
    refresh: bool = Query(False, description="Ask the app again now, at most once a minute."),
    user: Any = Depends(get_current_user),
    svc: Any = Depends(_service),
) -> ArtifactQueryResult:
    """A hosted app's number for the caller's Home: the stored value while it is fresh, else read from the app.

    The value is stored per pin, so two people never share one reading, and a read never starts or wakes an
    app. While the app is asleep or down the stored value comes back with `stale: true` and the reason in
    `refusal.kind`; with no stored value `error` carries the reason in words. Needs the number to be pinned
    by the caller.
    """
    from app.api.activity import audit_filtered_read
    from app.services import home_app_numbers as apps

    pin = next(
        (
            p
            for p in _repo().list_for_user(human_id(user))
            if p.get("kind") == "app" and p["artifact_id"] == slug and p["query_name"] == metric
        ),
        None,
    )
    if pin is None:
        raise HTTPException(status_code=404, detail={"error": "app_number_not_found"})
    try:
        resolved = apps.resolve(user, slug, metric, pin_id=pin["id"])
    except apps.AppNumberUnavailable:
        raise HTTPException(status_code=404, detail={"error": "app_number_not_found"}) from None
    reading = apps.current(user, pin, resolved, force=refresh)
    audit_filtered_read(user, "home.app_number.read", {"app": slug, "metric": metric})
    return ArtifactQueryResult.model_validate(apps.result(resolved, reading))


@router.get("/metrics/{metric_id:path}", response_model=ArtifactQueryResult)
def metric_number(
    metric_id: str,
    request: Request,
    user: Any = Depends(get_current_user),
    svc: Any = Depends(_service),
) -> ArtifactQueryResult:
    """A semantic-layer metric's current value, computed from the metric's SQL with the caller's own access.

    One row with one number is the value; a series of `(period, number)` rows becomes its latest
    periods. Any other result comes back with `error` set. Computed on every read, with the caller's own credential.
    """
    from app.api.activity import audit_filtered_read
    from app.services import home_metric_numbers as metrics

    metric = metrics.find(metric_id)
    if not metrics.enabled() or metric is None or not metrics.may_read(user, metric):
        raise HTTPException(status_code=404, detail={"error": "metric_not_found"})
    audit_filtered_read(user, "home.metric.read", {"metric_id": metric["id"]})
    return ArtifactQueryResult.model_validate(metrics.value(user, human_id(user), metric, request))


def _rate_limit(uid: str) -> None:
    from app.api.mcp_policy import RateLimited, check_rate_limit

    try:
        check_rate_limit("home-pin-from-query", uid, FROM_QUERY_PER_MINUTE)
    except RateLimited as exc:
        raise HTTPException(
            status_code=429,
            detail={"error": "rate_limited", "message": "too many pins in a minute; try again shortly"},
            headers={"Retry-After": str(max(1, int(exc.retry_after_seconds) + 1))},
        ) from None


def _trash_if_chat_pin(svc: Any, user: Any, uid: str, artifact_id: str, repo: Any) -> None:
    from src.artifacts import owner_only_data as exempt

    artifacts = artifacts_repo()
    pub = artifacts.get(artifact_id)
    if pub is None or pub.get("status") == "trashed" or str(pub.get("owner_user_id")) != uid:
        return
    if any(p["artifact_id"] == artifact_id for p in repo.list_for_user(uid)):
        return
    if not exempt.owner_only_chat_live_data(pub, artifacts.get_version(artifact_id, pub["head_version"])):
        return
    try:
        if svc is None:
            svc = _service()
        svc.trash(actor=_actor(user), artifact_id=artifact_id)
    except ArtifactError:
        return


def cleanup_removed_home_pins(user: Any, rows: list[dict], *, svc: Any = None) -> None:
    uid = human_id(user)
    repo = home_pins_repo()
    for artifact_id in {row["artifact_id"] for row in rows if row["kind"] == "artifact" and row["artifact_id"]}:
        try:
            _trash_if_chat_pin(svc, user, uid, artifact_id, repo)
        except HTTPException:
            logger.exception("Could not clean up a removed chat number")


def _restore_chat_pin(svc: Any, user: Any, pub: dict) -> dict:
    from src.artifacts import owner_only_data as exempt

    artifacts = artifacts_repo()
    uid = human_id(user)
    if str(pub.get("owner_user_id")) != uid or artifacts.count_chat_pins(uid) >= CHAT_PIN_ARTIFACT_LIMIT:
        return pub
    version = artifacts.get_version(pub["id"], pub["head_version"])
    if not exempt.owner_only_chat_live_data({**pub, "status": "draft"}, version):
        return pub
    try:
        svc.restore(actor=_actor(user), artifact_id=pub["id"])
    except ArtifactError:
        return pub
    return artifacts.get(pub["id"]) or pub


def _normalized_sql(sql: str) -> str:
    text = sql.strip().rstrip(";").strip()
    if not text:
        raise HTTPException(status_code=422, detail={"error": "invalid_query", "message": "sql is empty"})
    return text


def _single_number(result: Any) -> bool:
    import math

    rows = list(getattr(result, "rows", []) or [])
    if len(rows) != 1 or len(rows[0]) != 1 or getattr(result, "truncated", False):
        return False
    value = rows[0][0]
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return math.isfinite(value)
    from decimal import Decimal

    return isinstance(value, Decimal) and value.is_finite()


@router.post("/pins/from-query", response_model=HomePin, status_code=201)
def create_pin_from_query(
    body: HomePinFromQuery,
    request: Request,
    response: Response,
    user: Any = Depends(get_current_user),
    svc: Any = Depends(_service),
) -> HomePin:
    """Pin a chat answer's single number to the caller's Home.

    Runs the statement as the caller (their own data access, never more than
    they could query in chat) and refuses anything that is not one row with
    one number. Then it makes a private, script-free live-data artifact owned
    by the caller, pinned to their Home. While that artifact stays private to
    its owner and script-free, its value shows without the live-data author
    approval and security review (`src/artifacts/owner_only_data.py`); sharing
    it or adding code ends that. The same statement pinned again reuses the
    artifact and the pin.
    """
    from app.api.query import run_catalog_query
    from src.artifacts import owner_only_data as exempt
    from src.source_access.principal import is_view_as

    uid = pub_access.require_person(user)
    if is_view_as(user):
        raise HTTPException(status_code=403, detail={"error": "view_as_read_only"})
    _rate_limit(uid)
    sql = _normalized_sql(body.sql)
    query_key = exempt.query_key_of(sql)
    repo = _repo()
    artifacts = artifacts_repo()

    pub = artifacts.find_chat_pin(uid, query_key)
    if pub is not None and not exempt.owner_only_chat_live_data(
        pub, artifacts.get_version(pub["id"], pub["head_version"])
    ):
        pub = None
    if pub is None:
        if len(repo.list_for_user(uid)) >= HOME_PIN_LIMIT:
            raise HTTPException(
                status_code=409, detail={"error": "pin_limit", "message": f"at most {HOME_PIN_LIMIT} pins"}
            )
        if artifacts.count_chat_pins(uid) >= CHAT_PIN_ARTIFACT_LIMIT:
            raise HTTPException(
                status_code=409,
                detail={
                    "error": "chat_pin_artifact_limit",
                    "message": f"at most {CHAT_PIN_ARTIFACT_LIMIT} numbers pinned from chat; remove one first",
                },
            )
    result = run_catalog_query(sql, user=user, max_rows=2, timeout_s=60, http_request=request)
    if not _single_number(result):
        raise HTTPException(
            status_code=422,
            detail={
                "error": "not_a_single_number",
                "message": "only a result of one row and one number can be pinned",
            },
        )
    if pub is None:
        title = exempt.clean_title(body.title)
        actor = {**_actor(user), "context": exempt.context_for(uid, query_key)}
        try:
            pub = svc.create(
                actor=actor,
                title=title,
                content={"html": exempt.placeholder_html(title)},
                visibility="instance",
                instance_audience="shared",
                comments_open=False,
                comments_visible=False,
                reader_menu=False,
                password=None,
                design_system_ref=None,
                queries=[{"name": CHAT_PIN_QUERY, "sql": sql, "description": title, "max_rows": 2}],
            )
            svc.set_data_settings(actor=_actor(user), artifact_id=pub["id"], data_mode="viewer")
        except ArtifactError as exc:
            raise _translate(exc) from exc
        log_safe(
            user_id=uid,
            action="artifact.create",
            resource=pub["id"],
            params={"visibility": "instance", "source": exempt.CHAT_PIN_SOURCE},
        )
        pub = artifacts.get(pub["id"]) or pub
    try:
        row, created = repo.add(uid, pub["id"], CHAT_PIN_QUERY, limit=HOME_PIN_LIMIT)
    except HomePinLimitReached:
        _trash_if_chat_pin(svc, user, uid, pub["id"], repo)
        raise HTTPException(
            status_code=409, detail={"error": "pin_limit", "message": f"at most {HOME_PIN_LIMIT} pins"}
        ) from None
    if created:
        log_safe(
            user_id=uid,
            action="home.pin.add",
            resource=f"artifact:{pub['id']}",
            params={"pin_id": row["id"], "query_name": CHAT_PIN_QUERY, "from": "chat"},
        )
        record_pin_change(user, row, "added")
    else:
        response.status_code = 200
    _prime_value(user, pub, request)
    _sync_monitored_pins(uid)
    return _view(user, row)


def _prime_value(user: Any, pub: dict, request: Request) -> None:
    from src.artifacts.agent_access import LEGACY_SNAPSHOT, read_query

    try:
        read_query(
            pub,
            CHAT_PIN_QUERY,
            level="owner",
            viewer=user,
            policy=LEGACY_SNAPSHOT,
            schedule_review=False,
            http_request=request,
            compute=True,
        )
    except (ArtifactError, HTTPException):
        return


@router.put("/pins/order", response_model=HomePinList)
def reorder_pins(
    body: HomePinOrder, user: Any = Depends(get_current_user), svc: Any = Depends(_service)
) -> HomePinList:
    uid = human_id(user)
    rows = _repo().reorder(uid, body.ids)
    if rows is None:
        raise HTTPException(status_code=400, detail={"error": "ids_mismatch"})
    log_safe(user_id=uid, action="home.pin.reorder", resource=f"user:{uid}", params={"ids": body.ids})
    _sync_monitored_pins(uid)
    return _pin_list(user, rows)


@router.delete("/pins/{pin_id}", status_code=204)
def delete_pin(pin_id: str, user: Any = Depends(get_current_user), svc: Any = Depends(_service)) -> Response:
    uid = human_id(user)
    repo = _repo()
    row = next((p for p in repo.list_for_user(uid) if p["id"] == pin_id), None)
    if row is None or not repo.delete(uid, pin_id):
        raise HTTPException(status_code=404, detail={"error": "pin_not_found"})
    cleanup_removed_home_pins(user, [row], svc=svc)
    log_safe(user_id=uid, action="home.pin.remove", resource=f"user:{uid}", params={"pin_id": pin_id})
    record_pin_change(user, row, "removed")
    _sync_monitored_pins(uid)
    return Response(status_code=204)


@router.get("/tile-candidates", response_model=TileCandidateList)
@read_once_per_request
def tile_candidates(user: Any = Depends(get_current_user), svc: Any = Depends(_service)) -> TileCandidateList:
    from src.artifacts.live_data import MANIFEST_PREFETCH_WORKERS

    uid = human_id(user)
    filters = _list_filters(user, view="all", tag=None, keyword=None, watching=False, made_by_agents=False)
    rows, _total = artifacts_repo().list_view(
        uid,
        include_trashed=False,
        has_live_data=True,
        sort="updated",
        limit=CANDIDATE_LIMIT,
        offset=0,
        **filters,
    )
    pins = _repo().list_for_user(uid)
    pinned = {(p["artifact_id"], p["query_name"]) for p in pins if p.get("kind") == "artifact"}
    out: list[TileCandidate] = []
    rows = [r for r in rows if r.get("data_mode") in ("shared", "viewer") and r.get("status") != "trashed"]
    live = None
    for batch in batched(rows, MANIFEST_PREFETCH_WORKERS):
        if live is None:
            live = _live()
        with live.prefetch_manifests(batch):
            for row in batch:
                for name, description in _head_queries(row, live).items():
                    if len(out) >= CANDIDATE_LIMIT:
                        break
                    out.append(
                        TileCandidate(
                            artifact_id=row["id"],
                            artifact_title=row.get("title"),
                            query_name=name,
                            description=description,
                            data_mode=row["data_mode"],
                            pinned=(row["id"], name) in pinned,
                            artifact_updated_at=row.get("updated_at"),
                        )
                    )
                if len(out) >= CANDIDATE_LIMIT:
                    break
        if len(out) >= CANDIDATE_LIMIT:
            break
    return TileCandidateList(
        candidates=out,
        usage=_usage_candidates(user, pins),
        metrics=_metric_candidates(user, pins),
        apps=_app_candidates(user, pins),
    )


def _app_candidates(user: Any, pins: list[dict]) -> list[AppCandidate]:
    from app.services import home_app_numbers as apps

    pinned = {(p["artifact_id"], p["query_name"]): p for p in pins if p.get("kind") == "app"}
    return [
        AppCandidate(
            app=c.app,
            app_name=c.app_name,
            metric=c.metric.name,
            label=c.metric.label,
            description=c.metric.description,
            unit=c.metric.unit or None,
            history=c.metric.shape == "series",
            pinned=(c.app, c.metric.name) in pinned,
            last_value=(
                _app_row_value(user, pinned[(c.app, c.metric.name)], run=False)
                if (c.app, c.metric.name) in pinned
                else None
            ),
        )
        for c in apps.offered(user)
    ]


def _metric_candidates(user: Any, pins: list[dict]) -> list[MetricCandidate]:
    from app.services import home_metric_numbers as metrics

    pinned = {p["query_name"] for p in pins if p.get("kind") == "metric"}
    return [
        MetricCandidate(
            metric_id=m["id"],
            label=metrics.label(m),
            description=metrics.description(m),
            category=m.get("category"),
            unit=m.get("unit"),
            pinned=m["id"] in pinned,
        )
        for m in metrics.offered(user)
    ]


def _usage_candidates(user: Any, pins: list[dict]) -> list[UsageCandidate]:
    from app.services import home_usage_numbers as usage

    pinned = {p["query_name"] for p in pins if p.get("kind") == "usage"}
    return [
        UsageCandidate(
            key=n.key,
            label=n.label,
            description=n.description,
            scope=n.scope,
            period_days=usage.PERIOD_DAYS,
            pinned=n.key in pinned,
        )
        for n in usage.offered(user)
    ]

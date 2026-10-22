from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from app.api.artifacts import _list_filters, _require_reader_data_parity, _service
from app.api.artifacts_models import ArtifactQueryResult
from app.artifacts import access as pub_access
from app.artifacts.access import human_id
from app.auth.dependencies import get_current_user
from src.artifacts.errors import ArtifactError
from src.audit_helpers import log_safe
from src.models.home_pins import HOME_PIN_LIMIT
from src.repositories import artifacts_repo, home_pins_repo
from src.repositories.home_pins_pg import HomePinLimitReached

CANDIDATE_LIMIT = 200

UnavailableReason = Literal["removed", "no_access", "query_gone", "no_live_data"]


def _require_home_dashboard() -> None:
    from app.instance_config import get_home_dashboard_enabled

    if not get_home_dashboard_enabled():
        raise HTTPException(status_code=404, detail={"error": "not_found"})


router = APIRouter(
    prefix="/api/me/home",
    tags=["me-home"],
    dependencies=[Depends(_require_home_dashboard), Depends(pub_access.require_artifacts_enabled)],
)


class HomePin(BaseModel):
    id: str
    artifact_id: str
    query_name: str
    position: int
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


class TileCandidateList(BaseModel):
    candidates: list[TileCandidate]


def _repo() -> Any:
    return home_pins_repo()


def _live() -> Any:
    from src.artifacts.live_data import live_data_service

    return live_data_service()


def _head_queries(pub: dict) -> dict[str, str | None]:
    try:
        manifest = _live().manifest(pub)
    except ArtifactError:
        return {}
    return {q.name: q.description for q in manifest.queries}


def _view(user: Any, row: dict) -> HomePin:
    base = {
        "id": row["id"],
        "artifact_id": row["artifact_id"],
        "query_name": row["query_name"],
        "position": row["position"],
    }
    pub = artifacts_repo().get(row["artifact_id"])
    if pub is None or pub.get("status") == "trashed":
        return HomePin(**base, available=False, unavailable_reason="removed")
    if pub_access.effective_level(user, pub) is None:
        return HomePin(**base, available=False, unavailable_reason="no_access")
    title = pub.get("title")
    if (pub.get("data_mode") or "none") not in ("shared", "viewer"):
        return HomePin(**base, artifact_title=title, available=False, unavailable_reason="no_live_data")
    queries = _head_queries(pub)
    if row["query_name"] not in queries:
        return HomePin(**base, artifact_title=title, available=False, unavailable_reason="query_gone")
    return HomePin(**base, artifact_title=title, query_description=queries[row["query_name"]], available=True)


def _pin_list(user: Any, rows: list[dict]) -> HomePinList:
    return HomePinList(pins=[_view(user, row) for row in rows])


def _last_value(user: Any, pin: HomePin, request: Request) -> ArtifactQueryResult | None:
    from src.artifacts.agent_access import read_query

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
            schedule_review=False,
            http_request=request,
            compute=False,
        )
    except (ArtifactError, HTTPException):
        return None
    return ArtifactQueryResult.model_validate(result)


@router.get("/pins", response_model=HomePinList)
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


@router.post("/pins", response_model=HomePin, status_code=201)
def create_pin(
    body: HomePinCreate,
    response: Response,
    user: Any = Depends(get_current_user),
    svc: Any = Depends(_service),
) -> HomePin:
    pub = artifacts_repo().get(body.artifact_id)
    if pub is None or pub.get("status") == "trashed" or pub_access.effective_level(user, pub) is None:
        raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})
    if (pub.get("data_mode") or "none") not in ("shared", "viewer"):
        raise HTTPException(status_code=400, detail={"error": "no_live_data"})
    if body.query_name not in _head_queries(pub):
        raise HTTPException(status_code=400, detail={"error": "unknown_query"})
    uid = human_id(user)
    try:
        row, created = _repo().add(uid, pub["id"], body.query_name, limit=HOME_PIN_LIMIT)
    except HomePinLimitReached:
        raise HTTPException(
            status_code=409, detail={"error": "pin_limit", "message": f"at most {HOME_PIN_LIMIT} pins"}
        ) from None
    if created:
        log_safe(
            user_id=uid,
            action="home.pin.add",
            resource=f"artifact:{pub['id']}",
            params={"pin_id": row["id"], "query_name": body.query_name},
        )
    else:
        response.status_code = 200
    return _view(user, row)


@router.put("/pins/order", response_model=HomePinList)
def reorder_pins(
    body: HomePinOrder, user: Any = Depends(get_current_user), svc: Any = Depends(_service)
) -> HomePinList:
    uid = human_id(user)
    rows = _repo().reorder(uid, body.ids)
    if rows is None:
        raise HTTPException(status_code=400, detail={"error": "ids_mismatch"})
    log_safe(user_id=uid, action="home.pin.reorder", resource=f"user:{uid}", params={"ids": body.ids})
    return _pin_list(user, rows)


@router.delete("/pins/{pin_id}", status_code=204)
def delete_pin(pin_id: str, user: Any = Depends(get_current_user)) -> Response:
    uid = human_id(user)
    if not _repo().delete(uid, pin_id):
        raise HTTPException(status_code=404, detail={"error": "pin_not_found"})
    log_safe(user_id=uid, action="home.pin.remove", resource=f"user:{uid}", params={"pin_id": pin_id})
    return Response(status_code=204)


@router.get("/tile-candidates", response_model=TileCandidateList)
def tile_candidates(user: Any = Depends(get_current_user), svc: Any = Depends(_service)) -> TileCandidateList:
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
    pinned = {(p["artifact_id"], p["query_name"]) for p in _repo().list_for_user(uid)}
    out: list[TileCandidate] = []
    for row in rows:
        mode = row.get("data_mode")
        if mode not in ("shared", "viewer") or row.get("status") == "trashed":
            continue
        for name, description in _head_queries(row).items():
            if len(out) >= CANDIDATE_LIMIT:
                break
            out.append(
                TileCandidate(
                    artifact_id=row["id"],
                    artifact_title=row.get("title"),
                    query_name=name,
                    description=description,
                    data_mode=mode,
                    pinned=(row["id"], name) in pinned,
                    artifact_updated_at=row.get("updated_at"),
                )
            )
        if len(out) >= CANDIDATE_LIMIT:
            break
    return TileCandidateList(candidates=out)

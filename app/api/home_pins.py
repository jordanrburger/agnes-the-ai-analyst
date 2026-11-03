from __future__ import annotations

from datetime import datetime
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

UnavailableReason = Literal["removed", "no_access", "query_gone", "no_live_data", "held"]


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
    if pub.get("data_mode") == "viewer" and _held(pub):
        return HomePin(**base, artifact_title=title, available=False, unavailable_reason="held")
    return HomePin(**base, artifact_title=title, query_description=queries[row["query_name"]], available=True)


def _held(pub: dict) -> bool:
    from src.artifacts.code_review import viewer_hold

    return viewer_hold(pub, pub.get("head_version"), schedule=False) is not None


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


@router.post("/pins", response_model=HomePin, status_code=201)
def create_pin(
    body: HomePinCreate,
    response: Response,
    user: Any = Depends(get_current_user),
    svc: Any = Depends(_service),
) -> HomePin:
    pub = artifacts_repo().get(body.artifact_id)
    if pub is not None and pub.get("status") == "trashed":
        pub = _restore_chat_pin(svc, user, pub)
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
        svc.trash(actor=_actor(user), artifact_id=artifact_id)
    except ArtifactError:
        return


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
    else:
        response.status_code = 200
    _prime_value(user, pub, request)
    return _view(user, row)


def _prime_value(user: Any, pub: dict, request: Request) -> None:
    from src.artifacts.agent_access import read_query

    try:
        read_query(
            pub,
            CHAT_PIN_QUERY,
            level="owner",
            viewer=user,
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
    return _pin_list(user, rows)


@router.delete("/pins/{pin_id}", status_code=204)
def delete_pin(pin_id: str, user: Any = Depends(get_current_user), svc: Any = Depends(_service)) -> Response:
    uid = human_id(user)
    repo = _repo()
    row = next((p for p in repo.list_for_user(uid) if p["id"] == pin_id), None)
    if row is None or not repo.delete(uid, pin_id):
        raise HTTPException(status_code=404, detail={"error": "pin_not_found"})
    _trash_if_chat_pin(svc, user, uid, row["artifact_id"], repo)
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

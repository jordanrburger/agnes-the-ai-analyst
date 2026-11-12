import logging
from datetime import datetime
from typing import Any, Literal
from urllib.parse import quote

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from app.api.metric_approvals import require_metric_governance
from app.api.certified_queries import STATE_UNCERTIFIED, _certification_block, _find, _Reach
from app.api.metric_catalog import _load_governance, build_catalog, readable_metric, readable_metrics
from app.artifacts import access as artifact_access
from src.artifacts import certification_prefill
from app.auth.access import is_admin_session, require_admin
from app.auth.dependencies import _get_db, get_current_user, require_person_credential
from app.cursor import MAX_INT4
from app.services.admin_queue_notify import refreshes_admin_queue
from src.repositories import (
    artifacts_repo,
    certification_requests_repo,
    certified_queries_repo,
    metric_repo,
    users_repo,
)
from src.repositories.certification_requests_pg import (
    MergeTargetClosed,
    RequestNotAuthorized,
    normalize_description,
)
from src.semantic.metric_approval import evaluate_approval, policy_fields

logger = logging.getLogger(__name__)
router = APIRouter(tags=["certification-requests"], dependencies=[Depends(require_metric_governance)])
admin_router = APIRouter(
    tags=["certification-requests"], dependencies=[Depends(require_admin), Depends(require_metric_governance)]
)

RESOLUTION_KINDS = ("approved_metric", "certified_query", "duplicate", "declined")
MAX_SUGGESTIONS = 10


class OccurrenceBody(BaseModel):
    artifact_id: str = Field(min_length=1, max_length=200)
    version_number: int | None = Field(default=None, ge=1, le=MAX_INT4)
    query_name: str | None = Field(default=None, max_length=200)
    result_id: str | None = Field(default=None, max_length=200)


class CertificationRequestFileBody(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    metric_id: str | None = Field(default=None, max_length=256)
    certified_query_id: str | None = Field(default=None, max_length=256)
    proposed_metric_description: str | None = Field(default=None, max_length=2000)
    example_expected_value: str | None = Field(default=None, max_length=500)
    occurrence: OccurrenceBody | None = None


class CertificationRequestResolveBody(BaseModel):
    resolution_kind: Literal["approved_metric", "certified_query", "duplicate", "declined"]
    resolution_ref: str | None = Field(default=None, max_length=256)
    resolution_note: str | None = Field(default=None, max_length=2000)


class CertificationRequest(BaseModel):
    id: str
    status: str
    question: str
    metric_id: str | None = None
    certified_query_id: str | None = None
    proposed_metric_description: str | None = None
    example_expected_value: str | None = None
    votes: int
    occurrence_count: int
    created_at: datetime
    resolved_at: datetime | None = None
    resolution_kind: str | None = None
    resolution_ref: str | None = None
    resolution_note: str | None = None


class CertificationRequestOccurrence(BaseModel):
    id: str
    artifact_id: str
    version_number: int | None = None
    query_name: str | None = None
    result_id: str | None = None
    created_by: str | None = None
    created_at: datetime


class CertificationRequestAdmin(CertificationRequest):
    requester_user_id: str | None = None
    requester_email: str | None = None
    resolved_by: str | None = None
    occurrences: list[CertificationRequestOccurrence]


class CertificationRequestList(BaseModel):
    items: list[CertificationRequestAdmin]
    count: int


class CertificationRequestFiled(BaseModel):
    outcome: Literal["created", "voted"]
    vote_added: bool
    request: CertificationRequest


class SuggestedMetric(BaseModel):
    id: str
    name: str | None = None
    display_name: str | None = None
    description_text: str | None = None
    approval_state: str | None = None


class SuggestedCertifiedQuery(BaseModel):
    id: str
    slug: str
    title: str
    question: str
    state: str


class SuggestedRequest(BaseModel):
    id: str
    question: str
    metric_id: str | None = None
    certified_query_id: str | None = None
    votes: int


class PrefillTarget(BaseModel):
    kind: Literal["metric", "certified_query"]
    id: str
    label: str


class CertificationRequestPrefill(BaseModel):
    artifact_id: str
    artifact_title: str
    version_number: int | None = None
    query_name: str | None = None
    result_id: str | None = None
    target: PrefillTarget | None = None


class CertificationRequestSuggestions(BaseModel):
    metrics: list[SuggestedMetric]
    certified_queries: list[SuggestedCertifiedQuery]
    requests: list[SuggestedRequest]


def _coded(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


def _repo() -> Any:
    return certification_requests_repo()


def _admin_repo(_admin: dict = Depends(require_admin), _person: dict = Depends(require_person_credential)) -> Any:
    return certification_requests_repo()


def _public(row: dict[str, Any]) -> dict[str, Any]:
    return {key: row.get(key) for key in CertificationRequest.model_fields}


def _redacted(row: dict[str, Any], user: Any, actor: str) -> dict[str, Any]:
    out = _public(row)
    if row.get("requester_user_id") != actor and not is_admin_session(user):
        out["example_expected_value"] = None
    return out


def _admin_view(row: dict[str, Any], repo: Any, emails: dict[str, str | None]) -> dict[str, Any]:
    out = _public(row)
    out["requester_user_id"] = row.get("requester_user_id")
    out["requester_email"] = emails.get(row.get("requester_user_id") or "")
    out["resolved_by"] = row.get("resolved_by")
    out["occurrences"] = [
        {key: occ.get(key) for key in CertificationRequestOccurrence.model_fields}
        for occ in repo.occurrences(row["id"])
    ]
    return out


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _require_readable_artifact(user: Any, artifact_id: str) -> None:
    artifact = artifacts_repo().get(artifact_id)
    level = artifact_access.effective_level(user, artifact) if artifact else None
    if level is None or not artifact_access.at_least(level, "read"):
        raise _coded(404, "artifact_not_found", "no such artifact")


def _require_readable_metric(user: Any, conn: Any, metric_id: str) -> None:
    if readable_metric(metric_id, user, conn) is None:
        raise _coded(404, "metric_not_found", "no such metric")


def _readable_certified_query(user: Any, conn: Any, ref: str) -> dict[str, Any]:
    query = _find(ref)
    if query is None or not _Reach(user, conn).readable(query["sql"]):
        raise _coded(404, "certified_query_not_found", "no such certified query")
    return query


def _contains(needle: str, *values: Any) -> bool:
    return any(needle in str(v or "").lower() for v in values)


@router.get("/api/certification-requests/suggestions", response_model=CertificationRequestSuggestions)
def certification_request_suggestions(
    request: Request,
    q: str = Query(min_length=1, max_length=200),
    user: Any = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
    repo: Any = Depends(_repo),
):
    """Metrics, certified queries and open requests that match a search, before filing a new request.

    Only metrics and certified queries the caller can read are searched.
    Offer these to the person first: filing the same ask again only adds a vote.
    """
    needle = q.strip().lower()
    catalog = build_catalog(
        request,
        user,
        conn,
        category=None,
        view="summary",
        include={"approval"},
        q=needle,
        domain=None,
        source=None,
        owner=None,
        state=None,
        preset=None,
    )
    metrics = [
        {
            "id": m["id"],
            "name": m.get("name"),
            "display_name": m.get("display_name"),
            "description_text": m.get("description_text"),
            "approval_state": (m.get("approval") or {}).get("state"),
        }
        for m in catalog["metrics"][:MAX_SUGGESTIONS]
    ]
    readable_metric_ids = {m["id"] for m in readable_metrics(user, conn)}

    queries_repo = certified_queries_repo()
    reach = _Reach(user, conn)
    candidates = [
        row
        for row in queries_repo.list_active()
        if _contains(needle, row["slug"], row["title"], row["question"]) and reach.readable(row["sql"])
    ][:MAX_SUGGESTIONS]
    certs = queries_repo.newest_active_certifications([row["id"] for row in candidates])
    certified_queries = [
        {
            "id": row["id"],
            "slug": row["slug"],
            "title": row["title"],
            "question": row["question"],
            "state": _certification_block(row, certs.get(row["id"]), {}).get("state", STATE_UNCERTIFIED),
        }
        for row in candidates
    ]

    requests = []
    for row in repo.list(status="open"):
        target = queries_repo.get(row["certified_query_id"]) if row.get("certified_query_id") else None
        target_fields = (target["id"], target["slug"], target["title"], target["question"]) if target else ()
        if not _contains(
            needle,
            row["question"],
            row.get("proposed_metric_description"),
            row.get("metric_id"),
            *target_fields,
        ):
            continue
        if row.get("metric_id") and row["metric_id"] not in readable_metric_ids:
            continue
        if row.get("certified_query_id") and not _query_visible(queries_repo, reach, row["certified_query_id"]):
            continue
        requests.append({key: row.get(key) for key in SuggestedRequest.model_fields})
        if len(requests) >= MAX_SUGGESTIONS:
            break
    return {"metrics": metrics, "certified_queries": certified_queries, "requests": requests}


@router.get("/api/certification-requests/prefill", response_model=CertificationRequestPrefill)
def certification_request_prefill(
    request: Request,
    artifact: str = Query(min_length=1, max_length=200),
    version: int | None = Query(default=None, ge=1),
    query: str | None = Query(default=None, max_length=200),
    result: str | None = Query(default=None, max_length=200),
    user: Any = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Resolve the hints a report's "Request certification" link carries.

    The query string is only a set of hints. The artifact must be readable by the
    caller; the version, the query and the result id come back only when they
    exist and belong to this caller, and the target is the metric or certified
    query the entry is bound to, when the caller may read it.
    """
    _require_readable_artifact(user, artifact)
    resolved = certification_prefill.resolve(
        artifacts_repo().get(artifact),
        user,
        version=version,
        query_name=query,
        result_id=result,
        http_request=request,
    )
    entry = resolved.pop("query")
    resolved["target"] = _prefill_target(entry, user, conn)
    return resolved


def _prefill_target(entry: Any, user: Any, conn: Any) -> dict[str, str] | None:
    if entry is None:
        return None
    if entry.certified is not None:
        found = _find(entry.certified_slug)
        if found is None or not _Reach(user, conn).readable(found["sql"]):
            return None
        return {"kind": "certified_query", "id": found["id"], "label": str(found["title"])}
    if entry.metric is None:
        return None
    metric = readable_metric(entry.metric_id, user, conn)
    if metric is None:
        return None
    return {"kind": "metric", "id": metric["id"], "label": str(metric.get("display_name") or metric["id"])}


def _may_see_request(user: Any, conn: Any, row: dict[str, Any]) -> bool:
    if row.get("metric_id") and readable_metric(row["metric_id"], user, conn) is None:
        return False
    if row.get("certified_query_id"):
        query = certified_queries_repo().get(row["certified_query_id"])
        if query is None or not _Reach(user, conn).readable(query["sql"]):
            return False
    return True


def _query_visible(queries_repo: Any, reach: Any, query_id: str) -> bool:
    query = queries_repo.get(query_id)
    return query is not None and reach.readable(query["sql"])


@router.post("/api/certification-requests", response_model=CertificationRequestFiled, status_code=201)
@refreshes_admin_queue
def file_certification_request(
    body: CertificationRequestFileBody,
    response: Response,
    user: Any = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
    repo: Any = Depends(_repo),
):
    """Ask for a metric or certified query to be certified (any signed-in caller, person or agent).

    An open request for the same metric, certified query or description is not
    duplicated: the call adds the caller's vote (and the occurrence) to it and
    answers 200 with `outcome: voted`. Filing approves nothing; an admin resolves it.
    """
    question = _clean(body.question)
    metric_id = _clean(body.metric_id)
    query_ref = _clean(body.certified_query_id)
    description = _clean(body.proposed_metric_description)
    if not question:
        raise _coded(422, "missing_question", "question is required")
    if description is not None and not normalize_description(description):
        description = None
    if sum(1 for target in (metric_id, query_ref, description) if target) != 1:
        raise _coded(
            422,
            "single_target_required",
            "give exactly one of metric_id, certified_query_id or proposed_metric_description",
        )
    actor = artifact_access.human_id(user)
    if metric_id:
        _require_readable_metric(user, conn, metric_id)
    query_id = _readable_certified_query(user, conn, query_ref)["id"] if query_ref else None
    occurrence = None
    if body.occurrence is not None:
        _require_readable_artifact(user, body.occurrence.artifact_id)
        occurrence = body.occurrence.model_dump()

    try:
        outcome = repo.file(
            requester_user_id=actor,
            question=question,
            metric_id=metric_id,
            certified_query_id=query_id,
            proposed_metric_description=description,
            example_expected_value=_clean(body.example_expected_value),
            occurrence=occurrence,
            authorize=lambda row: _may_see_request(user, conn, row),
        )
    except RequestNotAuthorized:
        raise _coded(404, "certification_request_not_found", "no such open certification request") from None
    if not outcome["created"]:
        response.status_code = 200
    return {
        "outcome": "created" if outcome["created"] else "voted",
        "vote_added": outcome["voted"],
        "request": _redacted(outcome["request"], user, actor),
    }


@router.post("/api/certification-requests/{request_id}/vote", response_model=CertificationRequest)
def vote_certification_request(
    request_id: str,
    user: Any = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
    repo: Any = Depends(_repo),
):
    """Add the caller's vote to an open certification request (idempotent)."""
    row = repo.get(request_id)
    if row is None or row["status"] == "resolved":
        raise _coded(404, "certification_request_not_found", "no such open certification request")
    if not _may_see_request(user, conn, row):
        raise _coded(404, "certification_request_not_found", "no such open certification request")
    if repo.vote(request_id, artifact_access.human_id(user)) is None:
        raise _coded(404, "certification_request_not_found", "no such open certification request")
    return _redacted(repo.get(request_id), user, artifact_access.human_id(user))


@admin_router.get("/api/admin/certification-requests", response_model=CertificationRequestList)
def list_certification_requests(
    status: Literal["open", "resolved", "all"] = Query("open"),
    repo: Any = Depends(_admin_repo),
):
    """The certification request queue (admin only): open first, then by votes, then by age."""
    rows = repo.list(status=None if status == "all" else status)
    ids = sorted({r["requester_user_id"] for r in rows if r.get("requester_user_id")})
    emails = users_repo().get_by_ids(ids) if ids else {}
    items = [_admin_view(row, repo, emails) for row in rows]
    return {"items": items, "count": len(items)}


def _validated_resolution(body: CertificationRequestResolveBody, request_id: str, repo: Any) -> str | None:
    ref = _clean(body.resolution_ref)
    kind = body.resolution_kind
    if kind == "declined":
        return None
    if not ref:
        raise _coded(422, "resolution_ref_required", f"resolution_kind {kind} needs a resolution_ref")
    if kind == "approved_metric":
        if metric_repo().get(ref) is None:
            raise _coded(422, "metric_not_found", f"metric '{ref}' does not exist")
        if _approval_state(ref) != "approved":
            raise _coded(409, "metric_not_approved", f"metric '{ref}' does not have a current approval")
        return ref
    if kind == "certified_query":
        query = _find(ref)
        if query is None:
            raise _coded(422, "certified_query_not_found", f"certified query '{ref}' does not exist")
        cert = certified_queries_repo().newest_active_certifications([query["id"]]).get(query["id"])
        if _certification_block(query, cert, {}).get("state") != "certified":
            raise _coded(409, "certified_query_not_certified", f"certified query '{ref}' is not currently certified")
        return query["id"]
    target = repo.get(ref)
    if ref == request_id or target is None:
        raise _coded(422, "duplicate_target_invalid", "the duplicate target must be a different request")
    if target["status"] == "resolved":
        raise _coded(409, "duplicate_target_closed", "the duplicate target was already resolved")
    return ref


def _approval_state(metric_id: str) -> str | None:
    metric = metric_repo().get(metric_id)
    governance = _load_governance()
    if metric is None or governance is None:
        return None
    owners, active, emails, policies = governance
    return evaluate_approval(
        metric,
        active.get(metric_id, []),
        owners.get(metric_id),
        emails,
        **policy_fields(policies.get(metric_id)),
    )["state"]


def _notify_resolution(row: dict[str, Any], repo: Any, kind: str, ref: str | None) -> None:
    try:
        from app.notifications import publish_notification

        outcomes = {
            "approved_metric": "A metric was approved",
            "certified_query": "A certified query now answers it",
            "duplicate": "Merged into an existing request",
            "declined": "Declined",
        }
        recipients = set(repo.voter_ids(row["id"]))
        if row.get("requester_user_id"):
            recipients.add(row["requester_user_id"])
        url = f"/metric-catalog/{quote(ref, safe='/')}" if kind == "approved_metric" and ref else "/metric-catalog"
        for recipient in recipients:
            publish_notification(
                recipient,
                {
                    "kind": "certification_request_resolved",
                    "title": f"Certification request: {outcomes[kind]}",
                    "body": row["question"],
                    "event_key": f"certification_request:{row['id']}:resolved",
                    "url": url,
                    "target_type": "certification_request",
                    "target_id": row["id"],
                },
            )
    except Exception:
        logger.warning("certification request notification dropped for %s", row.get("id"), exc_info=True)


@admin_router.post("/api/admin/certification-requests/{request_id}/resolve", response_model=CertificationRequestAdmin)
@refreshes_admin_queue
def resolve_certification_request(
    request_id: str,
    body: CertificationRequestResolveBody,
    admin: dict = Depends(require_admin),
    _person: dict = Depends(require_person_credential),
    repo: Any = Depends(_repo),
):
    """Close one certification request with a structured resolution (admin only).

    `approved_metric` and `certified_query` name what now answers the request,
    `duplicate` names the open request it is merged into (its votes and
    occurrences are carried over), `declined` needs no reference.
    """
    row = repo.get(request_id)
    if row is None:
        raise _coded(404, "certification_request_not_found", "no such certification request")
    if row["status"] == "resolved":
        raise _coded(409, "already_resolved", "this certification request was already resolved")
    ref = _validated_resolution(body, request_id, repo)
    try:
        resolved_ok = repo.resolve(
            request_id,
            resolved_by=admin.get("id"),
            resolution_kind=body.resolution_kind,
            resolution_ref=ref,
            resolution_note=_clean(body.resolution_note),
        )
    except MergeTargetClosed:
        raise _coded(409, "duplicate_target_closed", "the duplicate target was already resolved") from None
    if not resolved_ok:
        raise _coded(409, "already_resolved", "this certification request was already resolved")
    _notify_resolution(row, repo, body.resolution_kind, ref)
    resolved = repo.get(request_id)
    emails = users_repo().get_by_ids([resolved["requester_user_id"]]) if resolved.get("requester_user_id") else {}
    return _admin_view(resolved, repo, emails)

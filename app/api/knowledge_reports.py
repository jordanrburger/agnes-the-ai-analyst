from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Annotated, Any, Literal
from urllib.parse import quote

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, StringConstraints

from app.api.decision_requests import _caller
from app.api.knowledge_memory import _gather
from app.auth.dependencies import _get_db, require_person_credential
from app.services.admin_queue_notify import refreshes_admin_queue
from src.audit_helpers import log_safe
from src.company_decisions import requests as decision_requests
from src.company_decisions import service as decision_service
from src.company_decisions.errors import DecisionError
from src.company_decisions.routing import owners_for
from src.corporate_memory.curation import curated_domain_ids, sees_domains
from src.corporate_memory.item_reports import NOTE_MAX_CHARS, ReportRefused, report_item
from src.corporate_memory.scope import MemoryReader
from src.corporate_memory.who_decides import curators_of
from src.repositories import (
    RequiresPostgresBackend,
    certification_requests_repo,
    glossary_repo,
    issue_reports_repo,
    memory_domains_repo,
    memory_items_repo,
    semantic_feedback_repo,
    use_pg,
    users_repo,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/knowledge/reports", tags=["knowledge"])

TargetType = Literal[
    "metric", "certified_query", "glossary_term", "semantic_model", "decision", "decision_request", "memory_item"
]
Intent = Literal["wrong", "undecided", "define"]

REPORTS_PER_HOUR = 20
EVENT_PREFIX = "knowledge_report:"
REPORT_KIND = "knowledge_report"
KIND_LABELS: dict[str, str] = {
    "metric": "metric",
    "certified_query": "certified query",
    "glossary_term": "glossary term",
    "semantic_model": "semantic model",
    "decision": "decision",
    "decision_request": "decision request",
    "memory_item": "memory item",
}


class ReportRecipient(BaseModel):
    user_id: str
    name: str
    role: str = Field(description="Why this person gets it, for example `owner` or `Finance deciders`.")


class ReportRouteOut(BaseModel):
    recipients: list[ReportRecipient]
    no_owner: bool = Field(description="Nobody owns the target, so the report goes to admins.")
    needs_area: bool = Field(description="An `undecided` report needs an area; send `area_id`, the target has none.")
    intents: list[Intent] = Field(description="What the caller can report about this target.")


class ReportIn(BaseModel):
    target_type: TargetType
    target_id: str = Field(min_length=1, max_length=300)
    intent: Intent
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=NOTE_MAX_CHARS)] = ""
    area_id: str | None = Field(default=None, max_length=200)


class ReportStoredAs(BaseModel):
    type: str
    id: str


class ReportOut(BaseModel):
    sent_to: list[str]
    stored_as: ReportStoredAs


@dataclass(frozen=True)
class Target:
    type: str
    id: str
    name: str
    url: str
    area_id: str | None = None
    owner_ids: tuple[str, ...] = ()
    owner_role: str = ""
    data: Any = None


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail={"error": "target_not_found"})


def _require_knowledge() -> None:
    from app.instance_config import get_knowledge_enabled

    if not get_knowledge_enabled():
        raise HTTPException(status_code=404, detail="knowledge_not_enabled")
    if not use_pg():
        raise RequiresPostgresBackend("knowledge reports")


def _live(ids: list[str | None]) -> tuple[str, ...]:
    wanted = sorted({i for i in ids if i})
    info = users_repo().get_info_by_ids(wanted)
    return tuple(i for i in wanted if i in info and info[i].get("active", True))


def _path(value: str) -> str:
    return "/".join(quote(part, safe="") for part in value.split("/"))


def _metric(user: Any, conn: Any, target_id: str) -> Target:
    from app.api.metric_catalog import readable_metric
    from src.semantic.metric_owner_routes import live_owners

    metric = readable_metric(target_id, user, conn)
    if metric is None:
        raise _not_found()
    owner = live_owners().get(target_id)
    return Target(
        type="metric",
        id=target_id,
        name=str(metric.get("display_name") or metric.get("name") or target_id),
        url=f"/knowledge/definitions/metric/{_path(target_id)}",
        owner_ids=(owner,) if owner else (),
        owner_role="owner",
    )


def _certified_query(user: Any, conn: Any, target_id: str) -> Target:
    from app.api.certified_queries import _find, _Reach

    query = _find(target_id)
    if query is None or not _Reach(user, conn).readable(query["sql"]):
        raise _not_found()
    return Target(
        type="certified_query",
        id=query["id"],
        name=str(query.get("title") or query["id"]),
        url=f"/knowledge/definitions/query/{_path(query['id'])}",
        owner_ids=_live([query.get("owner_user_id")]),
        owner_role="owner",
    )


def _glossary_term(user: Any, target_id: str) -> Target:
    from app.api.glossary import glossary_term_filter

    term = glossary_repo().get(target_id)
    visible = glossary_term_filter(user)
    if term is None or (visible is not None and not visible(term)):
        raise _not_found()
    return Target(
        type="glossary_term",
        id=term["id"],
        name=str(term.get("term") or term["id"]),
        url=f"/knowledge/definitions/term/{_path(term['id'])}",
    )


def _semantic_model(user: Any, conn: Any, target_id: str) -> Target:
    from app.api.semantic_models import _can_read_model, _resolve_model

    row = _resolve_model(target_id)
    if row is None or not _can_read_model(user, row, conn):
        raise _not_found()
    slug = str(row.get("slug") or row["id"])
    return Target(
        type="semantic_model",
        id=row["id"],
        name=str(row.get("name") or slug),
        url=f"/semantic-layer/{quote(slug, safe='')}",
    )


def _decision(user: Any, target_id: str) -> Target:
    try:
        row = decision_service.get_decision(user, target_id, person_credential=True)
    except DecisionError as exc:
        raise _not_found() from exc
    return Target(
        type="decision",
        id=row["id"],
        name=str(row["title"]),
        url=f"/decisions/{_path(row['id'])}",
        area_id=row.get("domain_id"),
        owner_ids=_live([row.get("decided_by_user_id")]),
        owner_role="who decided it",
    )


def _decision_request(request: Request, user: Any, target_id: str) -> Target:
    try:
        row = decision_requests.get_request(_caller(request, user), target_id)
    except DecisionError as exc:
        raise _not_found() from exc
    return Target(
        type="decision_request",
        id=row["id"],
        name=str(row["question"]),
        url=f"/decisions/requests/{quote(row['id'], safe='')}",
        area_id=row.get("domain_id"),
    )


def _memory_item(user: Any, target_id: str) -> Target:
    reached, _ = _gather(user)
    item = reached.get(target_id)
    if item is None:
        curated = curated_domain_ids(user)
        found = memory_items_repo().current_many([target_id], reader=MemoryReader.organisation()).get(target_id)
        if found is None or not (curated is None or (curated and sees_domains(curated, found.get("domain_ids") or []))):
            raise _not_found()
        item = found
    domains = [str(d) for d in item.get("domain_ids") or []]
    return Target(
        type="memory_item",
        id=item["id"],
        name=str(item.get("title") or item["id"]),
        url=f"/knowledge/memory?sel={quote(item['id'], safe='')}",
        area_id=domains[0] if domains else None,
        data={"item": item, "domain_ids": domains},
    )


def resolve_target(request: Request, user: Any, conn: Any, target_type: str, target_id: str) -> Target:
    if target_type == "metric":
        return _metric(user, conn, target_id)
    if target_type == "certified_query":
        return _certified_query(user, conn, target_id)
    if target_type == "glossary_term":
        return _glossary_term(user, target_id)
    if target_type == "semantic_model":
        return _semantic_model(user, conn, target_id)
    if target_type == "decision":
        return _decision(user, target_id)
    if target_type == "decision_request":
        return _decision_request(request, user, target_id)
    return _memory_item(user, target_id)


def allowed_intents(target: Target) -> list[Intent]:
    if target.type == "decision_request":
        return ["wrong"]
    return ["wrong", "undecided", "define"]


def default_note(target: Target, intent: str) -> str:
    label = KIND_LABELS[target.type]
    return {
        "wrong": f"Reported as wrong, no details given: the {label} “{target.name}”.",
        "undecided": f"Nobody has decided what applies to the {label} “{target.name}”.",
        "define": f"A definition is needed for the {label} “{target.name}”.",
    }[intent]


def _area_name(area_id: str | None) -> str | None:
    if not area_id:
        return None
    area = memory_domains_repo().get(area_id)
    return area["name"] if area else None


def _admin_ids() -> list[str]:
    from app.notifications import admin_recipients

    return sorted({r["id"] for r in admin_recipients()})


@dataclass(frozen=True)
class Routing:
    user_ids: list[str]
    role: str
    no_owner: bool = False
    owned: bool = True


def _admins(role: str, *, no_owner: bool) -> Routing:
    return Routing(_admin_ids(), role, no_owner=no_owner, owned=False)


def _route(target: Target, intent: str, area_id: str | None) -> Routing:
    if intent == "define":
        return _admins("who handle definitions", no_owner=False)
    if intent == "undecided":
        area = target.area_id or area_id
        found = owners_for(area)
        name = _area_name(area)
        role = f"{name} deciders" if name else "deciders"
        if found.unowned:
            return Routing(found.user_ids, f"nobody decides for {name} yet" if name else "admins decide", True, False)
        return Routing(found.user_ids, role)
    if target.type == "memory_item":
        domains = target.data["domain_ids"]
        curators = sorted({c for d in domains for c in curators_of(d)})
        name = _area_name(target.area_id)
        if curators:
            return Routing(curators, f"{name} curator" if name else "curator")
        return _admins(f"nobody curates {name} yet" if name else "nobody curates it yet", no_owner=True)
    if target.type == "decision_request":
        found = owners_for(target.area_id)
        if found.unowned:
            return Routing(found.user_ids, "admins decide, nobody holds this area", True, False)
        return Routing(found.user_ids, "area deciders")
    if target.type == "decision":
        if target.owner_ids:
            return Routing(list(target.owner_ids), target.owner_role)
        found = owners_for(target.area_id)
        if not found.unowned:
            return Routing(found.user_ids, "area deciders")
        return _admins("nobody decides for it yet", no_owner=True)
    if target.owner_ids:
        return Routing(list(target.owner_ids), target.owner_role)
    return _admins("nobody owns it yet", no_owner=True)


def route_for(target: Target, intent: str, area_id: str | None, caller_id: str) -> Routing:
    base = _route(target, intent, area_id)
    others = [u for u in base.user_ids if u != caller_id]
    if others:
        return replace(base, user_ids=others)
    if base.owned:
        found = owners_for(target.area_id or area_id)
        deciders = [u for u in found.user_ids if u != caller_id] if not found.unowned else []
        if deciders:
            return Routing(deciders, "area deciders")
    admins = [a for a in _admin_ids() if a != caller_id]
    return Routing(admins, "nobody else owns it", no_owner=True, owned=False)


def _display_names(ids: list[str], *, admin: bool) -> dict[str, str]:
    info = users_repo().get_info_by_ids(sorted(set(ids)))
    return {
        i: (info.get(i, {}).get("name") or (info.get(i, {}).get("email") if admin else None) or "A colleague")
        for i in ids
    }


def _is_admin(user: Any) -> bool:
    from app.auth.access import is_admin_session

    return is_admin_session(user)


def _check_rate(user_id: str) -> None:
    try:
        from app.coordination.factory import coordination

        used = coordination().incr(f"knowledge-report:{user_id}:{int(time.time() // 3600)}", ttl_s=7200)
    except Exception:  # noqa: BLE001
        return
    if used > REPORTS_PER_HOUR:
        _refund(user_id)
        raise HTTPException(status_code=429, detail={"error": "report_rate_limited"})


def _refund(user_id: str) -> None:
    try:
        from app.coordination.factory import coordination

        coordination().incr(f"knowledge-report:{user_id}:{int(time.time() // 3600)}", amount=-1, ttl_s=7200)
    except Exception:  # noqa: BLE001
        return


@router.get(
    "/route",
    response_model=ReportRouteOut,
    description="Who a report about a Knowledge item would reach, before it is sent. `intent` defaults to `wrong`; an `undecided` report with `needs_area` true waits for `area_id`. Names only, never emails (admins see emails, as elsewhere). Behind the `knowledge` switch (`404 knowledge_not_enabled` while off); `404 target_not_found` when the caller cannot read the target. Person credentials only.",
)
def report_route(
    request: Request,
    target_type: TargetType,
    target_id: str = Query(min_length=1, max_length=300),
    intent: Intent = "wrong",
    area_id: str | None = Query(default=None, max_length=200),
    user: dict = Depends(require_person_credential),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> ReportRouteOut:
    _require_knowledge()
    target = resolve_target(request, user, conn, target_type, target_id)
    intents = allowed_intents(target)
    if intent not in intents:
        raise HTTPException(status_code=422, detail={"error": "intent_not_available"})
    needs_area = intent == "undecided" and target.area_id is None
    if needs_area and area_id is None:
        return ReportRouteOut(recipients=[], no_owner=False, needs_area=True, intents=intents)
    routing = route_for(target, intent, area_id, user["id"])
    names = _display_names(routing.user_ids, admin=_is_admin(user))
    return ReportRouteOut(
        recipients=[ReportRecipient(user_id=i, name=names[i], role=routing.role) for i in routing.user_ids],
        no_owner=routing.no_owner,
        needs_area=needs_area,
        intents=intents,
    )


def _title(who: str, intent: str, name: str) -> str:
    return {
        "wrong": f"{who} reports a problem with {name}",
        "undecided": f"{who} asks for a decision about {name}",
        "define": f"{who} asks for a definition of {name}",
    }[intent]


def _event_key(key: str, intent: str, reporter: str, stored: ReportStoredAs) -> str:
    return f"{EVENT_PREFIX}{key}|{intent}|{reporter}|{stored.type}|{stored.id}"


def _notify(
    user: Any, target: Target, intent: str, note: str, recipients: list[str], key: str, stored: ReportStoredAs
) -> None:
    from app.notifications import publish_notification

    who = _display_names([user["id"]], admin=False)[user["id"]]
    for recipient in sorted(set(recipients) - {user["id"]}):
        publish_notification(
            recipient,
            {
                "kind": REPORT_KIND,
                "title": _title(who, intent, target.name),
                "body": note,
                "event_key": _event_key(key, intent, user["id"], stored),
                "url": target.url,
                "target_type": target.type,
                "target_id": target.id,
            },
        )


def _issue(request: Request, user: Any, target: Target, intent: str, note: str, kind: str) -> dict[str, Any]:
    from app.api.issues import _surface

    prefix = {"wrong": "Wrong", "define": "Definition requested"}.get(intent, "Question")
    return issue_reports_repo().create(
        title=f"{prefix}: {target.name}"[:200],
        body=note,
        kind=kind,
        created_by=user["id"],
        created_by_email=user.get("email"),
        source_surface=_surface(request),
        page_url=target.url,
        context={
            "knowledge_target": {"type": target.type, "id": target.id, "name": target.name[:200]},
            "intent": intent,
        },
    )


def _wrong(request: Request, user: Any, target: Target, note: str, routing: Routing, key: str) -> ReportStoredAs:
    notify_ids = routing.user_ids if routing.owned else []
    if target.type == "memory_item":
        try:
            signal = report_item(target.data["item"], user_id=user["id"], note=note)
        except ReportRefused as exc:
            raise HTTPException(status_code=exc.status_code, detail={"error": exc.code}) from exc
        stored = ReportStoredAs(type="memory_signal", id=str(signal["id"]))
        _notify(user, target, "wrong", note, notify_ids, key, stored)
        return stored
    if target.type == "metric":
        row = semantic_feedback_repo().create(
            question=f"Reported wrong: {target.name}"[:4000],
            metric_id=target.id,
            comment=note,
            created_by=user.get("email") or user["id"],
        )
        return ReportStoredAs(type="semantic_feedback", id=str(row["id"]))
    row = _issue(request, user, target, "wrong", note, "wrong_answer")
    stored = ReportStoredAs(type="issue_report", id=str(row["id"]))
    _notify(user, target, "wrong", note, notify_ids, key, stored)
    return stored


def _undecided(
    request: Request, user: Any, target: Target, note: str, area_id: str | None, *, asked: bool
) -> tuple[ReportStoredAs, Routing]:
    area = target.area_id or area_id
    if area is None:
        raise HTTPException(status_code=422, detail={"code": "needs_area", "needs_area": True})
    label = KIND_LABELS[target.type]
    payload: dict[str, Any] = {
        "question": (note if asked else f"What applies to this {label}?")[:500],
        "context": f"About the {label} “{target.name}”.\n\n{note}"[:4000],
        "domain_id": area,
    }
    if target.type == "decision":
        payload["review_decision_id"] = target.id
    try:
        row, _outcome = decision_requests.file_request(_caller(request, user), payload)
    except DecisionError as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code}) from exc
    return ReportStoredAs(type="decision_request", id=row["id"]), route_for(target, "undecided", area, user["id"])


def _define(request: Request, user: Any, conn: Any, target: Target, note: str) -> ReportStoredAs:
    from app.api.certification_requests import _may_see_request
    from app.instance_config import get_metric_governance_enabled
    from src.repositories.certification_requests_pg import RequestNotAuthorized, normalize_description

    if get_metric_governance_enabled():
        fields: dict[str, Any]
        if target.type == "metric":
            fields = {"metric_id": target.id}
        elif target.type == "certified_query":
            fields = {"certified_query_id": target.id}
        else:
            text = f"{note} (about the {KIND_LABELS[target.type]} “{target.name}”)"[:2000]
            fields = {"proposed_metric_description": text} if normalize_description(text) else {}
        if fields:
            try:
                outcome = certification_requests_repo().file(
                    requester_user_id=user["id"],
                    question=note,
                    authorize=lambda row: _may_see_request(user, conn, row),
                    **fields,
                )
                return ReportStoredAs(type="certification_request", id=str(outcome["request"]["id"]))
            except RequestNotAuthorized:
                pass
    row = _issue(request, user, target, "define", note, "request")
    return ReportStoredAs(type="issue_report", id=str(row["id"]))


@router.post(
    "",
    response_model=ReportOut,
    status_code=201,
    description="Report a problem with a Knowledge item, ask for a decision about it, or ask for it to be defined. `wrong` reaches the owner: a memory item's curators (the item report path, five a day), a metric's owner (a semantic feedback row), a certified query's owner or the person who decided a decision (an issue report plus a Knowledge notification). `undecided` files a decision request routed to the area's deciders; the item's own area is used, otherwise send `area_id` (`422 needs_area`). `define` files a certification request when metric governance is on, otherwise an issue request. Items nobody owns go to admins through the issue queue (`GET /api/knowledge/reports/route` says so first). `note` is optional, up to 2000 characters (a default text is stored when empty). At most 20 reports an hour per person (`429 report_rate_limited`). Behind the `knowledge` switch (`404 knowledge_not_enabled` while off); `404 target_not_found` when the caller cannot read the target. Person credentials only; agents use the existing report tools.",
)
@refreshes_admin_queue
def send_report(
    body: ReportIn,
    request: Request,
    user: dict = Depends(require_person_credential),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> ReportOut:
    _require_knowledge()
    target = resolve_target(request, user, conn, body.target_type, body.target_id)
    if body.intent not in allowed_intents(target):
        raise HTTPException(status_code=422, detail={"error": "intent_not_available"})
    if body.intent == "undecided" and target.area_id is None and body.area_id is None:
        raise HTTPException(status_code=422, detail={"code": "needs_area", "needs_area": True})
    _check_rate(user["id"])
    note = body.note or default_note(target, body.intent)
    key = uuid.uuid4().hex
    routing = route_for(target, body.intent, body.area_id, user["id"])
    try:
        if body.intent == "wrong":
            stored = _wrong(request, user, target, note, routing, key)
        elif body.intent == "undecided":
            stored, routing = _undecided(request, user, target, note, body.area_id, asked=bool(body.note))
        else:
            stored = _define(request, user, conn, target, note)
    except HTTPException as exc:
        if exc.status_code in (404, 422):
            _refund(user["id"])
        raise
    log_safe(
        user_id=user["id"],
        action="knowledge_report.sent",
        resource=f"{target.type}:{target.id}",
        params={"intent": body.intent, "stored_as": stored.type},
    )
    names = _display_names(routing.user_ids, admin=_is_admin(user))
    return ReportOut(sent_to=[names[i] for i in routing.user_ids], stored_as=stored)


class OpenReport(BaseModel):
    report_id: str
    reporter_name: str
    intent: Intent
    note: str
    created_at: datetime


class OpenReportsOut(BaseModel):
    reports: list[OpenReport]


class ResolvedOut(BaseModel):
    resolved: bool


def _parse_key(event_key: str) -> tuple[str, str, str, str, str] | None:
    if not event_key.startswith(EVENT_PREFIX):
        return None
    parts = event_key[len(EVENT_PREFIX) :].split("|")
    return (parts[0], parts[1], parts[2], parts[3], parts[4]) if len(parts) == 5 else None


@router.get(
    "/open",
    response_model=OpenReportsOut,
    description="The reports about one Knowledge item that were sent to the caller and are still open, newest first, with the reporter's name (never an email), the intent and the note. Behind the `knowledge` switch (`404 knowledge_not_enabled` while off). Person credentials only.",
)
def open_reports(
    target_type: TargetType,
    target_id: str = Query(min_length=1, max_length=300),
    user: dict = Depends(require_person_credential),
) -> OpenReportsOut:
    _require_knowledge()
    from src.repositories import notifications_inbox_repo

    found = [
        (parsed, row)
        for row in notifications_inbox_repo().open_for_target(user["id"], REPORT_KIND, target_type, target_id)
        if (parsed := _parse_key(row["event_key"])) is not None
    ]
    names = _display_names(sorted({p[2] for p, _ in found}), admin=False)
    return OpenReportsOut(
        reports=[
            OpenReport(
                report_id=parsed[0],
                reporter_name=names[parsed[2]],
                intent=parsed[1],  # type: ignore[arg-type]
                note=row.get("body") or "",
                created_at=row["created_at"],
            )
            for parsed, row in found
        ]
    )


def _item_name(target_type: str | None, target_id: str | None, title: str, who: str, intent: str) -> str:
    from src.repositories import (
        certified_queries_repo,
        company_decisions_repo,
        decision_requests_repo,
        metric_repo,
        semantic_model_repo,
    )

    try:
        found: Any = None
        if target_type == "metric":
            found = (metric_repo().get(target_id) or {}).get("display_name")
        elif target_type == "certified_query":
            found = (certified_queries_repo().get(target_id) or {}).get("title")
        elif target_type == "glossary_term":
            found = (glossary_repo().get(target_id) or {}).get("term")
        elif target_type == "semantic_model":
            found = (semantic_model_repo().get(target_id) or {}).get("name")
        elif target_type == "decision":
            found = (company_decisions_repo().get(target_id) or {}).get("title")
        elif target_type == "decision_request":
            found = (decision_requests_repo().get(target_id) or {}).get("question")
        elif target_type == "memory_item":
            found = (
                memory_items_repo().current_many([target_id], reader=MemoryReader.organisation()).get(target_id) or {}
            ).get("title")
        if found:
            return str(found)
    except Exception:
        logger.info("item name lookup failed for %s:%s", target_type, target_id, exc_info=True)
    return title.removeprefix(_title(who, intent, "")) or "the item"


def settle_report(rows: list[dict[str, Any]], resolver_id: str) -> bool:
    from app.notifications import publish_notification, resolve_notifications

    if not rows:
        return False
    event_key = rows[0]["event_key"]
    parsed = _parse_key(event_key)
    if parsed is None:
        return False
    report_id, intent, reporter, _stored_type, _stored_id = parsed
    names = _display_names([resolver_id, reporter], admin=False)
    resolve_notifications(event_key, f"Resolved by {names[resolver_id]}", by_user_id=resolver_id)
    row = rows[0]
    if reporter != resolver_id:
        item = _item_name(row.get("target_type"), row.get("target_id"), row.get("title") or "", names[reporter], intent)
        publish_notification(
            reporter,
            {
                "kind": "knowledge_report_resolved",
                "title": f"{names[resolver_id]} resolved your report about {item}",
                "event_key": f"knowledge_report_resolved:{report_id}",
                "url": row.get("url"),
                "target_type": row.get("target_type"),
                "target_id": row.get("target_id"),
            },
        )
    log_safe(
        user_id=resolver_id,
        action="knowledge_report.resolved",
        resource=f"{row.get('target_type')}:{row.get('target_id')}",
        params={"report_id": report_id},
    )
    return True


def settle_reports_for_issue(issue_id: str, resolver_id: str) -> None:
    from src.repositories import notifications_inbox_repo

    try:
        rows = notifications_inbox_repo().open_by_event_suffix(REPORT_KIND, EVENT_PREFIX, f"|issue_report|{issue_id}")
        by_report: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            by_report.setdefault(row["event_key"], []).append(row)
        for group in by_report.values():
            settle_report(group, resolver_id)
    except Exception:
        logger.warning("knowledge reports for issue %s were not settled", issue_id, exc_info=True)


def require_report_recipient(report_id: str, user: dict = Depends(require_person_credential)) -> list[dict]:
    from src.repositories import notifications_inbox_repo

    _require_knowledge()
    rows = notifications_inbox_repo().open_by_event_prefix(REPORT_KIND, f"{EVENT_PREFIX}{report_id}|")
    if not rows or not (_is_admin(user) or any(r["user_id"] == user["id"] for r in rows)):
        raise HTTPException(status_code=404, detail={"error": "report_not_found"})
    return rows


@router.post(
    "/{report_id}/resolution",
    response_model=ResolvedOut,
    description="Mark a report resolved. Only a person the report was sent to, or an admin, can. The report leaves every recipient's Inbox, the reporter is told in their Inbox updates, and an issue report stored for it is closed the same way the admin queue closes it (recorded as `issue.resolved`, its responders' Inbox items close and its participants are told); one already closed, or tracked in an external tracker, is left as it is. Closing that issue report in the admin queue settles the report the same way. Behind the `knowledge` switch (`404 knowledge_not_enabled` while off); `404 report_not_found` for anyone else or once it is resolved. Person credentials only.",
)
@refreshes_admin_queue
def resolve_report(
    report_id: str,
    user: dict = Depends(require_person_credential),
    rows: list[dict] = Depends(require_report_recipient),
) -> ResolvedOut:
    parsed = _parse_key(rows[0]["event_key"])
    if parsed is not None and parsed[3] == "issue_report" and _close_issue(parsed[4], user):
        from src.repositories import notifications_inbox_repo

        left = notifications_inbox_repo().open_by_event_prefix(REPORT_KIND, f"{EVENT_PREFIX}{report_id}|")
        if left:
            settle_report(left, user["id"])
        return ResolvedOut(resolved=True)
    if not settle_report(rows, user["id"]):
        raise HTTPException(status_code=404, detail={"error": "report_not_found"})
    return ResolvedOut(resolved=True)


def _close_issue(issue_id: str, user: dict) -> bool:
    from app.api.issues import IssueResolve, _resolve_report

    repo = issue_reports_repo()
    row = repo.get(issue_id)
    if row is None or row.get("status") == "resolved":
        return False
    try:
        _resolve_report(repo, row, user, IssueResolve(resolution_note="Resolved from Knowledge"))
    except HTTPException as exc:
        if exc.status_code != 409:
            raise
        return False
    return True

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from typing import Any, Literal

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.auth.dependencies import _get_db, require_person_or_their_agent_surface
from src.repositories import RequiresPostgresBackend, use_pg

router = APIRouter(prefix="/api/brain", tags=["brain"])

PartId = Literal["conversations", "learning", "your_brain", "answers"]
REVIEW_HREF = "/knowledge/review"
PAGE_SIZE = 200


class BrainOverviewSubPageOut(BaseModel):
    id: str
    label: str
    href: str
    count: int | None = Field(None, description="How many things the page holds for the caller; null when not counted.")
    noun: str | None = Field(None, description="What `count` counts, in the plural or singular that fits it.")


class BrainOverviewPageOut(BrainOverviewSubPageOut):
    sub_pages: list[BrainOverviewSubPageOut] = Field(default_factory=list)


class BrainOverviewPartOut(BaseModel):
    id: PartId
    label: str
    pages: list[BrainOverviewPageOut]


class BrainOverviewWaitingOut(BaseModel):
    count: int = Field(description="Everything on Needs review that waits on the caller.")
    conflicts: int = Field(description="Contradictions in company memory the caller may settle.")
    decisions: int = Field(description="Company decisions recorded in the caller's name, waiting for them to confirm.")
    questions: int = Field(description="Open decision requests in domains the caller decides for.")
    definitions: int = Field(
        description="Metrics and certified queries the caller owns that are not reviewed or out of date."
    )
    learned: int = Field(description="Company memory proposals the caller may approve.")
    href: str


class BrainOverviewDomainOut(BaseModel):
    name: str
    slug: str
    href: str
    facts: int = Field(description="Memory items of the domain the caller sees in Brain.")
    metrics: int = Field(description="Metrics of the domain the caller may read.")


class BrainOverviewScoreOut(BaseModel):
    set_id: str
    title: str
    score: int | None
    change: int | None


class BrainOverviewTotalsOut(BaseModel):
    facts: int | None = Field(None, description="Active company memory items, for everyone.")
    brain_pages: int | None = Field(None, description="Open Brain pages, in every Brain; Brain Spaces are not counted.")
    domains: int | None = Field(None, description="Memory domains.")
    proposals_waiting: int | None = Field(
        None,
        description="Open proposals only a person can move, the human-review bucket of Improvement's loop health.",
    )


class BrainOverviewAdminOut(BaseModel):
    totals: BrainOverviewTotalsOut
    brain_score: BrainOverviewScoreOut | None = Field(
        None, description="The headline Brain Score set's latest score and change; null while `brain_score` is off."
    )
    conversations_analysed: int | None = Field(
        None,
        description="Conversations session analysis has analysed; null unless the caller may read transcripts.",
    )


class BrainOverviewOut(BaseModel):
    parts: list[BrainOverviewPartOut]
    waiting: BrainOverviewWaitingOut
    domains: list[BrainOverviewDomainOut]
    admin: BrainOverviewAdminOut | None = Field(
        None,
        description="Only for an admin on a full-surface credential (a browser session or an unscoped token): "
        "numbers across all people. Null for a stack-scoped token.",
    )


def brain_home_enabled() -> bool:
    from app.instance_config import get_knowledge_enabled
    from app.switches import switch_value

    return get_knowledge_enabled() and bool(switch_value("brain_home"))


def _noun(count: int | None, one: str, many: str) -> str | None:
    if count is None:
        return None
    return one if count == 1 else many


def _page(
    page_id: str,
    label: str,
    href: str,
    count: int | None = None,
    nouns: tuple[str, str] | None = None,
    sub_pages: list[BrainOverviewSubPageOut] | None = None,
) -> BrainOverviewPageOut:
    noun = _noun(count, *nouns) if nouns else None
    return BrainOverviewPageOut(id=page_id, label=label, href=href, count=count, noun=noun, sub_pages=sub_pages or [])


def _sub(
    page_id: str, label: str, href: str, count: int | None = None, nouns: tuple[str, str] | None = None
) -> BrainOverviewSubPageOut:
    return BrainOverviewSubPageOut(
        id=page_id, label=label, href=href, count=count, noun=_noun(count, *nouns) if nouns else None
    )


def subject_slug(name: str) -> str:
    folded = "".join(c for c in unicodedata.normalize("NFD", name) if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", "-", folded).strip("-")


def _pg_count(read: Callable[[], int | None]) -> int | None:
    if not use_pg():
        return None
    try:
        return read()
    except RequiresPostgresBackend:
        return None


def _facts_reaching(user: dict) -> int | None:
    from app.api.memory_received import received_item_count

    return _pg_count(lambda: received_item_count(user))


def _notes(user: dict, person: bool) -> int | None:
    from app.api.agent_memory import MemoryWriteRefused
    from app.api.me_memory import personal_notebook
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import memory_notes_repo
    from src.sharepoint_access.manifest import readable_agent_memories
    from src.sharepoint_access.scope import read_scope_for_request
    from src.source_access.principal import is_view_as

    if not person or is_view_as(user):
        return None

    def read() -> int | None:
        try:
            notebook = personal_notebook(user, create=False)
        except MemoryWriteRefused:
            return None
        if notebook is None:
            return 0
        reader = MemoryReader.notebook_of_user(str(user["id"]))
        rows = memory_notes_repo().list(reader=reader, status="active")
        return len(readable_agent_memories([read_scope_for_request(user)], rows))

    return _pg_count(read)


def _brain_pages(user: dict) -> int | None:
    from src.brain_pages.access import reader_for
    from src.brain_pages.sync import enabled
    from src.repositories import brain_pages_repo

    if not enabled():
        return None

    def read() -> int:
        readable = reader_for(user)
        return sum(1 for key in brain_pages_repo().open_page_keys().values() if readable(key))

    return _pg_count(read)


def _models(user: dict, conn: duckdb.DuckDBPyConnection) -> int:
    from app.api.semantic_models import readable_semantic_model_rows
    from app.web.semantic_layer_view import newest_by_slug

    return len(newest_by_slug(readable_semantic_model_rows(user, conn, surface="/api/brain/overview")))


def _certified(user: dict, conn: duckdb.DuckDBPyConnection) -> list[dict[str, Any]] | None:
    from app.api.certified_queries import readable_certified_queries
    from app.instance_config import get_metric_governance_enabled

    if not get_metric_governance_enabled() or not use_pg():
        return None
    try:
        return [summary for _row, summary in readable_certified_queries(user, conn, q=None, state="all")]
    except RequiresPostgresBackend:
        return None


def _owned_metrics_waiting(user: dict) -> int:
    from app.instance_config import get_metric_governance_enabled
    from src.repositories import metric_owners_repo, metric_repo
    from src.semantic.metric_approval import approval_block

    if not get_metric_governance_enabled() or not use_pg():
        return 0
    me = str(user.get("id") or "")
    owned = {row["metric_id"] for row in metric_owners_repo().list_all() if str(row["owner_user_id"]) == me}
    if not owned:
        return 0
    waiting = 0
    for metric in metric_repo().list():
        if metric["id"] not in owned:
            continue
        state = approval_block(metric).get("state") or ""
        if state and state not in ("approved", "unavailable"):
            waiting += 1
    return waiting


def _memory_waiting(user: dict) -> tuple[int, int]:
    from src.corporate_memory.conflict_owner import is_conflict, item_domains, reached_item_ids
    from src.corporate_memory.curation import curated_domain_ids, may_approve, sees_proposal
    from src.corporate_memory.curator_queue import open_memory_proposals
    from src.corporate_memory.delivery import delivery_enabled

    if not use_pg() or not delivery_enabled():
        return 0, 0
    curated = curated_domain_ids(user)
    if curated is not None and not curated:
        return 0, 0
    proposals = open_memory_proposals(include_admin_only=curated is None)
    seen = [p for p in proposals if sees_proposal(curated, p)]
    domains = item_domains([i for p in seen for i in reached_item_ids(p)])
    decidable = [p for p in seen if may_approve(curated, p, domains)]
    conflicts = sum(1 for p in decidable if is_conflict(p))
    return conflicts, len(decidable) - conflicts


def _decisions_waiting(user: dict, person: bool) -> int:
    from app.web.nav_availability import company_decisions_available
    from src.company_decisions import service
    from src.company_decisions.rights import owned_domain_ids

    if not person or not company_decisions_available():
        return 0
    owned = owned_domain_ids(user)
    waiting = 0
    offset = 0
    while True:
        rows, more = service.list_decisions(
            user, person_credential=True, status="pending", domain_id=None, q=None, limit=PAGE_SIZE, offset=offset
        )
        waiting += sum(1 for row in rows if service.may_confirm(user, row, owned))
        if not more or not rows:
            return waiting
        offset += len(rows)


def _questions_waiting(user: dict, person: bool) -> int:
    from app.web.nav_availability import company_decisions_available
    from src.company_decisions import requests as requests_service

    if not person or not company_decisions_available():
        return 0
    caller = requests_service.caller_for(user, person_credential=True, via="web")
    scope = "all" if caller.admin else "routed"
    waiting = 0
    offset = 0
    while True:
        rows, more = requests_service.list_requests(
            caller, scope=scope, status="open", domain_id=None, q=None, limit=PAGE_SIZE, offset=offset
        )
        waiting += sum(
            1 for row in rows if requests_service.can_decide(caller, row) and row.get("pending_decision_id") is None
        )
        if not more or not rows:
            return waiting
        offset += len(rows)


def _waiting(user: dict, person: bool, certified: list[dict[str, Any]] | None) -> BrainOverviewWaitingOut:
    conflicts, learned = _memory_waiting(user)
    me = str(user.get("id") or "")
    queries = sum(
        1
        for q in certified or []
        if (q.get("owner") or {}).get("user_id") == me and (q.get("certification") or {}).get("state") != "certified"
    )
    definitions = queries + _owned_metrics_waiting(user)
    decisions = _decisions_waiting(user, person)
    questions = _questions_waiting(user, person)
    return BrainOverviewWaitingOut(
        count=conflicts + decisions + questions + definitions + learned,
        conflicts=conflicts,
        decisions=decisions,
        questions=questions,
        definitions=definitions,
        learned=learned,
        href=REVIEW_HREF,
    )


def _domains(topics: list[Any]) -> list[BrainOverviewDomainOut]:
    by_area: dict[str, list[Any]] = {}
    for topic in topics:
        if topic.area:
            by_area.setdefault(topic.area, []).append(topic)
    out = []
    for name, group in by_area.items():
        facts = {m for t in group for m in t.memory}
        metrics = {d for t in group for d in t.definitions if d.startswith("def:metric:")}
        slug = subject_slug(name)
        out.append(
            (
                len(group),
                BrainOverviewDomainOut(
                    name=name, slug=slug, href=f"/knowledge/subjects/{slug}", facts=len(facts), metrics=len(metrics)
                ),
            )
        )
    return [domain for _size, domain in sorted(out, key=lambda pair: (-pair[0], pair[1].name))]


def _score(user: dict) -> BrainOverviewScoreOut | None:
    from app.switches import switch_value
    from src.brain_score import service

    if not switch_value("brain_score") or not use_pg():
        return None
    try:
        found = service.summary(user)
    except RequiresPostgresBackend:
        return None
    if found is None:
        return None
    return BrainOverviewScoreOut(
        set_id=found["set_id"], title=found["title"], score=found["score"], change=found["change"]
    )


def _passes(gate: Callable[..., Any], user: dict, conn: duckdb.DuckDBPyConnection) -> bool:
    try:
        gate(user=user, conn=conn)
    except HTTPException:
        return False
    return True


def _conversations_analysed(user: dict, conn: duckdb.DuckDBPyConnection) -> int | None:
    from app.auth.super_admin import require_transcript_access
    from app.instance_config import get_session_analysis_config
    from src.repositories import session_facets_repo

    if get_session_analysis_config() is None or not _passes(require_transcript_access, user, conn):
        return None
    return _pg_count(lambda: int(session_facets_repo().count_rows(None)))


def _proposals_waiting_on_person() -> int:
    from src.corporate_memory.loop_health import PERSON, review_work

    return int(review_work()[PERSON]["count"])


def _admin_block(user: dict, conn: duckdb.DuckDBPyConnection) -> BrainOverviewAdminOut:
    from src.brain_pages.sync import enabled as brain_pages_enabled
    from src.corporate_memory.delivery import delivery_enabled
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import brain_pages_repo, memory_domains_repo, memory_items_repo

    memory_on = delivery_enabled()
    totals = BrainOverviewTotalsOut(
        facts=_pg_count(lambda: len(memory_items_repo().list_active_for_delivery(reader=MemoryReader.organisation())))
        if memory_on
        else None,
        brain_pages=_pg_count(lambda: len(brain_pages_repo().open_page_keys())) if brain_pages_enabled() else None,
        domains=_pg_count(lambda: len(memory_domains_repo().list(limit=10_000))),
        proposals_waiting=_pg_count(_proposals_waiting_on_person) if memory_on else None,
    )
    return BrainOverviewAdminOut(
        totals=totals, brain_score=_score(user), conversations_analysed=_conversations_analysed(user, conn)
    )


def build_overview(
    user: dict, conn: duckdb.DuckDBPyConnection, *, person: bool, admin: bool, admin_pages: bool
) -> BrainOverviewOut:
    from app.api.knowledge_topics import visible_knowledge
    from app.chat.user_memory import user_memory_page_visible
    from app.switches import switch_value
    from src.brain_pages.learned import enabled as learned_enabled
    from src.corporate_memory.delivery import delivery_enabled

    topics, definitions = visible_knowledge(user, conn)
    metrics = sum(1 for key in definitions if key.startswith("def:metric:"))
    terms = sum(1 for key in definitions if key.startswith("def:term:"))
    certified = _certified(user, conn)
    waiting = _waiting(user, person, certified)
    facts = _facts_reaching(user)
    brain_pages = _brain_pages(user)

    learning = []
    if learned_enabled():
        learning.append(_page("learned", "What the Brain learned", "/brain/learned"))
    learning.append(_page("review", "Needs review", REVIEW_HREF, waiting.count, ("waiting for you", "waiting for you")))

    memory_subs = []
    if brain_pages is not None:
        memory_subs.append(
            _sub("brain_pages", "Brain pages", "/artifacts?origin=brain", brain_pages, ("Brain page", "Brain pages"))
        )
    memory_subs.append(_sub("all_facts", "All facts", "/knowledge/all"))
    if delivery_enabled():
        memory_subs.append(
            _sub("facts_that_reach_you", "Facts that reach you", "/memory/items", facts, ("fact", "facts"))
        )

    semantic_subs = [
        _sub("metrics", "Metrics", "/knowledge/definitions?kind=Metric", metrics, ("metric", "metrics")),
        _sub("terms", "Terms", "/knowledge/definitions?kind=Term", terms, ("term", "terms")),
        _sub("models", "Models", "/knowledge/definitions?kind=Model", _models(user, conn), ("model", "models")),
    ]
    if certified is not None:
        semantic_subs.append(
            _sub(
                "certified_queries",
                "Certified queries",
                "/knowledge/definitions?kind=Certified%20query",
                len(certified),
                ("certified query", "certified queries"),
            )
        )

    your_brain = [_page("map", "Map", "/knowledge/map")]
    if user_memory_page_visible(user):
        your_brain.append(_page("my_memory", "My memory", "/settings/memory", _notes(user, person), ("note", "notes")))
    your_brain.append(
        _page("company_memory", "Company memory", "/knowledge/memory", facts, ("fact", "facts"), memory_subs)
    )
    your_brain.append(
        _page(
            "semantic_layer",
            "Semantic layer",
            "/knowledge/definitions",
            metrics + terms,
            ("definition", "definitions"),
            semantic_subs,
        )
    )
    your_brain.extend(
        [
            _page("data", "Data you can query", "/library?view=data"),
            _page("skills", "Your skills", "/marketplace?view=skills"),
            _page("documents", "Documents", "/library?view=files"),
        ]
    )

    answers = []
    if admin_pages and switch_value("brain_score"):
        answers.append(_page("brain_score", "Brain Score", "/knowledge/score"))

    return BrainOverviewOut(
        parts=[
            BrainOverviewPartOut(id="conversations", label="Conversations", pages=[]),
            BrainOverviewPartOut(id="learning", label="Learning", pages=learning),
            BrainOverviewPartOut(id="your_brain", label="Your Brain", pages=your_brain),
            BrainOverviewPartOut(id="answers", label="Answers", pages=answers),
        ],
        waiting=waiting,
        domains=_domains(topics),
        admin=_admin_block(user, conn) if admin else None,
    )


@router.get(
    "/overview",
    response_model=BrainOverviewOut,
    description="Your Brain: what the caller's Brain holds, in the caller's reach, part by part (Conversations, "
    "Learning, Your Brain, Answers). Each page has its id, label and link, and a count with its noun where one "
    "exists (company memory facts that reach the caller, their notes, metrics, terms, models, certified queries, "
    "Brain pages). `waiting` counts what waits on the caller on Needs review, `domains` lists the domains the "
    "caller sees with their facts and metrics, and `admin` (admins on a full-surface credential only) adds totals "
    "across all people, the headline Brain Score while `brain_score` is on and, for a caller who may read "
    "transcripts, the conversations analysed. Behind the `brain_home` "
    "switch and `knowledge` (`404 brain_home_disabled` while off). A person's own sign-in, token, chat or "
    "connector.",
)
def brain_overview(
    request: Request,
    user: dict = Depends(require_person_or_their_agent_surface),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> BrainOverviewOut:
    from app.auth.access import require_admin, require_admin_all_surface
    from src.company_decisions.rights import holds_person_credential

    if not brain_home_enabled():
        raise HTTPException(
            status_code=404,
            detail={"error": "brain_home_disabled", "message": "Brain home is switched off on this instance."},
        )
    person = holds_person_credential(user, getattr(request.state, "token_payload", None))
    return build_overview(
        user,
        conn,
        person=person,
        admin=_passes(require_admin_all_surface, user, conn),
        admin_pages=_passes(require_admin, user, conn),
    )

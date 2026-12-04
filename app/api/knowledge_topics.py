from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

import duckdb
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth.dependencies import _get_db, require_person_credential
from src.knowledge_topics import Area, Decision, Definition, Memory, TopicShape, build_topics, for_viewer
from src.semantic.metric_names import metric_reader_name

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/knowledge", tags=["knowledge"])

PAGE_SIZE = 1000


class KnowledgeTopicOut(BaseModel):
    id: str
    name: str
    area: str | None
    family: bool
    related: list[str]
    definitions: list[str]
    answers: list[str]
    decisions: list[str]
    memory: list[str]


class KnowledgeTopicsOut(BaseModel):
    topics: list[KnowledgeTopicOut]


def _paged(fetch: Callable[[int], list[dict[str, Any]]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    while True:
        page = fetch(len(out))
        out.extend(page)
        if len(page) < PAGE_SIZE:
            return out


def _key(kind: str, ident: str) -> str:
    return f"def:{kind}:{ident}"


def _definitions(user: dict, conn: duckdb.DuckDBPyConnection | None) -> tuple[list[Definition], set[str]]:
    from app.api.glossary import glossary_term_filter
    from app.api.metrics import _first_inaccessible_table
    from src.rbac import get_accessible_tables
    from src.repositories import glossary_repo, metric_repo

    out: list[Definition] = []
    visible: set[str] = set()
    accessible = get_accessible_tables(user, conn)
    allowed = None if accessible is None else set(accessible)
    for m in metric_repo().list():
        key = _key("metric", m["id"])
        out.append(
            Definition(
                key=key,
                kind="metric",
                name=metric_reader_name(m),
                synonyms=tuple(
                    dict.fromkeys(
                        s.replace("_", " ")
                        for s in [*(m.get("synonyms") or []), m.get("name") or "", m["id"].rsplit("/", 1)[-1]]
                        if s
                    )
                ),
                category=m.get("category"),
            )
        )
        if _first_inaccessible_table(m, allowed) is None:
            visible.add(key)
    term_visible = glossary_term_filter(user)
    for t in _paged(lambda offset: glossary_repo().list(limit=PAGE_SIZE, offset=offset)):
        key = _key("term", t["id"])
        out.append(
            Definition(key=key, kind="term", name=t["term"], see_also=tuple(t.get("see_also") or ()), term_id=t["id"])
        )
        if term_visible is None or term_visible(t):
            visible.add(key)
    try:
        from app.api.certified_queries import _Reach
        from src.repositories import certified_queries_repo

        reach = _Reach(user, conn)
        for q in certified_queries_repo().list_active():
            key = _key("query", q["id"])
            out.append(Definition(key=key, kind="query", name=q.get("title") or q["id"]))
            if reach.readable(q["sql"]):
                visible.add(key)
    except Exception:
        logger.debug("certified queries unavailable for topics", exc_info=True)
    return out, visible


def _area_names() -> tuple[list[Area], dict[str, str]]:
    from src.repositories import memory_domains_repo

    rows = memory_domains_repo().list(limit=10_000)
    return [Area(name=d["name"], slug=d["slug"]) for d in rows], {d["id"]: d["name"] for d in rows}


def _decisions(user: dict, names: dict[str, str]) -> tuple[list[Decision], set[str], dict[str, list[str]]]:
    from app.web.nav_availability import company_decisions_available
    from src.company_decisions import service
    from src.repositories import company_decisions_repo

    if not company_decisions_available():
        return [], set(), {}
    rows = _paged(
        lambda offset: company_decisions_repo().list_visible(
            statuses=["active", "pending"],
            domain_id=None,
            q=None,
            limit=PAGE_SIZE,
            offset=offset,
            admin=True,
            reach_domain_ids=None,
            reach_domainless=True,
            owned_domain_ids=set(),
            party_user_id=None,
        )
    )
    visible: set[str] = set()
    offset = 0
    while True:
        page, more = service.list_decisions(
            user, person_credential=True, status="all", domain_id=None, q=None, limit=200, offset=offset
        )
        visible.update(r["id"] for r in page)
        if not more or not page:
            break
        offset += len(page)
    out = [Decision(id=r["id"], title=r["title"], area=names.get(r.get("domain_id") or "")) for r in rows]
    return out, visible, {}


def _memory(user: dict, names: dict[str, str]) -> tuple[list[Memory], set[str]]:
    from app.api.knowledge_memory import all_items, visible_item_ids
    from src.corporate_memory.conflict_owner import contradicted_item_ids, is_conflict
    from src.corporate_memory.curator_queue import open_memory_proposals
    from src.corporate_memory.delivery import delivery_enabled
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import improvement_proposals_repo
    from src.repositories.memory_items_pg import ItemFilter

    if not delivery_enabled():
        return [], set()
    reader = MemoryReader.organisation()
    items = all_items(ItemFilter(status="active", visible_domain_ids=None))
    ids = [i["id"] for i in items]
    pairs: dict[str, set[str]] = {}
    for proposal in open_memory_proposals(include_admin_only=False):
        if not is_conflict(proposal):
            continue
        sides = list(contradicted_item_ids(proposal))
        for a in sides:
            pairs.setdefault(a, set()).update(b for b in sides if b != a)
    settles = improvement_proposals_repo().retire_decisions_for_items(ids, reader=reader) if ids else {}
    out = [
        Memory(
            id=i["id"],
            title=i.get("title") or "",
            area=next((names[d] for d in (i.get("domain_ids") or []) if d in names), None),
            conflicts_with=tuple(sorted(pairs.get(i["id"], ()))),
            settled_by=(settles.get(i["id"]) or [(None, None)])[0][0],
        )
        for i in items
    ]
    return out, visible_item_ids(user)


@router.get(
    "/topics",
    response_model=KnowledgeTopicsOut,
    description="The topics in Knowledge: each business concept with the definitions, ready answers, decisions and memory items that belong to it. Topics are grouped once from everything in Knowledge, so they stay the same across viewers, but each viewer gets only what they may see: a topic lists only visible items, is named, addressed and given a subject from those items alone (a topic named after something hidden is renamed from what is visible), links only to topics the viewer has, and topics with nothing visible are left out. Behind the `knowledge` switch (`404 knowledge_not_enabled` while off). Person credentials only.",
)
def list_knowledge_topics(
    user: dict = Depends(require_person_credential),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> KnowledgeTopicsOut:
    from app.instance_config import get_knowledge_enabled

    if not get_knowledge_enabled():
        raise HTTPException(status_code=404, detail="knowledge_not_enabled")
    seen, _ = visible_knowledge(user, conn)
    return KnowledgeTopicsOut(
        topics=[
            KnowledgeTopicOut(
                id=t.id,
                name=t.name,
                area=t.area,
                family=t.family,
                related=t.related,
                definitions=t.definitions,
                answers=t.answers,
                decisions=t.decisions,
                memory=t.memory,
            )
            for t in seen
        ]
    )


def visible_knowledge(user: dict, conn: duckdb.DuckDBPyConnection | None) -> tuple[list[TopicShape], set[str]]:
    from src.repositories import use_pg

    definitions, defs_visible = _definitions(user, conn)
    areas: list[Area] = []
    names: dict[str, str] = {}
    decisions: list[Decision] = []
    decisions_visible: set[str] = set()
    memory: list[Memory] = []
    memory_visible: set[str] = set()
    if use_pg():
        areas, names = _area_names()
        decisions, decisions_visible, _ = _decisions(user, names)
        memory, memory_visible = _memory(user, names)
    settles: dict[str, list[str]] = {}
    for m in memory:
        if m.settled_by:
            settles.setdefault(m.settled_by, []).append(m.id)
    decisions = [Decision(id=d.id, title=d.title, area=d.area, settles=tuple(settles.get(d.id, ()))) for d in decisions]
    shapes = build_topics(definitions, decisions, memory, areas)
    seen = for_viewer(
        shapes,
        definitions,
        decisions,
        memory,
        areas,
        definitions_seen=defs_visible,
        decisions_seen=decisions_visible,
        memory_seen=memory_visible,
    )
    return seen, defs_visible

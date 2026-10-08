from __future__ import annotations

import sqlalchemy as sa

from src.db_pg import get_engine
from src.models.knowledge import KnowledgeItem, KnowledgeItemDomain, MemoryDomain
from src.repositories import memory_items_repo


_GROUP_PREFIX = "group:"


def _title(row) -> str:
    return " ".join(str(row.title or "").split())


def _statement(row) -> str:
    return str(row.content or "").strip() or _title(row)


def _audience(raw: str | None) -> str | None:
    if raw is None or raw == "all":
        return "all"
    if raw.startswith(_GROUP_PREFIX) and raw[len(_GROUP_PREFIX) :].strip():
        return raw
    return None


def _item_kwargs(row, audience: str, domain_ids: list[str]) -> dict:
    return {
        "item_id": row.id,
        "title": _title(row) or row.id,
        "statement": _statement(row),
        "entities": [str(e) for e in (row.entities or [])],
        "audience": audience,
        "domain_ids": domain_ids,
        "provenance": "legacy",
        "proposal_id": None,
        "created_by": row.source_user,
        "legacy_required": bool(row.is_required),
    }


def _shared_approved(legacy: sa.Table) -> sa.ColumnElement[bool]:
    return sa.and_(
        legacy.c.status == "approved",
        sa.or_(legacy.c.is_personal.is_(False), legacy.c.is_personal.is_(None)),
    )


def _domain_map(conn: sa.Connection, item_ids: list[str]) -> dict[str, list[str]]:
    links = KnowledgeItemDomain.__table__
    domain_rows = MemoryDomain.__table__
    domains: dict[str, list[str]] = {}
    for item_id, domain_id in conn.execute(
        sa.select(links.c.item_id, links.c.domain_id)
        .select_from(links.join(domain_rows, links.c.domain_id == domain_rows.c.id))
        .where(links.c.item_id.in_(item_ids), domain_rows.c.deleted_at.is_(None))
        .order_by(links.c.domain_id)
    ):
        domains.setdefault(item_id, []).append(domain_id)
    return domains


def _import_batch(items, rows, domains: dict[str, list[str]], counts: dict[str, int]) -> None:
    existing = items.existing_ids([row.id for row in rows])
    for row in rows:
        if row.id in existing:
            counts["skipped_existing"] += 1
            continue
        audience = _audience(row.audience)
        if audience is None:
            counts["skipped_unknown_audience"] += 1
            continue
        try:
            items.create_item(**_item_kwargs(row, audience, domains.get(row.id, [])))
        except ValueError as exc:
            if not str(exc).startswith("unknown_domain:"):
                raise
            items.create_item(**_item_kwargs(row, audience, []))
        counts["imported"] += 1


def _out_of_sync(conn: sa.Connection, legacy: sa.Table, candidates: list[str], batch_size: int) -> list[str]:
    stale: list[str] = []
    for start in range(0, len(candidates), batch_size):
        chunk = candidates[start : start + batch_size]
        query = sa.select(legacy.c.id).where(legacy.c.id.in_(chunk), _shared_approved(legacy))
        still_approved = {r[0] for r in conn.execute(query)}
        stale.extend(item_id for item_id in chunk if item_id not in still_approved)
    return stale


def import_legacy_items(*, batch_size: int = 500) -> dict:
    items = memory_items_repo()
    legacy = KnowledgeItem.__table__
    counts = {"imported": 0, "skipped_existing": 0, "skipped_unknown_audience": 0}
    engine = get_engine()
    with engine.connect() as conn:
        skipped_personal = int(
            conn.execute(
                sa.select(sa.func.count())
                .select_from(legacy)
                .where(legacy.c.status == "approved", legacy.c.is_personal.is_(True))
            ).scalar()
            or 0
        )
    last_id: str | None = None
    while True:
        page = sa.select(legacy).where(_shared_approved(legacy)).order_by(legacy.c.id).limit(batch_size)
        if last_id is not None:
            page = page.where(legacy.c.id > last_id)
        with engine.connect() as conn:
            rows = conn.execute(page).all()
            domains = _domain_map(conn, [row.id for row in rows]) if rows else {}
        if not rows:
            break
        _import_batch(items, rows, domains, counts)
        last_id = rows[-1].id
    candidates = items.unrevised_legacy_ids()
    with engine.connect() as conn:
        out_of_sync = _out_of_sync(conn, legacy, candidates, batch_size)
    return {
        "imported": counts["imported"],
        "skipped_existing": counts["skipped_existing"],
        "skipped_personal": skipped_personal,
        "skipped_unknown_audience": counts["skipped_unknown_audience"],
        "retired_out_of_sync": items.retire_unrevised_legacy(out_of_sync),
    }

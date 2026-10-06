from __future__ import annotations

import sqlalchemy as sa

from src.db_pg import get_engine
from src.models.knowledge import KnowledgeItem, KnowledgeItemDomain, MemoryDomain
from src.repositories import memory_items_repo


def _statement(row) -> str:
    content = " ".join(str(row.content or "").split())
    return content or " ".join(str(row.title or "").split())


def _audience(raw: str | None) -> str:
    return raw if raw and raw.startswith("group:") else "all"


def _item_kwargs(row, domain_ids: list[str]) -> dict:
    return {
        "item_id": row.id,
        "title": " ".join(str(row.title or "").split()) or row.id,
        "statement": _statement(row),
        "entities": [str(e) for e in (row.entities or [])],
        "audience": _audience(row.audience),
        "domain_ids": domain_ids,
        "provenance": "legacy",
        "proposal_id": None,
        "created_by": row.source_user,
        "legacy_required": bool(row.is_required),
    }


def import_legacy_items(*, batch_size: int = 500) -> dict:
    items = memory_items_repo()
    legacy = KnowledgeItem.__table__
    links = KnowledgeItemDomain.__table__
    domain_rows_table = MemoryDomain.__table__
    imported = skipped_existing = 0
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
        rows = conn.execute(
            sa.select(legacy)
            .where(
                legacy.c.status == "approved", sa.or_(legacy.c.is_personal.is_(False), legacy.c.is_personal.is_(None))
            )
            .order_by(legacy.c.id)
        ).all()
        domains: dict[str, list[str]] = {}
        for item_id, domain_id in conn.execute(
            sa.select(links.c.item_id, links.c.domain_id)
            .select_from(links.join(domain_rows_table, links.c.domain_id == domain_rows_table.c.id))
            .where(domain_rows_table.c.deleted_at.is_(None))
            .order_by(links.c.domain_id)
        ):
            domains.setdefault(item_id, []).append(domain_id)
    for start in range(0, len(rows), batch_size):
        batch = rows[start : start + batch_size]
        existing = items.existing_ids([row.id for row in batch])
        for row in batch:
            if row.id in existing:
                skipped_existing += 1
                continue
            try:
                items.create_item(**_item_kwargs(row, domains.get(row.id, [])))
            except ValueError as exc:
                if not str(exc).startswith("unknown_domain:"):
                    raise
                items.create_item(**_item_kwargs(row, []))
            imported += 1
    return {"imported": imported, "skipped_existing": skipped_existing, "skipped_personal": skipped_personal}

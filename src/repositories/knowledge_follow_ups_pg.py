"""Postgres-only repository for ``knowledge_item_follow_ups`` (spec 2026-09-16 §2.1).

No DuckDB sibling (A3 PG-first ratchet); ``knowledge_follow_ups_repo()``
raises ``RequiresPostgresBackend`` on the frozen backend. The visibility
predicate in :meth:`match` is the one ``KnowledgePgRepository.list_items``
applies — audience NULL/'all'/one of the caller's ``group:`` tokens, or an
item in a granted memory domain — so a follow-up is never served where its
item would not be.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_DOMAIN_SEP = "\x1f"

#: Statuses an admin has taken out of circulation. Mirrors
#: ``app.api.memory.WITHDRAWN_STATUSES`` (pinned equal by
#: tests/test_knowledge_follow_ups_withdrawn_ratchet.py): a required item that
#: was later revoked or rejected keeps ``is_required`` but must not be served,
#: exactly as the memory bundle refuses it.
WITHDRAWN_STATUSES = frozenset({"revoked", "rejected"})


def _as_list(v) -> list:
    if v is None:
        return []
    if isinstance(v, list):
        return v
    try:
        parsed = json.loads(v)
    except (TypeError, ValueError):
        return []
    return parsed if isinstance(parsed, list) else []


def _as_dict(v) -> dict | None:
    if v is None:
        return None
    if isinstance(v, dict):
        return v
    try:
        parsed = json.loads(v)
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


class KnowledgeFollowUpsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @staticmethod
    def _row(r) -> dict[str, Any]:
        d = dict(r)
        d["applies_to"] = _as_list(d.get("applies_to"))
        d["evidence"] = _as_dict(d.get("evidence"))
        return d

    def list_for_items(self, item_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
        """Follow-ups of every item in ``item_ids``, keyed by item id in
        position order. An item with none is not a key."""
        if not item_ids:
            return {}
        keys, params = [], {}
        for i, iid in enumerate(item_ids):
            keys.append(f":i{i}")
            params[f"i{i}"] = iid
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT id, item_id, position, text, applies_to, source, evidence, created_by, "
                        "created_at, updated_at FROM knowledge_item_follow_ups "
                        f"WHERE item_id IN ({','.join(keys)}) ORDER BY item_id, position"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        out: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            out.setdefault(r["item_id"], []).append(self._row(r))
        return out

    def replace_for_item(
        self,
        item_id: str,
        follow_ups: list[dict[str, Any]],
        *,
        created_by: str | None,
        source: str = "authored",
    ) -> int:
        """Replace-all: positions follow list order, ``[]`` clears. Returns
        the number of rows written."""
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("DELETE FROM knowledge_item_follow_ups WHERE item_id = :item_id"), {"item_id": item_id}
            )
            for position, fu in enumerate(follow_ups):
                conn.execute(
                    sa.text(
                        "INSERT INTO knowledge_item_follow_ups "
                        "(id, item_id, position, text, applies_to, source, evidence, created_by, created_at, updated_at) "
                        "VALUES (:id, :item_id, :position, :text, CAST(:applies_to AS JSONB), :source, "
                        "CAST(:evidence AS JSONB), :created_by, :now, :now)"
                    ),
                    {
                        "id": str(uuid.uuid4()),
                        "item_id": item_id,
                        "position": position,
                        "text": str(fu["text"]).strip(),
                        "applies_to": json.dumps(list(fu.get("applies_to") or [])),
                        "source": fu.get("source") or source,
                        "evidence": json.dumps(fu["evidence"]) if fu.get("evidence") is not None else None,
                        "created_by": created_by,
                        "now": now,
                    },
                )
        return len(follow_ups)

    def match(
        self,
        refs: list[str],
        *,
        user_groups: list[str] | None,
        granted_domains: list[str] | None,
        limit: int = 10,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """Offerable follow-ups whose ``applies_to`` overlaps ``refs``, best first:
        item confidence, then overlap count, then item recency. Offerable means
        the item is approved or required AND not withdrawn (revoked/rejected).
        ``offset`` pages the ranking so a caller whose own filters (reach,
        repeats) reject the leaders can keep walking instead of giving up.

        ``user_groups``/``granted_domains`` of ``None`` means a privileged
        viewer (no visibility filter); a list — even an empty one — applies
        the bundle's own predicate.
        """
        if not refs:
            return []
        ref_keys, params = [], {"limit": limit, "offset": max(0, int(offset))}
        for i, ref in enumerate(refs):
            ref_keys.append(f":r{i}")
            params[f"r{i}"] = ref
        ref_list = ",".join(ref_keys)
        w_keys = []
        for i, st in enumerate(sorted(WITHDRAWN_STATUSES)):
            w_keys.append(f":w{i}")
            params[f"w{i}"] = st
        where = [
            # Offerable = approved, or required — but never withdrawn: revoke
            # and reject flip the status and leave ``is_required`` in place.
            f"k.status NOT IN ({','.join(w_keys)})",
            "(k.status = 'approved' OR k.is_required = TRUE)",
            "(k.is_personal = FALSE OR k.is_personal IS NULL)",
            f"f.applies_to ?| CAST(ARRAY[{ref_list}] AS TEXT[])",
        ]
        if user_groups is not None:
            visibility = ["k.audience IS NULL", "k.audience = 'all'"]
            if user_groups:
                g_keys = []
                for i, g in enumerate(user_groups):
                    g_keys.append(f":g{i}")
                    params[f"g{i}"] = g
                visibility.append(f"k.audience IN ({','.join(g_keys)})")
            if granted_domains:
                d_keys = []
                for i, d in enumerate(granted_domains):
                    d_keys.append(f":d{i}")
                    params[f"d{i}"] = d
                visibility.append(
                    "EXISTS (SELECT 1 FROM knowledge_item_domains kid WHERE kid.item_id = k.id "
                    f"AND kid.domain_id IN ({','.join(d_keys)}))"
                )
            where.append("(" + " OR ".join(visibility) + ")")
        sql = (
            "SELECT f.id, f.item_id, f.position, f.text, f.applies_to, f.source, f.evidence, f.created_by, "
            "f.created_at, f.updated_at, k.title AS item_title, k.confidence AS item_confidence, "
            "k.status AS item_status, "
            "(SELECT COUNT(*) FROM jsonb_array_elements_text(f.applies_to) AS e(val) "
            f"WHERE e.val IN ({ref_list})) AS overlap, "
            "COALESCE((SELECT string_agg(md.name, :sep ORDER BY md.name) FROM knowledge_item_domains kid "
            "JOIN memory_domains md ON md.id = kid.domain_id WHERE kid.item_id = k.id), '') AS domain_names "
            "FROM knowledge_item_follow_ups f JOIN knowledge_items k ON k.id = f.item_id "
            "WHERE " + " AND ".join(where) + " "
            "ORDER BY k.confidence DESC NULLS LAST, overlap DESC, k.updated_at DESC NULLS LAST, f.position ASC, f.id ASC "
            "LIMIT :limit OFFSET :offset"
        )
        params["sep"] = _DOMAIN_SEP
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), params).mappings().all()
        out = []
        for r in rows:
            d = self._row(r)
            names = d.pop("domain_names", "") or ""
            d["domains"] = [n for n in names.split(_DOMAIN_SEP) if n]
            d["overlap"] = int(d.get("overlap") or 0)
            out.append(d)
        return out

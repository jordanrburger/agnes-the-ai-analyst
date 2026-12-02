from __future__ import annotations

import threading
import time
from collections.abc import Iterable, Mapping
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from src.facts.typed_filters import Condition, misfit
from src.facts.typed_values import Declared, declared_attributes, parse_value

SWITCH = "graph_typed_values"
_TTL_S = 60.0
_lock = threading.Lock()
_cache: dict[str, Any] = {"at": 0.0, "value": None}
Declarations = tuple[dict[str, dict[str, Declared]], dict[str, dict[str, Declared]]]


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def _load_models() -> list[dict[str, Any]]:
    from src.repositories import semantic_model_repo
    from src.repositories.graph_resolution_pg import ontology_models_from_rows
    from src.semantic.effective import effective_rows

    return ontology_models_from_rows(effective_rows(semantic_model_repo().list_all()))


def declarations() -> Declarations:
    now = time.monotonic()
    with _lock:
        cached = _cache["value"]
        if cached is not None and now - _cache["at"] < _TTL_S:
            return cached
    value = declared_attributes(_load_models())
    with _lock:
        _cache.update(at=now, value=value)
    return value


def clear_cache() -> None:
    with _lock:
        _cache.update(at=0.0, value=None)


def declared_for(kind: str, subject_type: str | None, key: str) -> Declared | None:
    nodes, edges = declarations()
    table = nodes if kind == "fact" else edges
    if subject_type:
        return table.get(subject_type, {}).get(key)
    found = {by_type[key] for by_type in table.values() if key in by_type}
    return found.pop() if len(found) == 1 else None


def require_declared(condition: Condition, key: str, subject_type: str | None, *, kind: str) -> Declared:
    declared = declared_for(kind, subject_type, key)
    if declared is None or not condition.fits(declared):
        where = f"on `{subject_type}`" if subject_type else "on every type that has it"
        raise ValueError(misfit(condition, key, declared, where))
    return declared


def value_rows(
    *,
    claim_id: str,
    kind: str,
    subject_type: str | None,
    attrs: Mapping[str, Any],
    declared: Declarations,
) -> list[dict[str, Any]]:
    nodes, edges = declared
    by_key = (nodes if kind == "fact" else edges).get(subject_type or "", {})
    rows: list[dict[str, Any]] = []
    for key, spec in by_key.items():
        if key not in attrs:
            continue
        for parsed in parse_value(attrs[key], spec):
            rows.append(
                {
                    "claim_id": claim_id,
                    "key": key,
                    "ord": parsed.ord,
                    "num": parsed.num,
                    "day": parsed.day,
                    "at": parsed.at,
                    "unit": parsed.unit,
                    "item": parsed.item,
                }
            )
    return rows


_INSERT = sa.text(
    "INSERT INTO claim_values (claim_id, key, ord, num, day, at, unit, item) "
    "VALUES (:claim_id, :key, :ord, :num, :day, :at, :unit, :item) "
    "ON CONFLICT (claim_id, key, ord) DO NOTHING"
)


def write(conn: Connection, rows: Iterable[dict[str, Any]]) -> int:
    batch = list(rows)
    if batch:
        conn.execute(_INSERT, batch)
    return len(batch)


def write_for_claim(
    conn: Connection, *, claim_id: str, fact_id: str | None, edge_id: str | None, attrs: Mapping[str, Any] | None
) -> int:
    if not attrs or not enabled():
        return 0
    declared = declarations()
    kind = "fact" if fact_id else "edge"
    by_type = declared[0] if kind == "fact" else declared[1]
    if not any(key in attrs for keys in by_type.values() for key in keys):
        return 0
    table = "nodes" if kind == "fact" else "edges"
    subject_type = conn.execute(
        sa.text(f"SELECT type FROM {table} WHERE id = :id"), {"id": fact_id or edge_id}
    ).scalar_one_or_none()
    rows = value_rows(claim_id=claim_id, kind=kind, subject_type=subject_type, attrs=attrs, declared=declared)
    return write(conn, rows)


_CLAIMS_WITH_TYPE = (
    "SELECT c.id, c.fact_id, c.attrs, COALESCE(n.type, e.type) AS subject_type FROM claims c "
    "LEFT JOIN nodes n ON n.id = c.fact_id LEFT JOIN edges e ON e.id = c.edge_id "
)


def _rewrite(conn: Connection, claims: Iterable[Any], declared: Declarations) -> tuple[int, int]:
    batch = list(claims)
    if not batch:
        return 0, 0
    conn.execute(sa.text("DELETE FROM claim_values WHERE claim_id = ANY(:ids)"), {"ids": [r["id"] for r in batch]})
    rows: list[dict[str, Any]] = []
    for claim in batch:
        attrs = claim["attrs"] if isinstance(claim["attrs"], Mapping) else {}
        rows.extend(
            value_rows(
                claim_id=claim["id"],
                kind="fact" if claim["fact_id"] else "edge",
                subject_type=claim["subject_type"],
                attrs=attrs,
                declared=declared,
            )
        )
    return len(batch), write(conn, rows)


def refresh_claims(conn: Connection, claim_ids: Iterable[str]) -> int:
    ids = sorted({claim_id for claim_id in claim_ids if claim_id})
    if not ids or not enabled():
        return 0
    claims = (
        conn.execute(sa.text(_CLAIMS_WITH_TYPE + "WHERE c.id = ANY(:ids) ORDER BY c.id FOR UPDATE OF c"), {"ids": ids})
        .mappings()
        .all()
    )
    return _rewrite(conn, claims, declarations())[1]


def rebuild(engine: Any, *, batch_size: int = 5000, after: str | None = None) -> dict[str, Any]:
    declared = declarations()
    claims_seen = 0
    rows_written = 0
    cursor = after or ""
    while True:
        with engine.begin() as conn:
            batch = (
                conn.execute(
                    sa.text(_CLAIMS_WITH_TYPE + "WHERE c.id > :after ORDER BY c.id LIMIT :limit FOR UPDATE OF c"),
                    {"after": cursor, "limit": batch_size},
                )
                .mappings()
                .all()
            )
            if not batch:
                break
            seen, written = _rewrite(conn, batch, declared)
        claims_seen += seen
        rows_written += written
        cursor = batch[-1]["id"]
    return {"claims": claims_seen, "values": rows_written}

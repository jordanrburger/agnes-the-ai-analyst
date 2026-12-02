from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from src import graph_typed_values
from src.facts import typed_filters
from src.sharepoint_access import attr_projection

_ORDER = "ORDER BY COALESCE(v.match_tier, 3), COALESCE(v.alias_len, 0), v.subject_id"
_COLUMNS = """SELECT v.subject_id, v.subject_type, v.is_revealed, v.match_tier, v.alias_len,
                       COALESCE(cnt.claim_count, 0) AS claim_count,
                       COALESCE(al.aliases, '[]'::jsonb) AS aliases,
                       COALESCE(sa.attrs, '{}'::jsonb) AS attrs"""
_JOINS = """LEFT JOIN counts cnt ON cnt.subject_id = v.subject_id
                LEFT JOIN aliases al ON al.subject_id = v.subject_id
                LEFT JOIN subject_attrs sa ON sa.subject_id = v.subject_id"""


@dataclass(frozen=True)
class SearchPlan:
    narrowing: str
    page: str
    exact_indexes: tuple[int, ...] = ()


def candidate_ids(index: int, matches: str) -> str:
    return (
        f"SELECT nc.fact_id FROM claim_values cv JOIN claims nc ON nc.id = cv.claim_id "
        f"WHERE cv.key = :fkey{index} AND {matches}"
    )


def plan(
    filters: Mapping[str, Any],
    *,
    subject_type: str | None,
    params: dict[str, Any],
    with_status: bool,
    projection: Callable[[bool], str],
) -> SearchPlan:
    typed_on = graph_typed_values.enabled()
    exact: list[str] = []
    flags: list[str] = []
    narrowing: list[str] = []
    exact_indexes: list[int] = []
    for index, (key, value) in enumerate(filters.items()):
        params[f"fkey{index}"] = str(key)
        conditions = typed_filters.from_search_value(value) if typed_on else None
        if conditions is None:
            params[f"fval{index}"] = json.dumps(value)
            exact_indexes.append(index)
            match = f"ap.key = :fkey{index} AND ap.n_distinct = 1 AND ap.single_value = CAST(:fval{index} AS JSONB)"
            exact.append(f"EXISTS (SELECT 1 FROM attr_proj ap WHERE ap.subject_id = v.subject_id AND {match})")
            flags.append(f"v.subject_id IN (SELECT ap.subject_id FROM attr_proj ap WHERE {match})")
            continue
        flags.append(
            f"v.subject_id IN (SELECT ap.subject_id FROM attr_proj ap WHERE ap.key = :fkey{index} AND ap.n_distinct = 1)"
        )
        for position, condition in enumerate(conditions):
            declared = graph_typed_values.require_declared(condition, str(key), subject_type, kind="fact")
            bind = f"fval{index}_{position}"
            params[bind] = condition.param(declared)
            matches = condition.sql("cv", bind, declared)
            flags.append(
                f"v.subject_id IN (SELECT w.subject_id FROM winning w "
                f"JOIN claim_values cv ON cv.claim_id = w.claim_id AND cv.key = w.key "
                f"WHERE w.key = :fkey{index} AND {matches})"
            )
            narrowing.append(candidate_ids(index, matches))
    if not narrowing:
        filter_sql = ("AND " + " AND ".join(exact)) if exact else ""
        return SearchPlan(
            "",
            f"""target_ids AS (
                SELECT subject_id, is_revealed AS revealed FROM visible
            ),
            {projection(True)},
            results AS (
                {_COLUMNS}
                FROM visible v
                {_JOINS}
                WHERE TRUE {filter_sql}
                {_ORDER}
                LIMIT :limit_plus_one
            )""",
            tuple(exact_indexes),
        )
    attrs = ",\n".join(attr_projection.attr_ctes(with_status=with_status, with_claim_id=True))
    return SearchPlan(
        "".join(f" AND f.id IN ({clause})" for clause in narrowing),
        f"""{attrs},
            paged AS MATERIALIZED (
                SELECT v.* FROM (
                    SELECT v.*, ({" AND ".join(flags)}) AS passes FROM visible v
                ) v
                WHERE v.passes
                {_ORDER}
                LIMIT :limit_plus_one
            ),
            target_ids AS (
                SELECT subject_id, is_revealed AS revealed FROM paged
            ),
            {projection(False)},
            results AS (
                {_COLUMNS}
                FROM paged v
                {_JOINS}
            )""",
        tuple(exact_indexes),
    )

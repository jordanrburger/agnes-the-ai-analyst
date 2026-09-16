"""Projections of a registry table that more than one surface has to agree on.

`/catalog/t/{id}` built these inline. They moved here when the chat's citation
panel started answering "what IS this table?" beside an answer (#2258): a
panel that listed different columns from the page it links to would be two
answers to one question, and the difference would be invisible until it
mattered — an access policy that hides a column on the page but not in the
panel is a leak, not a cosmetic drift.
"""

from __future__ import annotations

import logging
from typing import Any

import duckdb

logger = logging.getLogger(__name__)


def table_columns(
    conn: duckdb.DuckDBPyConnection,
    user: dict,
    table_id: str,
    table: dict[str, Any],
) -> list[dict[str, Any]]:
    """`[{name, type, nullable, masked?}, …]` for ``table``, as this caller
    may see them.

    Three layers, in order, exactly as `/catalog/t/{id}` has always applied
    them:

    1. ``table_profiles`` — a cheap read of what the last profiler pass saw.
    2. Schema introspection, when there is no profile row (never synced, or
       the profile was wiped). Through `build_schema`, the RBAC- and
       policy-aware wrapper `/api/v2/schema` uses, never
       `build_schema_uncached` — which by its own docstring skips BOTH.
       Best-effort: any failure (parquet missing, BQ creds absent) leaves the
       list empty and the caller shows its "run a sync" empty state.
    3. The table's access policy (§11). The profile-derived list is UNFILTERED
       raw schema — `table_profiles` is computed from the physical table
       regardless of any later-attached policy — so an EXCLUDE'd column's name
       would otherwise survive into a column list for a non-admin even after
       layer 2 started using the effective-schema-aware `build_schema`. One
       filter here closes both paths at once, and it fails CLOSED: a
       resolution problem suppresses the whole list rather than risk showing a
       name this caller cannot read.

    Note what is NOT here: `profile_repo()` also carries
    min/max/sample_values/top_values (§11's "sharper leak"), and no caller of
    this function forwards them, because this function never returns them.
    The surfaces that DO serve that stats payload are
    `app/api/catalog.py`'s `GET /profile/{id}` and `POST /profile/{id}/refresh`,
    gated separately.
    """
    from app.api.v2_schema import build_schema
    from connectors.bigquery.access import get_bq_access
    from src.access_policy import effective_schema
    from src.repositories import profile_repo

    columns: list[dict[str, Any]] = []
    try:
        prof = profile_repo().get(table_id)
        if prof:
            for col in prof.get("columns") or []:
                columns.append(
                    {
                        "name": col.get("name"),
                        "type": col.get("type"),
                        "nullable": col.get("nullable", True),
                    }
                )
    except Exception:
        logger.warning("could not load profile for %s", table_id, exc_info=True)

    if not columns:
        try:
            # `get_bq_access()`, not `BqAccess()`. The bare constructor
            # requires `projects` and has ALWAYS raised TypeError here — so
            # this fallback, swallowed by the except below, has never once
            # produced a column. Every table with no `table_profiles` row
            # showed an empty column list on `/catalog/t/{id}` and nobody saw
            # why, because the failure only ever reached a WARNING log.
            # `get_bq_access` resolves the configured projects and, on an
            # instance with no BigQuery at all, returns a stub that raises
            # only if a BQ table is actually reached — so a local or
            # materialized table introspects fine either way.
            sch = build_schema(conn, user, table_id, bq=get_bq_access())
            for col in sch.get("columns") or []:
                columns.append(
                    {
                        "name": col.get("name"),
                        "type": col.get("type"),
                        "nullable": col.get("nullable", True),
                    }
                )
        except PermissionError:
            # TODO(#2258 follow-up): two gates disagree, and only in classic
            # stack mode. The callers of this helper authorize a table on
            # "admin OR a grant on ANY parent Data Package OR can_access_table";
            # `build_schema` re-checks with `can_access_table` alone, which is
            # STACK-gated. With `features.stack_auto_membership` ON (the
            # default since Wave 0) the two coincide — the stack is required ∪
            # available, so a granted package is in it. With the explicit
            # classic opt-out the stack is required ∪ SUBSCRIBED-available, so
            # a caller holding an unsubscribed optional grant is authorized by
            # the page and refused here, and an unprofiled table shows an empty
            # column list to someone who may read it. (Devin Review on #2472.)
            #
            # Deliberately NOT fixed here. The fix is to decide which gate
            # governs a table read and make the other agree — either the page
            # stops treating a bare package grant as access in classic mode, or
            # `build_schema` learns to take an authorization already made. The
            # second means a bypass parameter on a security boundary in a
            # subsystem this change does not own, which is not something to add
            # under review pressure for a non-default configuration. Fails
            # CLOSED meanwhile: no columns, never someone else's.
            logger.warning(
                "schema introspection for %s refused by can_access_table though the caller was authorized "
                "upstream — classic stack mode with an unsubscribed package grant; showing no columns",
                table_id,
            )
        except Exception:
            logger.warning("schema introspection fallback failed for %s", table_id, exc_info=True)

    if table.get("access_policy_sql"):
        try:
            effective_cols = effective_schema(table_id, user)
        except Exception:
            logger.warning(
                "effective-schema check failed for policied table %s; suppressing columns",
                table_id,
                exc_info=True,
            )
            return []
        if effective_cols is not None:
            by_name = {c["name"]: c for c in effective_cols if not c.get("hidden")}
            columns = [
                {**c, "masked": by_name[c["name"]].get("masked", False)} for c in columns if c["name"] in by_name
            ]

    return columns

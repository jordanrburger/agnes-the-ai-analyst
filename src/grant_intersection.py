"""Set-intersection of users' grants, per ResourceType.

NEVER applies the Admin god-mode short-circuit (SR-1): each side's
contribution is its real grant set from _allowed_ids_for_user.
"""
from __future__ import annotations

from typing import Optional

import duckdb

from app.resource_types import ResourceType


def compute_viewer_intersection(
    owner_user_id: str,
    viewer_user_id: str,
    conn: Optional[duckdb.DuckDBPyConnection] = None,
) -> dict[str, frozenset[str]]:
    """``owner ∩ viewer`` reach per ResourceType — the authority of a hosted
    data app querying Agnes AS ITS VIEWER (``DataAppViewerPrincipal``).

    Both sides are bounded on purpose. The viewer never exceeds their own
    grants (the point of viewer mode). The viewer never exceeds the OWNER's
    grants either: the app is owner-authored code that sees every response,
    so a better-privileged viewer would otherwise be a lens the owner could
    use to read tables the owner cannot. No admin short-circuit on either
    side (SR-1): an Admin viewer contributes only their explicit grants.

    Fail-closed like its sibling: an unknown user on either side -> ``{}``;
    a type where either side is empty is dropped. When owner and viewer are
    the same identity the reach is computed once.
    """
    if not owner_user_id or not viewer_user_id:
        return {}
    from src.agent_scope_intersection import reach_resolver
    from src.repositories import users_repo

    ids = [owner_user_id] if owner_user_id == viewer_user_id else [owner_user_id, viewer_user_id]
    for uid in ids:
        if not users_repo().get_by_id(uid):
            return {}  # unknown identity -> fail closed

    reach_of = reach_resolver(conn)

    result: dict[str, frozenset[str]] = {}
    for rt in ResourceType:
        acc: Optional[frozenset[str]] = None
        for uid in ids:
            reach = reach_of(uid, rt.value)
            acc = reach if acc is None else (acc & reach)
            if not acc:
                break
        if acc:
            result[rt.value] = acc
    return result

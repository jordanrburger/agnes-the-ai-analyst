from __future__ import annotations

from typing import Any

from src.data_apps.spec import RESERVED_SLUGS, SLUG_RE

SLUG_EXISTS = "slug_exists"
SLUG_IN_TRASH = "slug_in_trash"
INVALID_SLUG = "invalid_slug"
RESERVED_SLUG = "reserved_slug"


def slug_format_refusal(slug: str) -> str | None:
    if not SLUG_RE.match(slug):
        return INVALID_SLUG
    if slug in RESERVED_SLUGS:
        return RESERVED_SLUG
    return None


def slug_conflict(
    slug: str,
    *,
    repo: Any,
    viewer_id: str | None = None,
    viewer_is_admin: bool = False,
) -> str | None:
    holder = repo.get_by_slug(slug, include_trashed=True)
    if holder is None:
        return None
    if holder.get("trashed_at") is not None and (
        viewer_is_admin or (viewer_id and holder["owner_user_id"] == viewer_id)
    ):
        return SLUG_IN_TRASH
    return SLUG_EXISTS

"""Who may put per-reader ("viewer") live data in front of readers.

``viewer`` mode runs every query as the reader and hands the rows to the
author's JavaScript, so it is limited to authors an Admin approved: members
of one seeded group, :data:`AUTHORS_GROUP` (managed in ``/admin/access`` like
any group — it is NOT an auto-membership group), plus every Admin.

Two rules, both checked against CURRENT membership (never cached):

1. switching an artifact to ``viewer`` needs the caller approved
   (``403 viewer_data_author_not_approved``, :func:`require_approved_author`);
2. viewer data is served for a version only while the person who PUBLISHED
   that version is approved (:func:`version_author_approved`). An Editor can
   publish versions, and an agent publishes as its human owner — so the code
   the rows reach was always written under an approved person's name.
   Removing someone from the group holds the data of their versions at once.

The group is a system group (``is_system``) because it is looked up by name:
renaming or deleting it would silently turn the rule off. It is seeded by
migration ``0157`` and re-ensured lazily here.
"""

from __future__ import annotations

import logging

from src.artifacts.errors import ArtifactError

log = logging.getLogger(__name__)

AUTHORS_GROUP = "Artifact live-data authors"
AUTHORS_GROUP_DESCRIPTION = (
    "System: may publish artifacts whose live data runs as each reader (viewer mode). Admins always may."
)


def authors_group_id() -> str | None:
    """The group's id, creating it (as a system group) if it is missing."""
    from src.repositories import user_groups_repo

    try:
        row = user_groups_repo().ensure_system(AUTHORS_GROUP, AUTHORS_GROUP_DESCRIPTION)
    except Exception:
        log.exception("artifacts: could not ensure the %r group", AUTHORS_GROUP)
        return None
    return str(row["id"]) if row else None


def is_approved_author(user_id: str | None) -> bool:
    """Whether ``user_id`` is an active account in the Admin group or
    :data:`AUTHORS_GROUP`. Direct membership, not ``is_user_admin``: the
    question is about the PUBLISHER, whoever happens to be asking, so a
    view-as session of the caller must not change the answer. Fails closed."""
    if not user_id:
        return False
    from app.auth.super_admin import is_super_admin_in_mode
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    try:
        user = users_repo().get_by_id(str(user_id))
        if user is None or not bool(user.get("active", True)) or user.get("deactivated_at"):
            return False
        groups = set(user_group_members_repo().list_groups_for_user(str(user_id)))
        admin = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)
        super_admin = is_super_admin_in_mode(str(user_id))
    except Exception:
        log.exception("artifacts: could not resolve live-data author approval for %s", user_id)
        return False
    if (admin and admin["id"] in groups) or super_admin:
        return True
    authors = authors_group_id()
    return bool(authors) and authors in groups


def version_author(version: dict) -> str | None:
    """The person a version's code is attributed to: its publisher (for an
    agent-published version, the agent's human owner — what the service
    records as ``author_user_id``)."""
    author = version.get("author_user_id")
    return str(author) if author else None


def version_author_approved(version: dict) -> bool:
    return is_approved_author(version_author(version))


def not_approved_error() -> ArtifactError:
    return ArtifactError(
        "viewer_data_author_not_approved",
        403,
        "per-reader live data is limited to authors an Admin approved",
        hint=f"ask an Admin to add you to the “{AUTHORS_GROUP}” group",
    )


def require_approved_author(user_id: str | None) -> None:
    if not is_approved_author(user_id):
        raise not_approved_error()


__all__ = [
    "AUTHORS_GROUP",
    "authors_group_id",
    "is_approved_author",
    "not_approved_error",
    "require_approved_author",
    "version_author",
    "version_author_approved",
]

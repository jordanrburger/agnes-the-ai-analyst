"""Re-converge the data-package-ids and knowledge-follow-ups lineages.

Empty by design — a merge revision carries NO schema change. It exists
because two branches each extended the chain in parallel from the same
parent (``0122_session_facets``), both numbered ``0123``:

- ``0123_data_apps_data_package_ids`` — issue #2554, ``data_apps.
  data_package_ids``
- ``0123_knowledge_item_follow_ups`` — main's own concurrent addition

With two heads, ``alembic upgrade head`` refuses ("Multiple head revisions
are present for given argument 'head'"). Naming both as ``down_revision``
re-converges the graph: each branch's revision keeps its own identity and
order, and everything after this point chains onto a single head again. A
database already stamped at EITHER head upgrades cleanly. Same precedent as
``0102_merge_users_kind_fts`` and ``0107_merge_access_policy_revs``.

The two lineages touch disjoint tables — ``data_apps`` on this side,
``knowledge_item_follow_ups`` (or similar) on main's — so the order they
converge in changes nothing.

Revision ID: 0124_merge_data_package_ids_and_knowledge_follow_ups
Revises: 0123_data_apps_data_package_ids, 0123_knowledge_item_follow_ups
Create Date: 2026-09-17
"""

from __future__ import annotations

from collections.abc import Sequence

revision: str = "0124_merge_data_package_ids_and_knowledge_follow_ups"
down_revision: str | Sequence[str] | None = (
    "0123_data_apps_data_package_ids",
    "0123_knowledge_item_follow_ups",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Merge point only — no schema change."""


def downgrade() -> None:
    """Merge point only — no schema change."""

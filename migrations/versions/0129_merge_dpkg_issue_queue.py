"""Re-converge the data-package-ids and issue-send-queue lineages.

Empty by design — a merge revision carries NO schema change. Both
``0125_merge_pkgids_issue_ext`` (this branch's own re-convergence, one step
back) and ``0128_issue_comment_queue_index`` (the tip of main's concurrent
issue-send-queue chain) share ``0124_issue_reports_external`` as a parent, so
merging main left two heads again. Naming both as ``down_revision``
re-converges the graph once more. Same precedent as
``0102_merge_users_kind_fts`` and this branch's own
``0124_merge_dpids_kb_followups`` / ``0125_merge_pkgids_issue_ext`` steps back.

Kept short — ``alembic_version.version_num`` is ``VARCHAR(32)``
(0124_merge_data_package_ids_and_knowledge_follow_ups broke CI on this exact
mistake earlier in this same branch's history).

Revision ID: 0129_merge_dpkg_issue_queue
Revises: 0125_merge_pkgids_issue_ext, 0128_issue_comment_queue_index
Create Date: 2026-09-18
"""

from __future__ import annotations

from collections.abc import Sequence

revision: str = "0129_merge_dpkg_issue_queue"
down_revision: str | Sequence[str] | None = (
    "0125_merge_pkgids_issue_ext",
    "0128_issue_comment_queue_index",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Merge point only — no schema change."""


def downgrade() -> None:
    """Merge point only — no schema change."""

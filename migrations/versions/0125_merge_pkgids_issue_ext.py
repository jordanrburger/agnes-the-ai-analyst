"""Re-converge the data-package-ids-merge and issue-reports-external lineages.

Empty by design — a merge revision carries NO schema change. Both
``0124_merge_dpids_kb_followups`` (this branch's own re-convergence of the
``0123_data_apps_data_package_ids`` / ``0123_knowledge_item_follow_ups``
fork) and ``0124_issue_reports_external`` (main's concurrent addition) share
``0123_knowledge_item_follow_ups`` as a parent, so merging left two heads
again. Naming both as ``down_revision`` re-converges the graph once more.
Same precedent as ``0102_merge_users_kind_fts`` and this branch's own
``0124_merge_dpids_kb_followups`` one step back.

Kept short — ``alembic_version.version_num`` is ``VARCHAR(32)``
(0124_merge_data_package_ids_and_knowledge_follow_ups broke CI on this exact
mistake earlier in this same branch's history).

Revision ID: 0125_merge_pkgids_issue_ext
Revises: 0124_merge_dpids_kb_followups, 0124_issue_reports_external
Create Date: 2026-09-17
"""

from __future__ import annotations

from collections.abc import Sequence

revision: str = "0125_merge_pkgids_issue_ext"
down_revision: str | Sequence[str] | None = (
    "0124_merge_dpids_kb_followups",
    "0124_issue_reports_external",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Merge point only — no schema change."""


def downgrade() -> None:
    """Merge point only — no schema change."""

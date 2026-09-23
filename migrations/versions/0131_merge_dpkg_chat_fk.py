"""Re-converge the data-package-ids and chat-feedback-session-fk lineages.

Empty by design — a merge revision carries NO schema change. Both
``0130_merge_dpkg_sync_state`` (this branch's own re-convergence, one step
back) and ``0130_chat_feedback_session_fk`` (main's concurrent addition)
share ``0129_sync_state_key_kind`` as a parent, so merging main left two
heads again. Naming both as ``down_revision`` re-converges the graph once
more. Same precedent as ``0102_merge_users_kind_fts`` and this branch's own
``0124_merge_dpids_kb_followups`` / ``0125_merge_pkgids_issue_ext`` /
``0129_merge_dpkg_issue_queue`` / ``0130_merge_dpkg_sync_state`` steps back.

Kept short — ``alembic_version.version_num`` is ``VARCHAR(32)``
(0124_merge_data_package_ids_and_knowledge_follow_ups broke CI on this exact
mistake earlier in this same branch's history).

Revision ID: 0131_merge_dpkg_chat_fk
Revises: 0130_merge_dpkg_sync_state, 0130_chat_feedback_session_fk
Create Date: 2026-09-19
"""

from __future__ import annotations

from collections.abc import Sequence

revision: str = "0131_merge_dpkg_chat_fk"
down_revision: str | Sequence[str] | None = (
    "0130_merge_dpkg_sync_state",
    "0130_chat_feedback_session_fk",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Merge point only — no schema change."""


def downgrade() -> None:
    """Merge point only — no schema change."""

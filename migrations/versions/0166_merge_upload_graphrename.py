"""Re-converge the chat-upload-visibility and graph-vocabulary-rename lineages.

Empty by design — a merge revision carries NO schema change.
``0165_merge_chatuploads_schedresp`` (this branch's own re-convergence, one
step back) and ``0165_graph_vocabulary_rename`` (main's concurrent addition)
both branch off ``0164_sched_response_format``, so merging main left two
heads again. Naming both as ``down_revision`` re-converges the graph once
more. Same precedent as ``0132_merge_dpkg_issue_extkey`` and its
predecessors.

Revision ID: 0166_merge_upload_graphrename
Revises: 0165_merge_chatuploads_schedresp, 0165_graph_vocabulary_rename
Create Date: 2026-09-25
"""

from __future__ import annotations

from collections.abc import Sequence

revision: str = "0166_merge_upload_graphrename"
down_revision: str | Sequence[str] | None = (
    "0165_merge_chatuploads_schedresp",
    "0165_graph_vocabulary_rename",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Merge point only — no schema change."""


def downgrade() -> None:
    """Merge point only — no schema change."""

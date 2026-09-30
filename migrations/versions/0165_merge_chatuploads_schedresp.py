"""Re-converge the chat-upload-visibility and scheduled-response-format lineages.

Empty by design — a merge revision carries NO schema change.
``0164_chat_upload_visibility`` (this branch, TEAG-212) and
``0164_sched_response_format`` (main's concurrent addition) both branch off
``0163_artifact_code_review_reruns``, so merging main left two heads. Naming
both as ``down_revision`` re-converges the graph. Same precedent as
``0132_merge_dpkg_issue_extkey`` and its predecessors.

Revision ID: 0165_merge_chatuploads_schedresp
Revises: 0164_chat_upload_visibility, 0164_sched_response_format
Create Date: 2026-09-25
"""

from __future__ import annotations

from collections.abc import Sequence

revision: str = "0165_merge_chatuploads_schedresp"
down_revision: str | Sequence[str] | None = (
    "0164_chat_upload_visibility",
    "0164_sched_response_format",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Merge point only — no schema change."""


def downgrade() -> None:
    """Merge point only — no schema change."""

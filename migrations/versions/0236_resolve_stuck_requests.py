"""Inbox: resolve access-request rows left open before their notices were closed automatically.

Revision ID: 0236_resolve_stuck_requests
Revises: 0235_rewrite_inbox_row_wording
Create Date: 2026-10-08
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0236_resolve_stuck_requests"
down_revision: str | Sequence[str] | None = "0235_rewrite_inbox_row_wording"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OPEN = "n.kind = 'artifact_access_request' AND n.target_type = 'artifact_access_request' AND n.resolved_at IS NULL"


def upgrade() -> None:
    op.execute(
        "UPDATE notifications n SET resolved_at = now(), resolution = 'Artifact deleted' "
        f"WHERE {_OPEN} AND NOT EXISTS ("
        "SELECT 1 FROM artifact_access_requests r JOIN artifacts a ON a.id = r.artifact_id WHERE r.id = n.target_id)"
    )
    op.execute(
        "UPDATE notifications n SET resolved_at = now(), "
        "resolution = CASE r.status "
        "WHEN 'approved' THEN 'Approved by ' || COALESCE(NULLIF(d.name, ''), d.email, 'someone') "
        "WHEN 'declined' THEN 'Declined by ' || COALESCE(NULLIF(d.name, ''), d.email, 'someone') "
        "WHEN 'resolved' THEN 'They already had access' "
        "ELSE 'No longer needed' END, "
        "resolved_by = CASE WHEN r.status IN ('approved', 'declined') THEN r.decided_by END "
        "FROM artifact_access_requests r LEFT JOIN users d ON d.id = r.decided_by "
        f"WHERE r.id = n.target_id AND {_OPEN} AND r.status <> 'pending'"
    )
    op.execute(
        "UPDATE notifications n SET resolved_at = now(), resolution = 'Artifact moved to the bin' "
        "FROM artifact_access_requests r JOIN artifacts a ON a.id = r.artifact_id "
        f"WHERE r.id = n.target_id AND {_OPEN} AND a.status = 'trashed'"
    )


def downgrade() -> None:
    pass

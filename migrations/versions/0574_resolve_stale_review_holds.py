from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0574_resolve_stale_review_holds"
down_revision: str | Sequence[str] | None = "0573_evidence_kept_reason"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NUMBER = "CAST(substring(n.event_key from ':([0-9]+):[a-z_]+$') AS integer)"
_OPEN = (
    "n.kind = 'artifact_code_review' AND n.target_type = 'artifact' AND n.resolved_at IS NULL "
    "AND n.event_key ~ ':[0-9]+:[a-z_]+$'"
)


def upgrade() -> None:
    op.execute(
        "UPDATE notifications n SET resolved_at = now(), resolution = 'Version deleted' "
        f"WHERE {_OPEN} AND NOT EXISTS ("
        f"SELECT 1 FROM artifact_versions v WHERE v.artifact_id = n.target_id AND v.number = {_NUMBER})"
    )
    op.execute(
        "UPDATE notifications n SET resolved_at = now(), resolution = 'A newer version was approved' "
        f"WHERE {_OPEN} AND EXISTS ("
        "SELECT 1 FROM artifact_versions v WHERE v.artifact_id = n.target_id "
        f"AND v.code_review_state = 'approved' AND v.number > {_NUMBER})"
    )


def downgrade() -> None:
    pass

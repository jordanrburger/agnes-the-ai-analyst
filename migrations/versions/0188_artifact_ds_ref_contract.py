from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0188_artifact_ds_ref_contract"
down_revision: str | None = "0187_artifact_form_responses"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PARSED = """
WITH parsed AS (
    SELECT artifact_id, number, reserved_at,
           split_part(btrim(design_system_ref), '@', 1) AS ref,
           split_part(btrim(design_system_ref), '@', 2)::integer AS version
    FROM artifact_versions
    WHERE design_system_ref IS NOT NULL
      AND btrim(design_system_ref) ~ '^[A-Za-z0-9_-]{1,64}@[0-9]{1,9}$'
)
"""

_RESOLVE_ID_REFS = _PARSED + """
UPDATE artifact_versions AS v
SET design_system_ref = d.id || '@' || p.version,
    design_system_ref_state = 'resolved'
FROM parsed AS p
JOIN design_systems AS d ON d.id = p.ref
JOIN design_system_versions AS dv ON dv.design_system_id = d.id AND dv.number = p.version
WHERE v.artifact_id = p.artifact_id AND v.number = p.number
"""

_RESOLVE_SLUG_REFS = _PARSED + """
UPDATE artifact_versions AS v
SET design_system_ref = d.id || '@' || p.version,
    design_system_ref_state = 'resolved'
FROM parsed AS p
JOIN design_systems AS d ON d.slug = p.ref
JOIN design_system_versions AS dv ON dv.design_system_id = d.id AND dv.number = p.version
WHERE v.artifact_id = p.artifact_id AND v.number = p.number
  AND v.design_system_ref_state IS NULL
  AND d.created_at <= p.reserved_at
"""

_MARK_UNRESOLVED = """
UPDATE artifact_versions
SET design_system_ref_state = 'unresolved'
WHERE design_system_ref IS NOT NULL AND design_system_ref_state IS NULL
"""

_MIRROR_HEAD = """
UPDATE artifacts AS a
SET design_system_ref = (
    SELECT v.design_system_ref FROM artifact_versions AS v
    WHERE v.artifact_id = a.id AND v.number = a.head_version
)
"""


def upgrade() -> None:
    op.add_column("artifact_versions", sa.Column("design_system_ref_state", sa.String(), nullable=True))
    op.create_check_constraint(
        "ck_artifact_versions_design_system_ref_state",
        "artifact_versions",
        "design_system_ref_state IS NULL OR design_system_ref_state IN ('resolved', 'unresolved')",
    )
    op.execute(_RESOLVE_ID_REFS)
    op.execute(_RESOLVE_SLUG_REFS)
    op.execute(_MARK_UNRESOLVED)
    op.execute(_MIRROR_HEAD)


def downgrade() -> None:
    op.drop_constraint("ck_artifact_versions_design_system_ref_state", "artifact_versions", type_="check")
    op.drop_column("artifact_versions", "design_system_ref_state")

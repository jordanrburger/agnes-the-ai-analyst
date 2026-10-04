from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0188_artifact_ds_ref_contract"
down_revision: str | None = "0187_artifact_form_responses"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_RESOLVE_SLUG_REFS = """
UPDATE artifact_versions AS v
SET design_system_ref = d.id || '@' || split_part(v.design_system_ref, '@', 2),
    design_system_ref_state = 'resolved'
FROM design_systems AS d
WHERE v.design_system_ref IS NOT NULL
  AND v.design_system_ref NOT LIKE 'ds\\_%'
  AND d.slug = split_part(v.design_system_ref, '@', 1)
  AND d.created_at <= v.reserved_at
  AND EXISTS (
      SELECT 1 FROM design_system_versions AS dv
      WHERE dv.design_system_id = d.id
        AND dv.number::text = split_part(v.design_system_ref, '@', 2)
  )
"""

_RESOLVE_ID_REFS = """
UPDATE artifact_versions AS v
SET design_system_ref_state = 'resolved'
WHERE v.design_system_ref LIKE 'ds\\_%'
  AND EXISTS (
      SELECT 1 FROM design_system_versions AS dv
      WHERE dv.design_system_id = split_part(v.design_system_ref, '@', 1)
        AND dv.number::text = split_part(v.design_system_ref, '@', 2)
  )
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
    op.execute(_RESOLVE_SLUG_REFS)
    op.execute(_RESOLVE_ID_REFS)
    op.execute(_MARK_UNRESOLVED)
    op.execute(_MIRROR_HEAD)


def downgrade() -> None:
    op.drop_constraint("ck_artifact_versions_design_system_ref_state", "artifact_versions", type_="check")
    op.drop_column("artifact_versions", "design_system_ref_state")

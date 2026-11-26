"""Every table profile belongs to one registered table

Revision ID: 0664_table_profile_owner
Revises: 0663_chat_admin_changes
Create Date: 2026-11-26
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0664_table_profile_owner"
down_revision: str | Sequence[str] | None = "0663_chat_admin_changes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FK_NAME = "fk_table_profiles_table_registry"

_DROP_SHARED_KEYS = """
DELETE FROM table_profiles p
 WHERE EXISTS (SELECT 1 FROM table_registry r WHERE r.id = p.table_id)
   AND EXISTS (SELECT 1 FROM table_registry r WHERE r.name = p.table_id AND r.id <> p.table_id)
"""

_REKEY_NAMED_ROWS = """
UPDATE table_profiles p
   SET table_id = owner.id
  FROM (SELECT name, min(id) AS id FROM table_registry GROUP BY name HAVING count(*) = 1) owner
 WHERE p.table_id = owner.name
   AND NOT EXISTS (SELECT 1 FROM table_registry r WHERE r.id = p.table_id)
   AND NOT EXISTS (SELECT 1 FROM table_profiles kept WHERE kept.table_id = owner.id)
"""

_DROP_UNOWNED = """
DELETE FROM table_profiles p
 WHERE NOT EXISTS (SELECT 1 FROM table_registry r WHERE r.id = p.table_id)
"""


def upgrade() -> None:
    op.execute(sa.text(_DROP_SHARED_KEYS))
    op.execute(sa.text(_REKEY_NAMED_ROWS))
    op.execute(sa.text(_DROP_UNOWNED))
    op.create_foreign_key(FK_NAME, "table_profiles", "table_registry", ["table_id"], ["id"], ondelete="CASCADE")


def downgrade() -> None:
    op.drop_constraint(FK_NAME, "table_profiles", type_="foreignkey")

"""A manager confirms a correction report about someone on their team.

The downgrade copies every manager confirmation (`confirmed_by`, `confirmed_at`, per correction id) into
`directory_downgrade_stash` before it drops the two columns. The upgrade writes them back onto the same
corrections and skips one that was deleted while the database was rolled back.

Revision ID: 0571_correction_manager_confirm
Revises: 0570_directory_source_kinds
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0571_correction_manager_confirm"
down_revision: str | None = "0570_directory_source_kinds"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ENSURE_STASH = """
CREATE TABLE IF NOT EXISTS directory_downgrade_stash (
    field varchar NOT NULL, key varchar NOT NULL, value jsonb, PRIMARY KEY (field, key)
)
"""

STASH_DOWNGRADE = """
INSERT INTO directory_downgrade_stash (field, key, value)
SELECT 'correction_confirm', c.id,
       jsonb_build_object('confirmed_by', c.confirmed_by, 'confirmed_at', c.confirmed_at)
FROM directory_corrections c WHERE c.confirmed_by IS NOT NULL
ON CONFLICT (field, key) DO UPDATE SET value = EXCLUDED.value
"""

RESTORE_FROM_STASH = """
UPDATE directory_corrections c
SET confirmed_by = s.value ->> 'confirmed_by',
    confirmed_at = (s.value ->> 'confirmed_at')::timestamptz
FROM directory_downgrade_stash s
WHERE s.field = 'correction_confirm' AND s.key = c.id
"""

CLEAR_STASH = "DELETE FROM directory_downgrade_stash WHERE field = 'correction_confirm'"

DROP_STASH_IF_EMPTY = """
DO $$
BEGIN
    IF to_regclass('directory_downgrade_stash') IS NOT NULL THEN
        IF NOT EXISTS (SELECT 1 FROM directory_downgrade_stash) THEN
            DROP TABLE directory_downgrade_stash;
        END IF;
    END IF;
END $$
"""


def upgrade() -> None:
    op.execute("ALTER TABLE directory_corrections ADD COLUMN confirmed_by varchar, ADD COLUMN confirmed_at timestamptz")
    bind = op.get_bind()
    if bind.exec_driver_sql("SELECT to_regclass('directory_downgrade_stash')").scalar() is not None:
        op.execute(RESTORE_FROM_STASH)
        op.execute(CLEAR_STASH)
        op.execute(DROP_STASH_IF_EMPTY)


def downgrade() -> None:
    op.execute(ENSURE_STASH)
    op.execute(STASH_DOWNGRADE)
    op.execute(
        "ALTER TABLE directory_corrections DROP COLUMN IF EXISTS confirmed_at, DROP COLUMN IF EXISTS confirmed_by"
    )
    op.execute(DROP_STASH_IF_EMPTY)

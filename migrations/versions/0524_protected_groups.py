from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0524_protected_groups"
down_revision: str | Sequence[str] | None = "0522_data_app_owner_alerts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_POWERBI_GROUPS = "SELECT id FROM user_groups WHERE created_by = 'system:powerbi-sync'"


def _rename_job_scope(old: str, new: str | None) -> None:
    replacement = "NULL" if new is None else f"'{new}'"
    op.execute(
        "UPDATE users SET job_scopes = COALESCE(("
        f"SELECT jsonb_agg(CASE WHEN v = '{old}' THEN {replacement} ELSE v END) "
        f"FILTER (WHERE v <> '{old}' OR {replacement} IS NOT NULL) "
        f"FROM jsonb_array_elements_text(job_scopes) AS v), '[]'::jsonb) WHERE job_scopes ? '{old}'"
    )


def upgrade() -> None:
    _rename_job_scope("write:sync-groups", "write:own-groups")
    for table in ("resource_grants", "user_group_members"):
        op.execute(f"DELETE FROM {table} WHERE group_id IN ({_POWERBI_GROUPS})")
    op.execute(f"DELETE FROM user_groups WHERE id IN ({_POWERBI_GROUPS})")
    op.execute("ALTER TABLE user_groups DROP CONSTRAINT ck_user_groups_pbi_reserved")
    op.drop_table("sync_writer_watermarks")
    op.drop_index("ix_powerbi_sync_models_owner_id", table_name="powerbi_sync_models")
    op.drop_table("powerbi_sync_models")
    op.add_column("user_groups", sa.Column("owner_id", sa.String(), nullable=True))
    op.create_foreign_key("fk_user_groups_owner_id", "user_groups", "users", ["owner_id"], ["id"])
    op.create_index("ix_user_groups_owner_id", "user_groups", ["owner_id"], unique=False)


def downgrade() -> None:
    _rename_job_scope("read:user-lookup", None)
    _rename_job_scope("write:own-groups", "write:sync-groups")
    op.drop_index("ix_user_groups_owner_id", table_name="user_groups")
    op.drop_constraint("fk_user_groups_owner_id", "user_groups", type_="foreignkey")
    op.drop_column("user_groups", "owner_id")
    op.create_table(
        "powerbi_sync_models",
        sa.Column("model_id", sa.String(), nullable=False),
        sa.Column("owner_id", sa.String(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("model_id"),
    )
    op.create_index("ix_powerbi_sync_models_owner_id", "powerbi_sync_models", ["owner_id"], unique=False)
    op.create_table(
        "sync_writer_watermarks",
        sa.Column("owner_id", sa.String(), nullable=False),
        sa.Column("last_read_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("owner_id"),
    )
    op.execute(
        "ALTER TABLE user_groups ADD CONSTRAINT ck_user_groups_pbi_reserved "
        "CHECK (lower(name) NOT LIKE 'pbi:%' OR created_by IS NOT DISTINCT FROM 'system:powerbi-sync') NOT VALID"
    )

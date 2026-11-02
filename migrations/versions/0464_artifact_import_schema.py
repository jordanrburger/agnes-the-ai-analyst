from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0464_artifact_import_schema"
down_revision = "0463_artifact_working_copy_page"
branch_labels = None
depends_on = None

_PROVENANCE_TABLES = (
    "artifact_versions",
    "artifact_page_versions",
    "artifact_comment_threads",
    "artifact_comment_replies",
    "artifact_decisions",
)
_EXTRA = {
    "artifact_versions": ("imported_queries_key",),
    "artifact_comment_threads": ("imported_status_by_name",),
    "artifact_decisions": ("imported_recorder_name",),
}


def upgrade() -> None:
    for table in _PROVENANCE_TABLES:
        op.add_column(table, sa.Column("imported_author_name", sa.Text(), nullable=True))
        op.add_column(table, sa.Column("imported_created_at", sa.DateTime(timezone=True), nullable=True))
        op.add_column(table, sa.Column("imported_original_id", sa.Text(), nullable=True))
        for column in _EXTRA.get(table, ()):
            op.add_column(table, sa.Column(column, sa.Text(), nullable=True))
    op.add_column("artifacts", sa.Column("imported_from", postgresql.JSONB(), nullable=True))
    op.add_column("artifacts", sa.Column("import_state", sa.String(), nullable=True))
    op.add_column("artifacts", sa.Column("import_digest", sa.String(), nullable=True))
    op.add_column("artifacts", sa.Column("import_lease_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("artifacts", sa.Column("import_error", sa.Text(), nullable=True))
    op.add_column("artifacts", sa.Column("import_progress", postgresql.JSONB(), nullable=True))
    op.create_check_constraint(
        "ck_artifacts_import_state", "artifacts", "import_state IS NULL OR import_state IN ('importing', 'failed')"
    )
    op.create_index(
        "uq_artifacts_owner_import_digest",
        "artifacts",
        ["owner_user_id", "import_digest"],
        unique=True,
        postgresql_where=sa.text("import_digest IS NOT NULL AND (import_state IS NULL OR import_state = 'importing')"),
    )
    op.create_index(
        "ix_artifacts_import_state",
        "artifacts",
        ["import_state"],
        postgresql_where=sa.text("import_state IS NOT NULL"),
    )


def downgrade() -> None:
    op.execute("LOCK TABLE artifacts IN ACCESS EXCLUSIVE MODE")
    pending = op.get_bind().execute(sa.text("SELECT COUNT(*) FROM artifacts WHERE import_state IS NOT NULL")).scalar()
    if pending:
        raise RuntimeError(
            f"Refusing to downgrade 0464_artifact_import_schema: {pending} artifact(s) are still importing or "
            "failed an import and would become visible as ordinary artifacts. Let the imports finish or delete "
            "them first."
        )
    op.drop_index("ix_artifacts_import_state", table_name="artifacts")
    op.drop_index("uq_artifacts_owner_import_digest", table_name="artifacts")
    op.drop_constraint("ck_artifacts_import_state", "artifacts", type_="check")
    for column in (
        "import_progress",
        "import_error",
        "import_lease_until",
        "import_digest",
        "import_state",
        "imported_from",
    ):
        op.drop_column("artifacts", column)
    for table in _PROVENANCE_TABLES:
        for column in _EXTRA.get(table, ()):
            op.drop_column(table, column)
        op.drop_column(table, "imported_original_id")
        op.drop_column(table, "imported_created_at")
        op.drop_column(table, "imported_author_name")

from __future__ import annotations

from alembic import op

revision = "0465_artifact_import_state_guard"
down_revision = "0464_artifact_import_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION artifacts_import_state_guard() RETURNS trigger AS $$
        BEGIN
            IF OLD.import_state IS NULL AND NEW.import_state IS NOT NULL THEN
                RAISE EXCEPTION 'import_state can only be set when an artifact is created'
                    USING ERRCODE = '23514';
            END IF;
            IF OLD.import_state = 'failed' AND NEW.import_state IS DISTINCT FROM 'failed' THEN
                RAISE EXCEPTION 'a failed import can only be purged, never resumed or released'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        "CREATE TRIGGER trg_artifacts_import_state_guard BEFORE UPDATE OF import_state ON artifacts "
        "FOR EACH ROW EXECUTE FUNCTION artifacts_import_state_guard()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_artifacts_import_state_guard ON artifacts")
    op.execute("DROP FUNCTION IF EXISTS artifacts_import_state_guard()")

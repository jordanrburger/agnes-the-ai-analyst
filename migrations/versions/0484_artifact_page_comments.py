from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0484_artifact_page_comments"
down_revision: str | None = "0483_artifact_page_aliases"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_HOME = "'ap_' || md5('home:' || artifact_id)"


def upgrade() -> None:
    op.execute("ALTER TABLE artifact_comment_threads ADD COLUMN page_id text")
    op.execute(f"UPDATE artifact_comment_threads SET page_id = {_HOME}")
    op.execute("ALTER TABLE artifact_comment_threads ALTER COLUMN page_id SET NOT NULL")
    op.execute(
        "ALTER TABLE artifact_comment_threads ADD CONSTRAINT fk_artifact_comment_threads_page "
        "FOREIGN KEY (artifact_id, page_id) REFERENCES artifact_pages (artifact_id, id) ON DELETE CASCADE"
    )
    op.execute(
        "CREATE INDEX ix_artifact_comment_threads_page_version "
        "ON artifact_comment_threads (artifact_id, page_id, version_number)"
    )
    op.execute(
        """
        CREATE FUNCTION artifact_comment_threads_default_page() RETURNS trigger AS $$
        BEGIN
            IF NEW.page_id IS NULL THEN
                NEW.page_id := 'ap_' || md5('home:' || NEW.artifact_id);
            END IF;
            RETURN NEW;
        END
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        "CREATE TRIGGER trg_artifact_comment_threads_default_page BEFORE INSERT ON artifact_comment_threads "
        "FOR EACH ROW EXECUTE FUNCTION artifact_comment_threads_default_page()"
    )
    op.execute(
        """
        CREATE FUNCTION artifact_comment_threads_anchor_guard() RETURNS trigger AS $$
        BEGIN
            IF NEW.artifact_id IS DISTINCT FROM OLD.artifact_id
               OR NEW.page_id IS DISTINCT FROM OLD.page_id
               OR NEW.version_number IS DISTINCT FROM OLD.version_number
               OR NEW.selector IS DISTINCT FROM OLD.selector THEN
                RAISE EXCEPTION 'a comment thread keeps its page, revision and anchor'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        "CREATE TRIGGER trg_artifact_comment_threads_anchor_guard "
        "BEFORE UPDATE OF artifact_id, page_id, version_number, selector ON artifact_comment_threads "
        "FOR EACH ROW EXECUTE FUNCTION artifact_comment_threads_anchor_guard()"
    )
    op.execute("ALTER TABLE artifact_decisions ADD COLUMN page_id text")
    op.execute(f"UPDATE artifact_decisions SET page_id = {_HOME} WHERE version_number IS NOT NULL")
    op.execute(
        "ALTER TABLE artifact_decisions ADD CONSTRAINT fk_artifact_decisions_page "
        "FOREIGN KEY (artifact_id, page_id) REFERENCES artifact_pages (artifact_id, id)"
    )
    op.execute("CREATE INDEX ix_artifact_decisions_page ON artifact_decisions (artifact_id, page_id)")


def downgrade() -> None:
    bind = op.get_bind()
    threads = bind.exec_driver_sql(
        "SELECT count(*) FROM artifact_comment_threads WHERE page_id <> 'ap_' || md5('home:' || artifact_id)"
    ).scalar()
    decisions = bind.exec_driver_sql(
        "SELECT count(*) FROM artifact_decisions WHERE page_id IS NOT NULL AND "
        "(page_id <> 'ap_' || md5('home:' || artifact_id) OR version_number IS NULL)"
    ).scalar()
    if threads or decisions:
        raise RuntimeError(
            f"refusing to downgrade: {threads} comment thread(s) target a page other than the home page and "
            f"{decisions} decision(s) name a page that dropping page_id would lose or reinterpret; "
            "export the artifacts and remove those rows first"
        )
    op.execute("DROP INDEX IF EXISTS ix_artifact_decisions_page")
    op.execute("ALTER TABLE artifact_decisions DROP CONSTRAINT IF EXISTS fk_artifact_decisions_page")
    op.execute("ALTER TABLE artifact_decisions DROP COLUMN IF EXISTS page_id")
    op.execute("DROP TRIGGER IF EXISTS trg_artifact_comment_threads_default_page ON artifact_comment_threads")
    op.execute("DROP FUNCTION IF EXISTS artifact_comment_threads_default_page()")
    op.execute("DROP TRIGGER IF EXISTS trg_artifact_comment_threads_anchor_guard ON artifact_comment_threads")
    op.execute("DROP FUNCTION IF EXISTS artifact_comment_threads_anchor_guard()")
    op.execute("DROP INDEX IF EXISTS ix_artifact_comment_threads_page_version")
    op.execute("ALTER TABLE artifact_comment_threads DROP CONSTRAINT IF EXISTS fk_artifact_comment_threads_page")
    op.execute("ALTER TABLE artifact_comment_threads DROP COLUMN IF EXISTS page_id")

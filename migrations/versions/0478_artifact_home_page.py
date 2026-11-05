from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0478_artifact_home_page"
down_revision: str | None = "0477_artifact_search_sections"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_HOME_ID = "'ap_' || md5('home:' || {col})"


def upgrade() -> None:
    op.execute("ALTER TABLE artifact_pages ADD COLUMN kind text NOT NULL DEFAULT 'page'")
    op.execute("ALTER TABLE artifact_pages ADD CONSTRAINT ck_artifact_pages_kind CHECK (kind IN ('home', 'page'))")
    op.execute(
        "ALTER TABLE artifact_pages ADD CONSTRAINT ck_artifact_pages_home_id "
        f"CHECK ((kind = 'home') = (id = {_HOME_ID.format(col='artifact_id')}))"
    )
    op.execute(
        "ALTER TABLE artifact_pages ADD CONSTRAINT ck_artifact_pages_home_unpublished "
        "CHECK (kind = 'page' OR (head_version IS NULL AND latest_version = 0 AND trashed_at IS NULL))"
    )
    op.execute(
        "ALTER TABLE artifact_pages ADD CONSTRAINT uq_artifact_pages_artifact_id_id UNIQUE (artifact_id, id)"
    )
    op.execute(
        "INSERT INTO artifact_pages (id, artifact_id, title, kind, created_at, updated_at) "
        f"SELECT {_HOME_ID.format(col='a.id')}, a.id, '', 'home', a.created_at, a.created_at FROM artifacts a "
        "ON CONFLICT DO NOTHING"
    )
    op.execute(
        "ALTER TABLE artifacts ADD COLUMN home_page_id text "
        f"GENERATED ALWAYS AS ({_HOME_ID.format(col='id')}) STORED"
    )
    op.execute(
        "ALTER TABLE artifacts ADD CONSTRAINT fk_artifacts_home_page FOREIGN KEY (id, home_page_id) "
        "REFERENCES artifact_pages (artifact_id, id) DEFERRABLE INITIALLY DEFERRED"
    )
    _create_triggers()


def _create_triggers() -> None:
    op.execute(
        f"""
        CREATE FUNCTION artifacts_create_home_page() RETURNS trigger AS $$
        BEGIN
            INSERT INTO artifact_pages (id, artifact_id, title, kind, created_at, updated_at)
            VALUES ({_HOME_ID.format(col='NEW.id')}, NEW.id, '', 'home', NEW.created_at, NEW.created_at);
            RETURN NULL;
        END
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        "CREATE TRIGGER trg_artifacts_create_home_page AFTER INSERT ON artifacts "
        "FOR EACH ROW EXECUTE FUNCTION artifacts_create_home_page()"
    )
    op.execute(
        """
        CREATE FUNCTION artifact_pages_identity_guard() RETURNS trigger AS $$
        BEGIN
            IF NEW.id IS DISTINCT FROM OLD.id
               OR NEW.artifact_id IS DISTINCT FROM OLD.artifact_id
               OR NEW.kind IS DISTINCT FROM OLD.kind THEN
                RAISE EXCEPTION 'a page id, owner and kind never change'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        "CREATE TRIGGER trg_artifact_pages_identity_guard BEFORE UPDATE OF id, artifact_id, kind ON artifact_pages "
        "FOR EACH ROW EXECUTE FUNCTION artifact_pages_identity_guard()"
    )
    op.execute(
        """
        CREATE FUNCTION artifact_page_versions_home_guard() RETURNS trigger AS $$
        BEGIN
            IF EXISTS (SELECT 1 FROM artifact_pages WHERE id = NEW.page_id AND kind = 'home') THEN
                RAISE EXCEPTION 'the home page has no page versions; its revisions are the artifact versions'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        "CREATE TRIGGER trg_artifact_page_versions_home_guard BEFORE INSERT OR UPDATE OF page_id "
        "ON artifact_page_versions FOR EACH ROW EXECUTE FUNCTION artifact_page_versions_home_guard()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_artifact_page_versions_home_guard ON artifact_page_versions")
    op.execute("DROP FUNCTION IF EXISTS artifact_page_versions_home_guard()")
    op.execute("DROP TRIGGER IF EXISTS trg_artifact_pages_identity_guard ON artifact_pages")
    op.execute("DROP FUNCTION IF EXISTS artifact_pages_identity_guard()")
    op.execute("DROP TRIGGER IF EXISTS trg_artifacts_create_home_page ON artifacts")
    op.execute("DROP FUNCTION IF EXISTS artifacts_create_home_page()")
    op.execute("ALTER TABLE artifacts DROP CONSTRAINT IF EXISTS fk_artifacts_home_page")
    op.execute("ALTER TABLE artifacts DROP COLUMN IF EXISTS home_page_id")
    op.execute("DELETE FROM artifact_pages WHERE kind = 'home'")
    op.execute("ALTER TABLE artifact_pages DROP CONSTRAINT IF EXISTS uq_artifact_pages_artifact_id_id")
    op.execute("ALTER TABLE artifact_pages DROP CONSTRAINT IF EXISTS ck_artifact_pages_home_unpublished")
    op.execute("ALTER TABLE artifact_pages DROP CONSTRAINT IF EXISTS ck_artifact_pages_home_id")
    op.execute("ALTER TABLE artifact_pages DROP CONSTRAINT IF EXISTS ck_artifact_pages_kind")
    op.execute("ALTER TABLE artifact_pages DROP COLUMN IF EXISTS kind")

from __future__ import annotations

HOME_ID_SQL = "'ap_' || md5('home:' || {col})"

ARTIFACTS_STATEMENTS: tuple[str, ...] = (
    f"""
    CREATE OR REPLACE FUNCTION artifacts_create_home_page() RETURNS trigger AS $$
    BEGIN
        INSERT INTO artifact_pages (id, artifact_id, title, kind, created_at, updated_at)
        VALUES ({HOME_ID_SQL.format(col="NEW.id")}, NEW.id, '', 'home', NEW.created_at, NEW.created_at);
        RETURN NULL;
    END
    $$ LANGUAGE plpgsql
    """,
    "CREATE TRIGGER trg_artifacts_create_home_page AFTER INSERT ON artifacts "
    "FOR EACH ROW EXECUTE FUNCTION artifacts_create_home_page()",
)

PAGES_STATEMENTS: tuple[str, ...] = (
    """
    CREATE OR REPLACE FUNCTION artifact_pages_identity_guard() RETURNS trigger AS $$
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
    """,
    "CREATE TRIGGER trg_artifact_pages_identity_guard BEFORE UPDATE OF id, artifact_id, kind ON artifact_pages "
    "FOR EACH ROW EXECUTE FUNCTION artifact_pages_identity_guard()",
)

PAGE_VERSIONS_STATEMENTS: tuple[str, ...] = (
    """
    CREATE OR REPLACE FUNCTION artifact_page_versions_home_guard() RETURNS trigger AS $$
    BEGIN
        IF EXISTS (SELECT 1 FROM artifact_pages WHERE id = NEW.page_id AND kind = 'home') THEN
            RAISE EXCEPTION 'the home page has no page versions; its revisions are the artifact versions'
                USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END
    $$ LANGUAGE plpgsql
    """,
    "CREATE TRIGGER trg_artifact_page_versions_home_guard BEFORE INSERT OR UPDATE OF page_id "
    "ON artifact_page_versions FOR EACH ROW EXECUTE FUNCTION artifact_page_versions_home_guard()",
)

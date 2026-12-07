from __future__ import annotations

import hashlib
import uuid

import pytest
import sqlalchemy as sa

from src.repositories import knowledge_imports_pg
from src.repositories.knowledge_imports_pg import ImportConflict, KnowledgeImportsPgRepository

pytestmark = pytest.mark.pg_only

CLOUD = "cloud-1"
SPACE = "S1"
CHILD = "ap_" + "c" * 32


def _home(artifact_id: str) -> str:
    return "ap_" + hashlib.md5(f"home:{artifact_id}".encode()).hexdigest()


@pytest.fixture
def world(pg_engine_at_head):
    engine = pg_engine_at_head
    import_id = str(uuid.uuid4())
    run_id = str(uuid.uuid4())
    with engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email) VALUES ('u1', 'u1@example.test')"))
        conn.execute(
            sa.text(
                """INSERT INTO knowledge_imports (id, source, state, cloud_id, site_url, auth_kind, access_token_enc)
                   VALUES (:i, 'confluence', 'inventory_done', :c, 'https://acme.atlassian.net', 'oauth', '\\x01')"""
            ),
            {"i": import_id, "c": CLOUD},
        )
        conn.execute(
            sa.text(
                """INSERT INTO knowledge_import_items (import_id, kind, source_id, payload)
                   VALUES (:i, 'space', :s, '{"type": "global"}'::jsonb)"""
            ),
            {"i": import_id, "s": SPACE},
        )
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, owner_user_id, title) VALUES ('art1', 'sh1', 'u1', 'Home title')"
            )
        )
        conn.execute(
            sa.text(
                """INSERT INTO artifact_versions
                       (artifact_id, number, state, title, source_type, html_key, imported_original_id)
                   VALUES ('art1', 1, 'live', 'Home title', 'html', 'k/home', :o)"""
            ),
            {"o": f"confluence:{CLOUD}:100:v1"},
        )
        conn.execute(
            sa.text(
                """INSERT INTO artifact_pages (id, artifact_id, kind, title, head_version, latest_version)
                   VALUES (:p, 'art1', 'page', 'Child title', 1, 1)"""
            ),
            {"p": CHILD},
        )
        conn.execute(
            sa.text(
                """INSERT INTO artifact_page_versions
                       (page_id, number, state, source_type, title, html_key, source_key, imported_original_id)
                   VALUES (:p, 1, 'live', 'html', 'Child title', 'k/c', 'k/c.md', :o)"""
            ),
            {"p": CHILD, "o": f"confluence:{CLOUD}:101:v1"},
        )
        conn.execute(
            sa.text(
                """INSERT INTO knowledge_import_runs (id, import_id, generation, user_id, space_id, state, phase)
                   VALUES (:r, :i, 1, 'u1', :s, 'done', 'importing')"""
            ),
            {"r": run_id, "i": import_id, "s": SPACE},
        )
        conn.execute(
            sa.text(
                """INSERT INTO knowledge_import_artifacts
                       (id, import_id, run_id, cloud_id, space_id, root_page_id, part, ordinal, title, export_id,
                        state, artifact_id)
                   VALUES (:id, :i, :r, :c, :s, '100', 0, 0, 'Home title', 'exp-1', 'done', 'art1')"""
            ),
            {"id": str(uuid.uuid4()), "i": import_id, "r": run_id, "c": CLOUD, "s": SPACE},
        )
    return engine, KnowledgeImportsPgRepository(engine), import_id


def _record(engine, import_id):
    with engine.begin() as conn:
        conn.execute(
            sa.text(knowledge_imports_pg._RECORD_PAGES_SQL),
            {"artifact": "art1", "cloud": CLOUD, "import": import_id},
        )


def _pages(engine):
    with engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT source_page_id, page_id, title FROM knowledge_import_pages ORDER BY source_page_id")
        ).fetchall()
    return {r[0]: (r[1], r[2]) for r in rows}


def test_marking_done_maps_the_home_page_and_nested_pages_to_their_canonical_ids(world):
    engine, repo, import_id = world
    _record(engine, import_id)
    assert _pages(engine) == {"100": (_home("art1"), "Home title"), "101": (CHILD, "Child title")}
    mapped = repo.imported_page(CLOUD, "101")
    assert mapped["share_id"] == "sh1" and mapped["page_id"] == CHILD and not mapped["is_home"]
    assert repo.imported_page(CLOUD, "100")["is_home"] is True
    assert repo.imported_page("other-cloud", "101") is None


def test_the_mapping_survives_end_import_and_the_retention_purge(world):
    engine, repo, import_id = world
    _record(engine, import_id)
    repo.close(import_id)
    assert repo.purge_closed(0) == 1
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM knowledge_imports")).scalar() == 0
    assert set(_pages(engine)) == {"100", "101"}


def test_import_again_is_refused_while_an_artifact_is_live_and_replans_after_trashing(world):
    engine, repo, import_id = world

    def rows():
        with engine.connect() as conn:
            return conn.execute(sa.text("SELECT count(*) FROM knowledge_import_artifacts")).scalar()

    with pytest.raises(ImportConflict) as live:
        repo.start_preview(import_id, user_id="u1", space_id=SPACE, max_attempts=3, fresh=True)
    assert live.value.code == "artifacts_not_trashed"
    with pytest.raises(ImportConflict) as unplanned:
        repo.start_run(import_id, user_id="u1", space_id=SPACE, max_attempts=3, fresh=True)
    assert unplanned.value.code == "artifacts_not_trashed"
    assert rows() == 1

    with engine.begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET status = 'trashed', trashed_at = now() WHERE id = 'art1'"))
    with pytest.raises(ImportConflict) as plain:
        repo.start_run(import_id, user_id="u1", space_id=SPACE, max_attempts=3, fresh=True)
    assert plain.value.code == "plan_required"
    preview = repo.start_preview(import_id, user_id="u1", space_id=SPACE, max_attempts=3, fresh=True)
    assert preview["mode"] == "preview" and rows() == 1
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE knowledge_import_runs SET state = 'done', plan = '{}'::jsonb, plan_digest = 'd' WHERE id = :r"
            ),
            {"r": preview["id"]},
        )
    run = repo.start_run(import_id, user_id="u1", space_id=SPACE, max_attempts=3, plan_id=preview["id"])
    assert run["state"] == "queued" and run["bound_plan_id"] == preview["id"] and run["plan_digest"] == "d"
    assert (run["progress"] or {}).get("fresh") is True
    assert rows() == 0

    with engine.begin() as conn:
        conn.execute(sa.text("UPDATE knowledge_import_runs SET state = 'cancelled' WHERE id = :r"), {"r": run["id"]})
    with pytest.raises(ImportConflict) as nothing:
        repo.start_preview(import_id, user_id="u1", space_id=SPACE, max_attempts=3, fresh=True)
    assert nothing.value.code == "nothing_imported"

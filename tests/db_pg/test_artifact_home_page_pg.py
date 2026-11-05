from __future__ import annotations

import hashlib
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError

pytestmark = pytest.mark.pg_only

REPO_ROOT = Path(__file__).resolve().parents[2]
_PREV = "0477_artifact_search_sections"
_THIS = "0478_artifact_home_page"


def _home_id(artifact_id: str) -> str:
    return "ap_" + hashlib.md5(f"home:{artifact_id}".encode()).hexdigest()


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _artifact(engine, artifact_id: str) -> None:
    with engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email) VALUES ('u1', 'a@example.com') ON CONFLICT DO NOTHING"))
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, owner_user_id, title, visibility, instance_audience, "
                "reader_menu) VALUES (:id, :id, 'u1', 't', 'instance', 'shared', true)"
            ),
            {"id": artifact_id},
        )


def _pages(engine, artifact_id: str) -> list[dict]:
    with engine.connect() as conn:
        return [
            dict(r)
            for r in conn.execute(
                sa.text("SELECT id, kind, head_version, latest_version FROM artifact_pages WHERE artifact_id = :a"),
                {"a": artifact_id},
            ).mappings()
        ]


_TRIGGERS = (
    ("trg_artifacts_create_home_page", "artifacts"),
    ("trg_artifact_pages_identity_guard", "artifact_pages"),
    ("trg_artifact_page_versions_home_guard", "artifact_page_versions"),
)
_FUNCTIONS = ("artifacts_create_home_page", "artifact_pages_identity_guard", "artifact_page_versions_home_guard")


def _trigger_definitions(engine) -> list[str]:
    with engine.connect() as conn:
        triggers = [
            conn.execute(
                sa.text("SELECT pg_get_triggerdef(oid) FROM pg_trigger WHERE tgname = :n AND NOT tgisinternal"),
                {"n": name},
            ).scalar()
            for name, _ in _TRIGGERS
        ]
        functions = [
            conn.execute(sa.text("SELECT pg_get_functiondef(CAST(:f AS regproc))"), {"f": name}).scalar()
            for name in _FUNCTIONS
        ]
    return [" ".join(text.replace("CREATE OR REPLACE", "CREATE").split()) for text in (*triggers, *functions)]


def _run_migration_triggers(engine) -> None:
    import importlib.util

    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    spec = importlib.util.spec_from_file_location(
        "_home_page_migration", REPO_ROOT / "migrations" / "versions" / "0478_artifact_home_page.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with engine.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            module._create_triggers()


def test_upgrade_backfills_one_home_per_artifact_and_downgrade_keeps_real_pages(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email) VALUES ('u1', 'a@example.com')"))
        for aid in ("empty", "paged"):
            conn.execute(
                sa.text(
                    "INSERT INTO artifacts (id, share_id, owner_user_id, title, visibility, instance_audience, "
                    "reader_menu) VALUES (:id, :id, 'u1', 't', 'instance', 'shared', true)"
                ),
                {"id": aid},
            )
        conn.execute(
            sa.text(
                "INSERT INTO artifact_pages (id, artifact_id, title, head_version, latest_version) "
                "VALUES ('ap_real', 'paged', 'Appendix', 1, 1)"
            )
        )
    command.upgrade(cfg, _THIS)
    assert [(p["id"], p["kind"]) for p in _pages(pg_engine, "empty")] == [(_home_id("empty"), "home")]
    by_id = {p["id"]: p for p in _pages(pg_engine, "paged")}
    assert set(by_id) == {_home_id("paged"), "ap_real"}
    assert by_id["ap_real"]["kind"] == "page" and by_id["ap_real"]["head_version"] == 1
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT home_page_id FROM artifacts WHERE id = 'empty'")).scalar() == _home_id(
            "empty"
        )
    command.downgrade(cfg, _PREV)
    with pg_engine.connect() as conn:
        left = conn.execute(sa.text("SELECT artifact_id, id FROM artifact_pages ORDER BY id")).all()
    assert [tuple(r) for r in left] == [("paged", "ap_real")]
    assert "home_page_id" not in {c["name"] for c in sa.inspect(pg_engine).get_columns("artifacts")}
    command.upgrade(cfg, _THIS)
    assert len(_pages(pg_engine, "empty")) == 1


def test_an_insert_that_omits_the_new_column_still_gets_a_home_and_deleting_it_alone_fails(pg_engine_at_head):
    _artifact(pg_engine_at_head, "old_writer")
    assert [(p["id"], p["kind"], p["head_version"]) for p in _pages(pg_engine_at_head, "old_writer")] == [
        (_home_id("old_writer"), "home", None)
    ]
    with pytest.raises(DBAPIError):
        with pg_engine_at_head.begin() as conn:
            conn.execute(sa.text("DELETE FROM artifact_pages WHERE id = :p"), {"p": _home_id("old_writer")})
    assert len(_pages(pg_engine_at_head, "old_writer")) == 1
    with pg_engine_at_head.begin() as conn:
        conn.execute(sa.text("DELETE FROM artifacts WHERE id = 'old_writer'"))
    assert _pages(pg_engine_at_head, "old_writer") == []


def test_home_identity_cannot_be_forged_moved_or_given_versions(pg_engine_at_head):
    _artifact(pg_engine_at_head, "a1")
    _artifact(pg_engine_at_head, "a2")
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO artifact_pages (id, artifact_id, title) VALUES ('ap_other', 'a2', 'Other')")
        )

    def refused(sql: str, **params) -> None:
        with pytest.raises(DBAPIError):
            with pg_engine_at_head.begin() as conn:
                conn.execute(sa.text(sql), params)

    refused("UPDATE artifacts SET home_page_id = 'ap_other' WHERE id = 'a1'")
    refused(
        "INSERT INTO artifact_pages (id, artifact_id, title, kind) VALUES ('ap_forged', 'a1', '', 'home')"
    )
    refused(
        "INSERT INTO artifact_pages (id, artifact_id, title, kind) VALUES (:p, 'a1', '', 'page')",
        p=_home_id("a1"),
    )
    refused("UPDATE artifact_pages SET artifact_id = 'a1' WHERE id = 'ap_other'")
    refused("UPDATE artifact_pages SET kind = 'home' WHERE id = 'ap_other'")
    refused("UPDATE artifact_pages SET head_version = 1 WHERE id = :p", p=_home_id("a1"))
    refused(
        "INSERT INTO artifact_page_versions (page_id, number, title, html_key, source_key) "
        "VALUES (:p, 1, 't', 'k', 's')",
        p=_home_id("a1"),
    )
    with pg_engine_at_head.begin() as conn:
        conn.execute(sa.text("UPDATE artifact_pages SET artifact_id = artifact_id, title = 'x' WHERE id = 'ap_other'"))
        conn.execute(
            sa.text(
                "INSERT INTO artifact_page_versions (page_id, number, title, html_key, source_key) "
                "VALUES ('ap_other', 1, 't', 'k', 's')"
            )
        )


def test_gc_running_during_creation_never_takes_a_home_row(pg_engine_at_head):
    from src.repositories.artifacts_pg import ArtifactsPgRepository

    repo = ArtifactsPgRepository(pg_engine_at_head)
    _artifact(pg_engine_at_head, "seed")
    far_future = datetime.now(UTC) + timedelta(days=3650)
    ids = [f"conc{i}" for i in range(12)]

    def create(aid: str) -> None:
        _artifact(pg_engine_at_head, aid)
        repo.claim_expired_reserved(far_future)

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(create, ids))
    repo.claim_expired_reserved(far_future)
    for aid in ["seed", *ids]:
        assert [(p["id"], p["kind"]) for p in _pages(pg_engine_at_head, aid)] == [(_home_id(aid), "home")]


def test_an_unfinished_page_is_still_collected_but_the_home_is_not(pg_engine_at_head):
    from src.repositories.artifacts_pg import ArtifactsPgRepository

    _artifact(pg_engine_at_head, "gc1")
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_pages (id, artifact_id, title, created_at) "
                "VALUES ('ap_empty', 'gc1', 'Draft', now() - interval '30 days')"
            )
        )
        conn.execute(sa.text("UPDATE artifact_pages SET created_at = now() - interval '30 days' WHERE kind = 'home'"))
    ArtifactsPgRepository(pg_engine_at_head).claim_expired_reserved(datetime.now(UTC))
    assert [p["id"] for p in _pages(pg_engine_at_head, "gc1")] == [_home_id("gc1")]


@pytest.fixture
def _artifacts_env(monkeypatch):
    from tests.artifacts.fakes import FakeObjectStore

    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    return store


def _knowledge(monkeypatch, on: bool) -> None:
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: on if name == "artifact_knowledge_spaces" else real(name)
    )


def _count(sql: str, **params) -> int:
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        return conn.execute(sa.text(sql), params).scalar()


def test_a_retried_import_keeps_exactly_one_home_through_accept_replay_and_purge(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env
):
    if state_backend != "pg":
        pytest.skip("Artifacts tables are Postgres-only (A3 ratchet)")
    _knowledge(monkeypatch, True)
    from src.artifacts.service import service
    from src.artifacts.transfer_import import run_import, sweep_imports

    c = seeded_app_both["client"]
    tok = {"Authorization": f"Bearer {seeded_app_both['analyst_token']}"}
    source = c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"]
    archive = c.get(f"/api/artifacts/{source}/archive", headers=tok).content
    zipped = {**tok, "Content-Type": "application/zip"}
    first = c.post("/api/artifacts/imports", content=archive, headers=zipped)
    lost = c.post("/api/artifacts/imports", content=archive, headers=zipped)
    assert first.status_code == lost.status_code == 202
    new = first.json()["artifact_id"]
    assert lost.json()["artifact_id"] == new
    home = _home_id(new)
    assert _count("SELECT count(*) FROM artifact_pages WHERE artifact_id = :a AND kind = 'home'", a=new) == 1
    assert run_import(new)["status"] == "complete"
    assert run_import(new)["status"] in {"complete", "skipped"}
    assert _count("SELECT count(*) FROM artifact_pages WHERE id = :p AND kind = 'home'", p=home) == 1
    assert _count("SELECT count(*) FROM artifacts WHERE imported_from IS NOT NULL") == 1
    assert sweep_imports(service(), failed_grace_seconds=0)["imports_purged"] == 0


def test_a_failed_import_that_is_purged_takes_its_home_with_it(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env
):
    if state_backend != "pg":
        pytest.skip("Artifacts tables are Postgres-only (A3 ratchet)")
    _knowledge(monkeypatch, True)
    from src.artifacts.service import service
    from src.artifacts.transfer_import import run_import, sweep_imports

    c = seeded_app_both["client"]
    tok = {"Authorization": f"Bearer {seeded_app_both['analyst_token']}"}
    source = c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"]
    archive = c.get(f"/api/artifacts/{source}/archive", headers=tok).content
    new = c.post(
        "/api/artifacts/imports", content=archive, headers={**tok, "Content-Type": "application/zip"}
    ).json()["artifact_id"]
    real_put = _artifacts_env.put_bytes

    def failing_put(key, data, md5):
        raise RuntimeError("store down")

    monkeypatch.setattr(_artifacts_env, "put_bytes", failing_put)
    assert run_import(new)["status"] == "failed"
    monkeypatch.setattr(_artifacts_env, "put_bytes", real_put)
    assert _count("SELECT count(*) FROM artifact_pages WHERE artifact_id = :a", a=new) == 1
    assert sweep_imports(service(), failed_grace_seconds=0)["imports_purged"] == 1
    assert _count("SELECT count(*) FROM artifact_pages WHERE artifact_id = :a", a=new) == 0


@pytest.mark.parametrize("on", [True, False])
def test_the_home_row_is_invisible_to_page_surfaces_with_the_switch_on_or_off(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env, on
):
    if state_backend != "pg":
        pytest.skip("Artifacts tables are Postgres-only (A3 ratchet)")
    _knowledge(monkeypatch, on)
    c = seeded_app_both["client"]
    tok = {"Authorization": f"Bearer {seeded_app_both['analyst_token']}"}
    aid = c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"]
    assert _count("SELECT count(*) FROM artifact_pages WHERE id = :p AND kind = 'home'", p=_home_id(aid)) == 1
    listed = c.get(f"/api/artifacts/{aid}/pages", headers=tok)
    direct = c.get(f"/api/artifacts/{aid}/pages/{_home_id(aid)}", headers=tok)
    if on:
        assert listed.status_code == 200
        assert [(p["id"], p["canonical_id"], p["kind"]) for p in listed.json()["data"]] == [
            ("home", _home_id(aid), "home")
        ]
        assert direct.status_code == 200 and direct.json()["id"] == "home"
    else:
        assert _home_id(aid) not in listed.text
        assert direct.status_code == 404


def _seed_page_with_revision(engine, artifact_id: str, page_id: str) -> None:
    _artifact(engine, artifact_id)
    with engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO artifact_pages (id, artifact_id, title) VALUES (:p, :a, 'Page')"),
            {"p": page_id, "a": artifact_id},
        )
        conn.execute(
            sa.text(
                "INSERT INTO artifact_page_versions (page_id, number, title, html_key, source_key) "
                "VALUES (:p, 1, 't', 'k', 's')"
            ),
            {"p": page_id},
        )


def test_a_page_revision_cannot_be_moved_onto_the_home_by_update_or_upsert(pg_engine_at_head):
    _seed_page_with_revision(pg_engine_at_head, "mv", "ap_mv")
    home = _home_id("mv")
    with pytest.raises(DBAPIError):
        with pg_engine_at_head.begin() as conn:
            conn.execute(
                sa.text("UPDATE artifact_page_versions SET page_id = :h WHERE page_id = 'ap_mv'"), {"h": home}
            )
    with pytest.raises(DBAPIError):
        with pg_engine_at_head.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO artifact_page_versions (page_id, number, title, html_key, source_key) "
                    "VALUES ('ap_mv', 1, 't', 'k', 's') "
                    "ON CONFLICT (page_id, number) DO UPDATE SET page_id = :h"
                ),
                {"h": home},
            )
    with pg_engine_at_head.connect() as conn:
        assert (
            conn.execute(sa.text("SELECT count(*) FROM artifact_page_versions WHERE page_id = 'ap_mv'")).scalar() == 1
        )


def test_the_state_migrator_copies_artifacts_without_writing_the_generated_column(pg_engine_at_head):
    from scripts.db_state_migrator import copy_pg_to_pg

    _seed_page_with_revision(pg_engine_at_head, "cp", "ap_cp")
    url = str(pg_engine_at_head.url)
    copy_pg_to_pg(url, url)
    copy_pg_to_pg(url, url)
    assert [p["kind"] for p in _pages(pg_engine_at_head, "cp") if p["id"] == _home_id("cp")] == ["home"]
    assert len(_pages(pg_engine_at_head, "cp")) == 2


def test_a_create_all_schema_gets_the_same_triggers_and_creates_artifacts(pg_engine):
    from src.db_pg import Base
    from src.repositories.artifacts_pg import ArtifactsPgRepository

    Base.metadata.create_all(pg_engine)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email) VALUES ('u1', 'a@example.com')"))
    row = ArtifactsPgRepository(pg_engine).create(
        owner_user_id="u1", title="t", visibility="instance", instance_audience="shared", reader_menu=True
    )
    assert [(p["id"], p["kind"]) for p in _pages(pg_engine, row["id"])] == [(_home_id(row["id"]), "home")]
    with pytest.raises(DBAPIError):
        with pg_engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO artifact_page_versions (page_id, number, title, html_key, source_key) "
                    "VALUES (:p, 1, 't', 'k', 's')"
                ),
                {"p": _home_id(row["id"])},
            )
    created = _trigger_definitions(pg_engine)
    assert len(created) == 6
    with pg_engine.begin() as conn:
        for name, table in _TRIGGERS:
            conn.execute(sa.text(f"DROP TRIGGER {name} ON {table}"))
        for function in _FUNCTIONS:
            conn.execute(sa.text(f"DROP FUNCTION {function}()"))
    _run_migration_triggers(pg_engine)
    assert _trigger_definitions(pg_engine) == created


def test_a_home_id_is_not_found_or_moved_by_the_planned_page_lookups(pg_engine_at_head):
    from src.repositories.artifact_pages_pg import ArtifactPagesPgRepository

    _artifact(pg_engine_at_head, "hk")
    repo = ArtifactPagesPgRepository(pg_engine_at_head)
    home = _home_id("hk")
    assert repo.get_by_id(home) is None
    assert repo.get_by_id(home, lock=True) is None
    with pg_engine_at_head.begin() as conn:
        repo.set_position(conn, home, 7)
    with pg_engine_at_head.connect() as conn:
        assert conn.execute(sa.text("SELECT position FROM artifact_pages WHERE id = :p"), {"p": home}).scalar() == 0


def test_an_import_interrupted_after_page_progress_resumes_with_one_home_and_intact_pages(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env
):
    if state_backend != "pg":
        pytest.skip("Artifacts tables are Postgres-only (A3 ratchet)")
    _knowledge(monkeypatch, True)
    from src.artifacts.transfer_import import run_import
    from src.db_pg import get_engine

    c = seeded_app_both["client"]
    tok = {"Authorization": f"Bearer {seeded_app_both['analyst_token']}"}
    source = c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"]
    created = c.post(f"/api/artifacts/{source}/pages", json={"title": "Appendix", "markdown": "# Appx"}, headers=tok)
    assert created.status_code == 201
    archive = c.get(f"/api/artifacts/{source}/archive", headers=tok).content
    new = c.post(
        "/api/artifacts/imports", content=archive, headers={**tok, "Content-Type": "application/zip"}
    ).json()["artifact_id"]
    real_put = _artifacts_env.put_bytes

    def interrupted(key, data, md5):
        if "/pages/" in key:
            raise SystemExit("worker killed")
        real_put(key, data, md5)

    monkeypatch.setattr(_artifacts_env, "put_bytes", interrupted)
    with pytest.raises(SystemExit):
        run_import(new)
    monkeypatch.setattr(_artifacts_env, "put_bytes", real_put)
    assert _count("SELECT count(*) FROM artifact_pages WHERE artifact_id = :a AND kind = 'page'", a=new) == 1
    assert _count("SELECT count(*) FROM artifact_pages WHERE artifact_id = :a AND kind = 'home'", a=new) == 1
    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE artifacts SET import_lease_until = now() - interval '1 minute' WHERE id = :a"), {"a": new}
        )
    assert run_import(new)["status"] == "complete"
    assert _count("SELECT count(*) FROM artifact_pages WHERE artifact_id = :a AND kind = 'home'", a=new) == 1
    assert _count("SELECT count(*) FROM artifact_pages WHERE artifact_id = :a AND kind = 'page'", a=new) == 1
    assert (
        _count(
            "SELECT count(*) FROM artifact_page_versions v JOIN artifact_pages p ON p.id = v.page_id "
            "WHERE p.artifact_id = :a AND v.state = 'live'",
            a=new,
        )
        == 1
    )

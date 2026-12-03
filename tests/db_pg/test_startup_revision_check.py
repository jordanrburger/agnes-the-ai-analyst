"""Startup Alembic revision floor (issue #636).

The Postgres backend has no self-migration: after an in-app
DuckDB→PG switch, pulling a newer app image leaves the PG schema at
whatever revision the migrate flow stamped. The app boots "healthy" but
500s every write touching a post-stamp column. ``assert_pg_at_head()``
is the fail-closed floor — it refuses to boot when the DB is behind head.

These tests stamp the DB one revision below head (derived, never
hardcoded), then assert:

  (i)   behind head            → RuntimeError naming the lagging revision
  (ii)  at head                → no raise
  (iii) escape-hatch env set   → no raise even when behind
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
MERGE_REVISION = "261231_test_merge_of_heads"
_MERGE_DIR: Path | None = None


def _script_config(merge_dir: Path | None = None):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    if merge_dir is not None:
        versions = REPO_ROOT / "migrations" / "versions"
        cfg.set_main_option("version_locations", f"{versions}{os.pathsep}{merge_dir}")
    return cfg


def _alembic_config(db_url: str):
    cfg = _script_config(_MERGE_DIR)
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


@pytest.fixture(scope="module")
def merged_heads_dir(tmp_path_factory):
    from alembic.script import ScriptDirectory

    heads = ScriptDirectory.from_config(_script_config()).get_heads()
    if len(heads) < 2:
        return None
    directory = tmp_path_factory.mktemp("merged_heads")
    (directory / f"{MERGE_REVISION}.py").write_text(
        f'revision = "{MERGE_REVISION}"\ndown_revision = {tuple(sorted(heads))!r}\n'
        "branch_labels = None\ndepends_on = None\n\n\n"
        "def upgrade():\n    pass\n\n\ndef downgrade():\n    pass\n",
        encoding="utf-8",
    )
    return directory


@pytest.fixture(autouse=True)
def single_head_chain(merged_heads_dir, monkeypatch):
    if merged_heads_dir is None:
        yield
        return
    from src import db_pg

    monkeypatch.setattr(sys.modules[__name__], "_MERGE_DIR", merged_heads_dir)
    monkeypatch.setattr(db_pg, "_alembic_config", lambda: _script_config(merged_heads_dir))
    db_pg._build_script_directory.cache_clear()
    yield
    db_pg._build_script_directory.cache_clear()


def _head_and_prev() -> tuple[str, str]:
    """Return (head_revision, revision_immediately_below_head).

    Derived from the live script directory so the test never hardcodes a
    revision id that a future migration would invalidate.
    """
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(_script_config(_MERGE_DIR))

    head = script.get_current_head()
    prev = script.get_revision(head).down_revision
    assert prev, "expected at least two revisions in the chain"
    # down_revision can be a tuple for merge revisions; the chain here is
    # linear, but be defensive.
    if isinstance(prev, (tuple, list)):
        prev = prev[0]
    return head, prev


@pytest.fixture
def pg_under_app(pg_engine, monkeypatch):
    """Point ``src.db_pg.get_engine()`` at the per-test pgserver DB.

    ``assert_pg_at_head()`` resolves its connection through the module
    singleton, which reads ``DATABASE_URL``. Set it to the test engine's
    URL and dispose the singleton so the next ``get_engine()`` rebuilds
    against it. Tear down by disposing again so no other test inherits
    this engine.
    """
    from src import db_pg

    monkeypatch.setenv("DATABASE_URL", str(pg_engine.url))
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    db_pg.dispose()
    yield pg_engine
    db_pg.dispose()


def test_raises_when_behind_head(pg_under_app):
    """DB stamped one revision below head → RuntimeError naming it."""
    from alembic import command

    from src.db_pg import assert_pg_at_head

    head, prev = _head_and_prev()
    cfg = _alembic_config(str(pg_under_app.url))
    command.stamp(cfg, prev)

    with pytest.raises(RuntimeError) as exc:
        assert_pg_at_head()

    msg = str(exc.value)
    assert prev in msg, f"error should name the lagging revision {prev!r}: {msg}"
    assert head in msg, f"error should name the head revision {head!r}: {msg}"


def test_raises_when_never_stamped(pg_under_app):
    """No alembic_version row at all (current is None) → still raises."""
    from src.db_pg import assert_pg_at_head

    # pg_engine hands out a freshly DROP/CREATE'd public schema, so the
    # DB has never been stamped.
    head, _prev = _head_and_prev()
    with pytest.raises(RuntimeError) as exc:
        assert_pg_at_head()
    assert head in str(exc.value)


def test_no_raise_at_head(pg_under_app):
    """DB upgraded to head → assert_pg_at_head is a no-op."""
    from alembic import command

    from src.db_pg import assert_pg_at_head

    cfg = _alembic_config(str(pg_under_app.url))
    command.upgrade(cfg, "heads")

    assert_pg_at_head()  # must not raise


def test_escape_hatch_skips_check(pg_under_app, monkeypatch):
    """AGNES_SKIP_PG_REVISION_CHECK=1 → no raise even when behind."""
    from alembic import command

    from src.db_pg import assert_pg_at_head

    head, prev = _head_and_prev()
    cfg = _alembic_config(str(pg_under_app.url))
    command.stamp(cfg, prev)

    monkeypatch.setenv("AGNES_SKIP_PG_REVISION_CHECK", "1")
    assert_pg_at_head()  # must not raise despite being behind


def test_raises_db_ahead_when_revision_unknown(pg_under_app):
    """#641 review: a DB stamped with a revision this image's scripts don't
    contain (app rolled back after a newer image migrated) must say AHEAD —
    the remedy (roll the image forward / restore backup) is the opposite of
    the behind-head one (upgrade head)."""
    import sqlalchemy as sa

    from src.db_pg import assert_pg_at_head, get_engine

    head, _prev = _head_and_prev()
    engine = get_engine()
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(32) NOT NULL)"))
        conn.execute(sa.text("DELETE FROM alembic_version"))
        conn.execute(sa.text("INSERT INTO alembic_version (version_num) VALUES ('ffffffffffff')"))

    with pytest.raises(RuntimeError) as exc:
        assert_pg_at_head()

    msg = str(exc.value)
    assert "AHEAD" in msg, f"unknown revision must report DB-ahead: {msg}"
    assert "ffffffffffff" in msg
    assert head in msg


# ---------------------------------------------------------------------------
# ensure_pg_at_head — DuckDB-parity self-migration (issue #636, part 2).
#
# assert_pg_at_head turned silent write-breakage into a boot refusal; on
# deployments with no migrate step that refusal is a crash-loop on every
# release that carries a migration. ensure_pg_at_head closes the loop: when
# the DB is BEHIND it applies the pending migrations itself (serialized via
# a Postgres advisory lock), mirroring the DuckDB ladder's self-migration.
# AHEAD stays fail-closed (auto-rollback is never safe), and
# AGNES_PG_AUTO_MIGRATE=0 opts out for pipeline-controlled deployments.
# ---------------------------------------------------------------------------


def _current_revision(engine) -> str | None:
    import sqlalchemy as sa

    with engine.connect() as conn:
        try:
            return conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar()
        except Exception:
            return None


def test_ensure_auto_migrates_when_behind(pg_under_app):
    """DB at the revision below head → ensure runs the pending migration."""
    from alembic import command

    from src.db_pg import ensure_pg_at_head

    head, prev = _head_and_prev()
    cfg = _alembic_config(str(pg_under_app.url))
    command.upgrade(cfg, prev)  # real schema at prev, not just a stamp

    ensure_pg_at_head()  # must not raise

    assert _current_revision(pg_under_app) == head


def test_ensure_noop_at_head(pg_under_app):
    from alembic import command

    from src.db_pg import ensure_pg_at_head

    cfg = _alembic_config(str(pg_under_app.url))
    command.upgrade(cfg, "heads")

    ensure_pg_at_head()  # must not raise

    head, _ = _head_and_prev()
    assert _current_revision(pg_under_app) == head


def test_ensure_opt_out_keeps_fail_closed(pg_under_app, monkeypatch):
    """AGNES_PG_AUTO_MIGRATE=0 → behind-head still refuses to boot."""
    from alembic import command

    from src.db_pg import ensure_pg_at_head

    head, prev = _head_and_prev()
    cfg = _alembic_config(str(pg_under_app.url))
    command.upgrade(cfg, prev)
    monkeypatch.setenv("AGNES_PG_AUTO_MIGRATE", "0")

    with pytest.raises(RuntimeError) as exc:
        ensure_pg_at_head()
    assert prev in str(exc.value)
    assert _current_revision(pg_under_app) == prev  # untouched


def test_ensure_ahead_still_fails_closed(pg_under_app):
    """A revision unknown to this image (app rollback) is never auto-fixed."""
    import sqlalchemy as sa
    from alembic import command

    from src.db_pg import ensure_pg_at_head

    cfg = _alembic_config(str(pg_under_app.url))
    command.upgrade(cfg, "heads")
    with pg_under_app.connect() as conn:
        conn.execute(sa.text("UPDATE alembic_version SET version_num = 'ffffffffffff'"))
        conn.commit()

    with pytest.raises(RuntimeError) as exc:
        ensure_pg_at_head()
    assert "AHEAD" in str(exc.value)


def test_ensure_skip_env_short_circuits(pg_under_app, monkeypatch):
    """AGNES_SKIP_PG_REVISION_CHECK=1 → no migration, no raise."""
    from alembic import command

    from src.db_pg import ensure_pg_at_head

    _head, prev = _head_and_prev()
    cfg = _alembic_config(str(pg_under_app.url))
    command.upgrade(cfg, prev)
    monkeypatch.setenv("AGNES_SKIP_PG_REVISION_CHECK", "1")

    ensure_pg_at_head()  # must not raise

    assert _current_revision(pg_under_app) == prev  # untouched


def test_ensure_concurrent_callers_serialize(pg_under_app):
    """Two concurrent callers (app + a second replica) both succeed; the
    advisory lock serializes the upgrade and the late acquirer no-ops."""
    import threading

    from alembic import command

    from src.db_pg import ensure_pg_at_head

    head, prev = _head_and_prev()
    cfg = _alembic_config(str(pg_under_app.url))
    command.upgrade(cfg, prev)

    errors = []

    def run():
        try:
            ensure_pg_at_head()
        except Exception as exc:  # pragma: no cover - failure path
            errors.append(exc)

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)

    assert not errors
    assert _current_revision(pg_under_app) == head


def test_pg_revisions_no_migrationcontext_log_noise(pg_under_app, caplog):
    """The 30s health probe calls ``_pg_revisions()`` continuously; it
    must read the revision with a plain SELECT, not ``MigrationContext.configure``
    — the latter logs two ``alembic.runtime.migration`` INFO lines every call
    (thousands/day drowning real app logs). Revision value stays correct."""
    import logging

    from alembic import command

    from src.db_pg import _pg_revisions

    cfg = _alembic_config(str(pg_under_app.url))
    command.upgrade(cfg, "heads")

    head, _prev = _head_and_prev()
    with caplog.at_level(logging.INFO, logger="alembic.runtime.migration"):
        revisions = _pg_revisions()

    assert revisions.current == {head}
    assert revisions.heads == {head}
    assert revisions.at_head
    assert not revisions.db_ahead
    noise = [r for r in caplog.records if r.name.startswith("alembic.runtime.migration")]
    assert not noise, f"health probe logged alembic migration noise: {[r.message for r in noise]}"


@pytest.fixture
def parallel_heads_scripts(tmp_path, monkeypatch):
    from alembic.config import Config

    from src import db_pg

    versions = tmp_path / "versions"
    versions.mkdir()
    for rev, down in (("0001_base", None), ("0002_left", "0001_base"), ("0002_right", "0001_base")):
        (versions / f"{rev}.py").write_text(
            f'revision = "{rev}"\ndown_revision = {down!r}\nbranch_labels = None\ndepends_on = None\n\n'
            "def upgrade():\n    pass\n\n\ndef downgrade():\n    pass\n"
        )
    cfg = Config()
    cfg.set_main_option("script_location", str(tmp_path))
    monkeypatch.setattr(db_pg, "_alembic_config", lambda: cfg)
    db_pg._build_script_directory.cache_clear()
    yield db_pg._script_directory()
    db_pg._build_script_directory.cache_clear()


def _stamp_rows(engine, *rows: str) -> None:
    import sqlalchemy as sa

    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(255) NOT NULL)"))
        conn.execute(sa.text("DELETE FROM alembic_version"))
        for row in rows:
            conn.execute(sa.text("INSERT INTO alembic_version (version_num) VALUES (:v)"), {"v": row})


def test_database_at_two_parallel_heads_is_at_head(pg_under_app, parallel_heads_scripts):
    from src.db_pg import _pg_revisions, assert_pg_at_head

    _stamp_rows(pg_under_app, "0002_left", "0002_right")
    revisions = _pg_revisions()
    assert revisions.heads == {"0002_left", "0002_right"}
    assert revisions.at_head
    assert_pg_at_head()

    _stamp_rows(pg_under_app, "0002_left")
    with pytest.raises(RuntimeError, match="behind the application"):
        assert_pg_at_head()


def test_a_stamp_that_only_prefixes_a_known_id_is_refused(pg_under_app, parallel_heads_scripts):
    from src.db_pg import _pg_revisions, assert_pg_at_head

    _stamp_rows(pg_under_app, "0002_lef", "0002_right")

    assert _pg_revisions().unknown == {"0002_lef"}
    with pytest.raises(RuntimeError, match="do not contain"):
        assert_pg_at_head()


def test_unknown_row_next_to_known_heads_is_refused(pg_under_app, parallel_heads_scripts):
    from src.db_pg import _pg_revisions, assert_pg_at_head

    _stamp_rows(pg_under_app, "0002_left", "0002_right", "0009_from_a_newer_image")
    assert not _pg_revisions().at_head
    with pytest.raises(RuntimeError, match="AHEAD of the application") as exc:
        assert_pg_at_head()
    assert "0009_from_a_newer_image" in str(exc.value)


# ---------------------------------------------------------------------------
# Renumbered-revision repair (issue #2086).
#
# graph_ingest_runs shipped as revision id "0077_facts_ingest_runs", then got
# renumbered to "0078_facts_ingest_runs" when "0077_ontology_drafts" was
# inserted before it. A database that had already applied the old id is
# stranded: its stamped revision no longer exists in any image's
# ScriptDirectory, so it has graph_ingest_runs but is missing the
# ontology_drafts table the renumbering inserted ahead of it.
# ``ensure_pg_at_head()`` repairs this automatically via
# ``RENUMBERED_REVISION_REPAIRS``; ``assert_pg_at_head()`` (the check-only
# path) only names the repair.
# ---------------------------------------------------------------------------


def _build_legacy_pre_renumber_state(engine) -> None:
    """Reproduce the EXACT historical state issue #2086 stranded.

    Upgrades to the shared ancestor (``0076_facts_tables``), then applies
    the CURRENT ``0078_facts_ingest_runs`` module's ``upgrade()`` directly
    against the connection — its DDL is byte-identical to what the OLD
    ``"0077_facts_ingest_runs"`` id shipped before the rename (only the
    ``revision``/``down_revision`` fields and the file's position in the
    chain changed) — then stamps ``alembic_version`` to that old,
    now-orphaned string via raw SQL (``command.stamp`` would fail: the id
    is not in this image's ``ScriptDirectory``). The result has
    ``graph_ingest_runs`` but NOT ``ontology_drafts`` — exactly the gap the
    renumbering left behind for anyone who had already applied the old id.
    """
    import sqlalchemy as sa
    from alembic import command
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    cfg = _alembic_config(str(engine.url))
    command.upgrade(cfg, "0076_facts_tables")

    script = ScriptDirectory.from_config(cfg)
    rev = script.get_revision("0078_facts_ingest_runs")
    with engine.begin() as conn:
        migration_ctx = MigrationContext.configure(conn)
        with Operations.context(migration_ctx):
            rev.module.upgrade()
        conn.execute(sa.text("UPDATE alembic_version SET version_num = '0077_facts_ingest_runs'"))


def test_ensure_repairs_a_database_stranded_by_the_0077_renumbering(pg_under_app):
    """The exact issue #2086 scenario, end to end: ``ensure_pg_at_head()``
    must not raise, must create ``ontology_drafts``, and must finish at the
    REAL chain head — not merely at the repair's own ``stamp`` id."""
    import sqlalchemy as sa

    from src.db_pg import RENUMBERED_REVISION_REPAIRS, ensure_pg_at_head

    assert "0077_facts_ingest_runs" in RENUMBERED_REVISION_REPAIRS, (
        "this test exercises the registered #2086 repair; if it is ever "
        "removed, retarget it at the map's current historical entry"
    )

    _build_legacy_pre_renumber_state(pg_under_app)

    ensure_pg_at_head()  # must not raise

    inspector = sa.inspect(pg_under_app)
    assert inspector.has_table("ontology_drafts"), "repair must apply the skipped 0077_ontology_drafts DDL"
    assert inspector.has_table("graph_ingest_runs"), "the table the legacy id itself created must be untouched"

    head, _prev = _head_and_prev()
    with pg_under_app.connect() as conn:
        stamped = conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar()
    assert stamped == head, "must fall through to the real chain head, not stop at the repair's stamp id"


@pytest.mark.parametrize(
    ("old_id", "applied"),
    [
        ("0635_outline_source_kind", ("0636_outline_source_kind",)),
        ("0636_search_section_origin", ("0636_outline_source_kind", "0637_search_section_origin")),
    ],
)
def test_ensure_repairs_a_database_that_applied_a_renumbered_section_revision(pg_under_app, old_id, applied):
    import sqlalchemy as sa
    from alembic import command
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    from src.db_pg import ensure_pg_at_head

    cfg = _alembic_config(str(pg_under_app.url))
    command.upgrade(cfg, "0634_artifact_section_templates")
    script = ScriptDirectory.from_config(cfg)
    with pg_under_app.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            for revision in applied:
                script.get_revision(revision).module.upgrade()
        conn.execute(sa.text("UPDATE alembic_version SET version_num = :v"), {"v": old_id})

    ensure_pg_at_head()

    columns = {column["name"] for column in sa.inspect(pg_under_app).get_columns("session_facets")}
    assert {"reconcile_version", "agnes_release"} <= columns
    head, _prev = _head_and_prev()
    with pg_under_app.connect() as conn:
        assert conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar() == head


@pytest.mark.parametrize(
    ("old_id", "base", "skipped_tables"),
    [
        ("0668_search_index", "0667_facet_embeddings_per_model", ("decision_offers", "brain_conflict_comments")),
        ("0677_search_index", "0676_brain_pages_brains", ("brain_conflict_comments",)),
    ],
)
def test_ensure_boots_a_database_stamped_with_an_earlier_search_index_id(pg_under_app, old_id, base, skipped_tables):
    import sqlalchemy as sa
    from alembic import command
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    from src.db_pg import ensure_pg_at_head

    cfg = _alembic_config(str(pg_under_app.url))
    command.upgrade(cfg, base)
    script = ScriptDirectory.from_config(cfg)
    with pg_under_app.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            script.get_revision("0678_search_index").module.upgrade()
        conn.execute(sa.text("UPDATE alembic_version SET version_num = :v"), {"v": old_id})

    ensure_pg_at_head()

    inspector = sa.inspect(pg_under_app)
    assert inspector.has_table("search_documents") and inspector.has_table("search_vectors")
    assert all(inspector.has_table(table) for table in skipped_tables)
    head, _prev = _head_and_prev()
    with pg_under_app.connect() as conn:
        assert conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar() == head


@pytest.mark.parametrize(
    ("old_id", "base", "replayed_tables"),
    [
        (
            "0710_personal_agent_merged",
            "0709_artifact_prepared_numbers",
            ("document_source_collections", "document_reader_workbooks", "memory_signal_placements"),
        ),
        ("0716_personal_agent_merged", "0715_ontology_type_undo", ("memory_signal_placements",)),
        (
            "0717_personal_agent_merged",
            "0716_memory_signal_placements",
            ("account_email_changes", "account_merges"),
        ),
    ],
)
def test_ensure_boots_a_database_stamped_with_an_earlier_personal_agent_merged_id(
    pg_under_app, old_id, base, replayed_tables
):
    import sqlalchemy as sa
    from alembic import command
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    from src.db_pg import ensure_pg_at_head

    cfg = _alembic_config(str(pg_under_app.url))
    command.upgrade(cfg, base)
    script = ScriptDirectory.from_config(cfg)
    with pg_under_app.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            script.get_revision("0720_personal_agent_merged").module.upgrade()
        conn.execute(sa.text("SET LOCAL session_replication_role = replica"))
        conn.execute(
            sa.text(
                "INSERT INTO personal_agents (user_id, agent_id, merged_agent_id) VALUES ('u1', 'ag-default', 'ag-cos')"
            )
        )
        conn.execute(sa.text("UPDATE alembic_version SET version_num = :v"), {"v": old_id})

    ensure_pg_at_head()

    inspector = sa.inspect(pg_under_app)
    assert all(inspector.has_table(table) for table in replayed_tables)
    head, _prev = _head_and_prev()
    with pg_under_app.connect() as conn:
        assert conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar() == head
        binding = conn.execute(sa.text("SELECT agent_id, merged_agent_id FROM personal_agents")).one()
    assert tuple(binding) == ("ag-default", "ag-cos")


@pytest.mark.parametrize(
    ("old_id", "base"),
    [
        ("0718_personal_agent_merged", "0717_account_merges"),
        ("0719_personal_agent_merged", "0718_session_event_telemetry_row"),
    ],
)
def test_ensure_repair_keeps_section_vectors_in_row_before_advancing_the_stamp(pg_under_app, old_id, base):
    import sqlalchemy as sa
    from alembic import command
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    from src.db_pg import ensure_pg_at_head

    with pg_under_app.connect() as conn:
        if conn.execute(sa.text("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'")).first() is None:
            pytest.skip("pgvector is not installed on the test Postgres server, so the storage change cannot run")

    storage_sql = sa.text(
        "SELECT attstorage FROM pg_attribute "
        "WHERE attrelid = 'artifact_search_sections'::regclass AND attname = 'embedding'"
    )
    cfg = _alembic_config(str(pg_under_app.url))
    command.upgrade(cfg, base)
    script = ScriptDirectory.from_config(cfg)
    with pg_under_app.begin() as conn:
        conn.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.execute(
            sa.text("ALTER TABLE artifact_search_sections ALTER COLUMN embedding TYPE vector USING NULL::vector")
        )
        conn.execute(sa.text("ALTER TABLE artifact_search_sections ALTER COLUMN embedding SET STORAGE EXTERNAL"))
        with Operations.context(MigrationContext.configure(conn)):
            script.get_revision("0720_personal_agent_merged").module.upgrade()
        conn.execute(sa.text("UPDATE alembic_version SET version_num = :v"), {"v": old_id})
    with pg_under_app.connect() as conn:
        assert conn.execute(storage_sql).scalar() == "e"

    ensure_pg_at_head()

    head, _prev = _head_and_prev()
    with pg_under_app.connect() as conn:
        assert conn.execute(storage_sql).scalar() == "m"
        assert conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar() == head


def test_ensure_repair_is_idempotent_against_a_half_applied_prior_attempt(pg_under_app):
    """A crash between the repair's DDL and its re-stamp (or a manual
    operator fix applying the same DDL by hand) leaves ``ontology_drafts``
    already created while ``alembic_version`` is still the stranded id.
    Retrying must not crash the boot loop on ``CREATE TABLE`` of an
    existing table."""
    import sqlalchemy as sa
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    from src.db_pg import ensure_pg_at_head

    _build_legacy_pre_renumber_state(pg_under_app)

    # Simulate the half-run by hand: apply the repair's DDL directly, but
    # leave alembic_version at the stranded id, as if a previous
    # ensure_pg_at_head() call crashed after this statement but before its
    # UPDATE.
    cfg = _alembic_config(str(pg_under_app.url))
    script = ScriptDirectory.from_config(cfg)
    rev = script.get_revision("0077_ontology_drafts")
    with pg_under_app.begin() as conn:
        migration_ctx = MigrationContext.configure(conn)
        with Operations.context(migration_ctx):
            rev.module.upgrade()

    ensure_pg_at_head()  # must not raise despite ontology_drafts pre-existing

    head, _prev = _head_and_prev()
    with pg_under_app.connect() as conn:
        stamped = conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar()
    assert stamped == head


def test_repair_finishes_a_revision_with_an_existing_column_and_refuses_a_schema_it_left_short(
    pg_under_app, monkeypatch
):
    import sqlalchemy as sa
    from alembic import command

    from src import db_pg

    cfg = _alembic_config(str(pg_under_app.url))
    command.upgrade(cfg, "0462_agent_settings_versions")
    command.upgrade(cfg, "0464_ops_turn_outcomes")
    with pg_under_app.begin() as conn:
        conn.execute(sa.text("ALTER TABLE chat_channel_messages ADD COLUMN agent_id VARCHAR"))
        conn.execute(sa.text("DROP INDEX idx_ontology_drafts_created_by"))
        conn.execute(sa.text("DELETE FROM alembic_version"))
        conn.execute(sa.text("INSERT INTO alembic_version VALUES ('0463_ops_turn_outcomes')"))

    db_pg.ensure_pg_at_head()

    head, _prev = _head_and_prev()
    inspector = sa.inspect(pg_under_app)
    assert _current_revision(pg_under_app) == head
    assert "approval" in {c["name"] for c in inspector.get_columns("agent_exchange_policies")}

    stranded = "0468_guard_stops_at_the_table"
    monkeypatch.setitem(
        db_pg.RENUMBERED_REVISION_REPAIRS,
        stranded,
        db_pg._RenumberedRevisionRepair(apply=("0468_data_app_user_tags",), stamp=head),
    )
    with pg_under_app.begin() as conn:
        conn.execute(sa.text("DROP INDEX ix_data_app_user_tags_user_tag"))
        conn.execute(sa.text("UPDATE alembic_version SET version_num = :v"), {"v": stranded})

    for _boot in range(2):
        with pytest.raises(RuntimeError, match="ix_data_app_user_tags_user_tag"):
            db_pg.ensure_pg_at_head()
        assert _current_revision(pg_under_app) == head

    monkeypatch.setenv("AGNES_PG_AUTO_MIGRATE", "0")
    with pytest.raises(RuntimeError, match="ix_data_app_user_tags_user_tag"):
        db_pg.ensure_pg_at_head()
    monkeypatch.delenv("AGNES_PG_AUTO_MIGRATE")

    with pg_under_app.begin() as conn:
        conn.execute(sa.text("CREATE INDEX ix_data_app_user_tags_user_tag ON data_app_user_tags (user_id, tag)"))

    db_pg.ensure_pg_at_head()
    with pg_under_app.connect() as conn:
        assert db_pg._repairs_awaiting_schema_check(conn) == []

    stranded = "0077_docstring_names_a_table"
    monkeypatch.setitem(
        db_pg.RENUMBERED_REVISION_REPAIRS,
        stranded,
        db_pg._RenumberedRevisionRepair(apply=("0077_ontology_drafts",), stamp=head),
    )
    with pg_under_app.begin() as conn:
        conn.execute(sa.text("ALTER TABLE semantic_models ALTER COLUMN name DROP NOT NULL"))
        conn.execute(sa.text("UPDATE alembic_version SET version_num = :v"), {"v": stranded})

    db_pg.ensure_pg_at_head()
    assert _current_revision(pg_under_app) == head


@pytest.mark.parametrize("between", ["nothing", "pruned_before_the_check", "a_notification_before_each_count"])
def test_repair_accepts_the_indexes_a_replayed_revision_deferred_on_a_large_table(pg_under_app, monkeypatch, between):
    import alembic.util.pyfiles
    import sqlalchemy as sa
    from alembic import command

    from src import db_pg

    load_module_py = alembic.util.pyfiles.load_module_py
    arrivals = iter(range(1, 100))

    def load_with_a_low_inbox_push_threshold(module_id, path):
        module = load_module_py(module_id, path)
        if getattr(module, "revision", None) != "0642_inbox_push":
            return module
        if between != "a_notification_before_each_count":
            module._LARGE_TABLE_ROW_THRESHOLD = 0
            return module
        module._LARGE_TABLE_ROW_THRESHOLD = 1
        count = module._is_large

        def count_after_a_notification_arrives(bind, table):
            if table == "notifications":
                bind.execute(
                    sa.text(
                        "INSERT INTO notifications (id, user_id, kind, title, event_key) "
                        "VALUES (:id, 'inbox-user', 'mention', 'Hello', :id)"
                    ),
                    {"id": f"arrival-{next(arrivals)}"},
                )
            return count(bind, table)

        module._is_large = count_after_a_notification_arrives
        return module

    monkeypatch.setattr(alembic.util.pyfiles, "load_module_py", load_with_a_low_inbox_push_threshold)
    stranded = "0642_inbox_push_old"
    monkeypatch.setitem(
        db_pg.RENUMBERED_REVISION_REPAIRS,
        stranded,
        db_pg._RenumberedRevisionRepair(apply=("0642_inbox_push",), stamp="0642_inbox_push"),
    )
    command.upgrade(_alembic_config(str(pg_under_app.url)), "0641_chat_card_facts")
    with pg_under_app.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email) VALUES ('inbox-user', 'inbox@example.com')"))
        if between != "a_notification_before_each_count":
            conn.execute(
                sa.text(
                    "INSERT INTO notifications (id, user_id, kind, title, event_key) "
                    "VALUES ('inbox-note', 'inbox-user', 'mention', 'Hello', 'inbox-event')"
                )
            )
        conn.execute(sa.text("UPDATE alembic_version SET version_num = :v"), {"v": stranded})
    if between == "pruned_before_the_check":
        apply_repair = db_pg._apply_renumbered_revision_repair

        def apply_repair_then_prune_notifications(engine, current):
            apply_repair(engine, current)
            with engine.begin() as conn:
                conn.execute(sa.text("DELETE FROM notifications"))

        monkeypatch.setattr(db_pg, "_apply_renumbered_revision_repair", apply_repair_then_prune_notifications)

    db_pg.ensure_pg_at_head()

    head, _prev = _head_and_prev()
    assert _current_revision(pg_under_app) == head
    with pg_under_app.connect() as conn:
        assert db_pg._repairs_awaiting_schema_check(conn) == []
    inspector = sa.inspect(pg_under_app)
    notification_indexes = {i["name"] for i in inspector.get_indexes("notifications")}
    assert ("ix_notifications_push_pending" in notification_indexes) is (between == "a_notification_before_each_count")
    assert {"ix_push_deliveries_notification", "ix_push_deliveries_unsummarized"} <= {
        i["name"] for i in inspector.get_indexes("push_deliveries")
    }


def test_ensure_repairs_a_dev_database_stranded_by_a_renumber_through_its_repair_file(
    pg_under_app, tmp_path, monkeypatch
):
    import sqlalchemy as sa
    from alembic import command
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    from src import db_pg

    stranded = "0271_memory_open_questions"
    repair_dir = tmp_path / "migrations" / "renumbered"
    repair_dir.mkdir(parents=True)
    (repair_dir / f"{stranded}.json").write_text(
        json.dumps({"apply": ["0271_slack_thread_per_user"], "stamp": "0272_memory_open_questions"}),
        encoding="utf-8",
    )
    repairs = db_pg.load_renumbered_revision_repairs(tmp_path / "migrations" / "renumbered")
    monkeypatch.setattr(db_pg, "RENUMBERED_REVISION_REPAIRS", {**db_pg.RENUMBERED_REVISION_REPAIRS, **repairs})

    cfg = _alembic_config(str(pg_under_app.url))
    command.upgrade(cfg, "0270_agent_memory_provenance")
    rev = ScriptDirectory.from_config(cfg).get_revision("0272_memory_open_questions")
    with pg_under_app.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            rev.module.upgrade()
        conn.execute(sa.text("UPDATE alembic_version SET version_num = :v"), {"v": stranded})

    db_pg.ensure_pg_at_head()

    head, _prev = _head_and_prev()
    with pg_under_app.connect() as conn:
        stamped = conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar()
        slack_index = conn.execute(
            sa.text("SELECT indexdef FROM pg_indexes WHERE indexname = 'uq_chat_sessions_slack_thread'")
        ).scalar()
    assert stamped == head
    assert "user_email" in slack_index
    assert sa.inspect(pg_under_app).has_table("memory_open_questions")


def test_ensure_repair_runs_a_revision_that_reads_its_alembic_config(pg_under_app):
    import sqlalchemy as sa
    from alembic import command
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    from src.db_pg import RENUMBERED_REVISION_REPAIRS, ensure_pg_at_head

    stranded = "0435_usage_session_started_idx"
    assert list(RENUMBERED_REVISION_REPAIRS[stranded]["apply"]) == ["0435_ops_memory_cost_columns"]
    cfg = _alembic_config(str(pg_under_app.url))
    command.upgrade(cfg, "0434_agent_max_run_minutes")
    rev = ScriptDirectory.from_config(cfg).get_revision("0436_usage_session_started_idx")
    with pg_under_app.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            rev.module.upgrade()
        conn.execute(sa.text("UPDATE alembic_version SET version_num = :v"), {"v": stranded})

    ensure_pg_at_head()

    head, _prev = _head_and_prev()
    with pg_under_app.connect() as conn:
        stamped = conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar()
    assert stamped == head
    assert "ops_memory_checks_daily" in sa.inspect(pg_under_app).get_view_names()


def test_assert_pg_at_head_raises_stranded_not_ahead_on_the_legacy_state(pg_under_app):
    """The un-repaired legacy state must raise the Part-2 STRANDED message,
    never the AHEAD one — and ``assert_pg_at_head()`` is the check-only
    path, so it must not have touched the schema at all."""
    import sqlalchemy as sa

    from src.db_pg import assert_pg_at_head

    _build_legacy_pre_renumber_state(pg_under_app)

    with pytest.raises(RuntimeError) as exc:
        assert_pg_at_head()

    msg = str(exc.value)
    assert "STRANDED" in msg
    assert "Postgres schema is AHEAD of the application" not in msg
    assert "0077_facts_ingest_runs" in msg

    inspector = sa.inspect(pg_under_app)
    assert not inspector.has_table("ontology_drafts")
    with pg_under_app.connect() as conn:
        stamped = conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar()
    assert stamped == "0077_facts_ingest_runs"


def test_ensure_refuses_before_any_repair_when_another_row_is_unknown(pg_under_app):
    import sqlalchemy as sa

    from src.db_pg import ensure_pg_at_head

    _build_legacy_pre_renumber_state(pg_under_app)
    with pg_under_app.begin() as conn:
        conn.execute(sa.text("INSERT INTO alembic_version (version_num) VALUES ('0999_from_the_future')"))

    with pytest.raises(RuntimeError, match="AHEAD"):
        ensure_pg_at_head()

    assert not sa.inspect(pg_under_app).has_table("ontology_drafts")
    with pg_under_app.connect() as conn:
        rows = set(conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalars())
    assert rows == {"0077_facts_ingest_runs", "0999_from_the_future"}


def test_ensure_refuses_an_unknown_row_written_while_it_waited_for_the_lock(pg_under_app):
    import threading

    import sqlalchemy as sa
    from alembic import command

    from src.db_pg import _PG_MIGRATE_LOCK_KEY, ensure_pg_at_head
    from tests._wait import wait_until

    _head, prev = _head_and_prev()
    command.upgrade(_alembic_config(str(pg_under_app.url)), prev)

    errors: list[BaseException] = []

    def run():
        try:
            ensure_pg_at_head()
        except BaseException as exc:
            errors.append(exc)

    with pg_under_app.connect() as holder:
        holder.execute(sa.text("SELECT pg_advisory_lock(:key)"), {"key": _PG_MIGRATE_LOCK_KEY})
        worker = threading.Thread(target=run)
        worker.start()
        with pg_under_app.connect() as probe:
            wait_until(
                lambda: probe.execute(
                    sa.text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted")
                ).scalar(),
                timeout=30,
            )
        with pg_under_app.begin() as conn:
            conn.execute(sa.text("INSERT INTO alembic_version (version_num) VALUES ('0999_from_the_future')"))
        holder.execute(sa.text("SELECT pg_advisory_unlock(:key)"), {"key": _PG_MIGRATE_LOCK_KEY})
        holder.commit()
    worker.join(timeout=120)

    assert len(errors) == 1 and "AHEAD" in str(errors[0])
    with pg_under_app.connect() as conn:
        rows = set(conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalars())
    assert rows == {prev, "0999_from_the_future"}


@pytest.mark.parametrize(
    ("stranded", "base"),
    [("0383_home_layout", "0379_agnes_ops_views"), ("0382_home_pins", "0379_agnes_ops_views")],
)
def test_ensure_repairs_a_home_stack_database_with_every_skipped_revision(pg_under_app, stranded, base):
    import sqlalchemy as sa
    from alembic import command
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    from src.db_pg import RENUMBERED_REVISION_REPAIRS, ensure_pg_at_head

    stamp = RENUMBERED_REVISION_REPAIRS[stranded]["stamp"]
    branch_revisions = ["0384_agent_avatars", "0385_agent_avatar_shape", "0386_home_pins", "0387_home_layout"]
    branch_revisions = branch_revisions[: branch_revisions.index(stamp) + 1]

    cfg = _alembic_config(str(pg_under_app.url))
    command.upgrade(cfg, base)
    script = ScriptDirectory.from_config(cfg)
    with pg_under_app.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            for rev_id in branch_revisions:
                script.get_revision(rev_id).module.upgrade()
        conn.execute(sa.text("UPDATE alembic_version SET version_num = :v"), {"v": stranded})

    ensure_pg_at_head()

    inspector = sa.inspect(pg_under_app)
    assert inspector.has_table("artifact_working_copies")
    assert "publish_token" in {c["name"] for c in inspector.get_columns("artifact_versions")}
    assert "idx_usage_events_session_file" in {i["name"] for i in inspector.get_indexes("usage_events")}
    head, _prev = _head_and_prev()
    with pg_under_app.connect() as conn:
        assert conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar() == head


@pytest.mark.parametrize(
    ("stranded", "base", "branch_revisions"),
    [
        (
            "0465_chat_early_admission",
            "0463_agent_exchanges",
            ["0464_ops_turn_outcomes", "0497_chat_early_admission"],
        ),
        (
            "0466_copilot_background_runs",
            "0463_agent_exchanges",
            ["0464_ops_turn_outcomes", "0497_chat_early_admission", "0498_copilot_background_runs"],
        ),
        (
            "0479_llm_call_intents",
            "0475_graph_merge_log",
            [
                "0497_chat_early_admission",
                "0498_copilot_background_runs",
                "0499_copilot_gateway_foreground",
                "0500_llm_call_intents",
            ],
        ),
        (
            "0499_llm_call_intents",
            "0495_artifact_visits_reader",
            [
                "0497_chat_early_admission",
                "0498_copilot_background_runs",
                "0499_copilot_gateway_foreground",
                "0500_llm_call_intents",
            ],
        ),
    ],
)
def test_ensure_repairs_a_published_chat_branch_without_replaying_its_existing_ancestors(
    pg_under_app, stranded, base, branch_revisions, caplog
):
    import json

    import sqlalchemy as sa
    from alembic import command
    from alembic.operations import Operations
    from alembic.runtime.environment import EnvironmentContext
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    from src.db_pg import ensure_pg_at_head

    cfg = _alembic_config(str(pg_under_app.url))
    command.upgrade(cfg, base)
    script = ScriptDirectory.from_config(cfg)
    with pg_under_app.begin() as conn:
        context = MigrationContext.configure(conn, environment_context=EnvironmentContext(cfg, script))
        with Operations.context(context):
            for revision_id in branch_revisions:
                script.get_revision(revision_id).module.upgrade()
        conn.execute(sa.text("UPDATE alembic_version SET version_num = :v"), {"v": stranded})
        conn.execute(sa.text("INSERT INTO users (id, email) VALUES ('repair-user', 'repair@example.com')"))
        conn.execute(
            sa.text(
                "INSERT INTO chat_sessions (id, user_email, surface) "
                "VALUES ('repair-chat', 'repair@example.com', 'web')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO chat_messages (id, session_id, role, content) "
                "VALUES ('repair-message', 'repair-chat', 'user', 'Continue this work')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO chat_turns (chat_id, turn_id, seq, generation, user_email, exec_state, "
                "user_message_id, admission_payload) VALUES ('repair-chat', 'repair-pending', 1, NULL, "
                "'repair@example.com', 'pending', 'repair-message', CAST(:payload AS jsonb))"
            ),
            {
                "payload": json.dumps(
                    {
                        "v": 1,
                        "actor_user_id": "repair-user",
                        "request_digest": "a" * 64,
                        "dispatch": {"text": "Continue this work"},
                        "start_deadline_at": "2099-01-01T00:00:00+00:00",
                        "client_msg_id": "repair-client-message",
                    }
                )
            },
        )
        conn.execute(
            sa.text(
                "INSERT INTO jobs (id, kind, payload_json, created_at) "
                "VALUES ('repair-job', 'background_work', :payload, now())"
            ),
            {"payload": json.dumps({"goal": "finish"})},
        )
        preserved = {
            "users": ["id", "email"],
            "chat_sessions": ["id", "user_email", "surface"],
            "chat_messages": ["id", "session_id", "role", "content"],
            "chat_turns": [
                "chat_id",
                "turn_id",
                "seq",
                "generation",
                "user_email",
                "exec_state",
                "user_message_id",
                "admission_payload",
            ],
            "jobs": ["id", "kind", "payload_json", "created_at"],
        }
        if "0498_copilot_background_runs" in branch_revisions:
            conn.execute(
                sa.text(
                    "INSERT INTO copilot_background_runs (job_id, run_id, parent_session_id, parent_turn_id, "
                    "actor_user_id, agent_id, invocation_id, goal_digest, owner_gateway, owner_generation, "
                    "sandbox_id, runner_pid, limits, session_ids, updates) VALUES ('repair-job', 'repair-run', "
                    "'repair-chat', 'repair-parent-turn', 'repair-user', 'repair-agent', 'repair-invocation', "
                    ":digest, 'repair-gateway', 7, 'repair-sandbox', 123, '{}', "
                    "CAST(:sessions AS jsonb), CAST(:updates AS jsonb))"
                ),
                {
                    "digest": "b" * 64,
                    "sessions": json.dumps(["repair-chat"]),
                    "updates": json.dumps([{"message": "Working"}]),
                },
            )
            conn.execute(
                sa.text(
                    "INSERT INTO agent_job_deliveries (id, job_id, event_id, destination_type, destination_id, "
                    "payload_json, next_attempt_at) VALUES ('repair-delivery', 'repair-job', 'repair-event', "
                    "'background_topic', 'repair-chat', '{}', now())"
                )
            )
            preserved["copilot_background_runs"] = [
                "job_id",
                "run_id",
                "parent_session_id",
                "parent_turn_id",
                "actor_user_id",
                "agent_id",
                "invocation_id",
                "goal_digest",
                "owner_gateway",
                "owner_generation",
                "sandbox_id",
                "runner_pid",
                "limits",
                "session_ids",
                "updates",
            ]
            preserved["agent_job_deliveries"] = [
                "id",
                "job_id",
                "event_id",
                "destination_type",
                "destination_id",
                "payload_json",
                "next_attempt_at",
            ]
        if "0500_llm_call_intents" in branch_revisions:
            conn.execute(
                sa.text(
                    "INSERT INTO llm_call_intents (call_id, session_id, turn_id, policy_source) "
                    "VALUES ('repair-call', 'repair-chat', 'repair-parent-turn', 'auto')"
                )
            )
            preserved["llm_call_intents"] = ["call_id", "session_id", "turn_id", "policy_source"]
        before = _preserved_values(conn, preserved)

    ensure_pg_at_head()
    ensure_pg_at_head()

    with pg_under_app.connect() as conn:
        after = _preserved_values(conn, preserved)
    assert after == before
    inspector = sa.inspect(pg_under_app)
    assert inspector.has_table("copilot_background_runs")
    assert inspector.has_table("artifact_spaces")
    assert not inspector.has_table("artifact_collections")
    assert inspector.has_table("data_app_user_tags")
    assert "approval" in {c["name"] for c in inspector.get_columns("agent_exchange_policies")}
    assert "kind" in {c["name"] for c in inspector.get_columns("home_pins")}
    assert "route_hop" in {c["name"] for c in inspector.get_columns("llm_calls")}
    assert {"user_id", "reader_binding"} <= {c["name"] for c in inspector.get_columns("artifact_visits")}
    assert _current_revision(pg_under_app) == script.get_current_head()
    assert "looks already applied" not in caplog.text
    assert "skips what already exists" not in caplog.text


def _preserved_values(conn, columns_by_table: dict[str, list[str]]) -> dict[str, list[tuple]]:
    import sqlalchemy as sa

    return {
        table: [tuple(row) for row in conn.execute(sa.text(f"SELECT {', '.join(columns)} FROM {table} ORDER BY 1"))]
        for table, columns in columns_by_table.items()
    }


SETTINGS_CHANGE_WITHDRAWN_BASE_BY_OLD_STAMP = {
    "0635_settings_change_withdrawn": "0634_artifact_section_templates",
    "0636_settings_change_withdrawn": "0635_session_facets_rule_version",
    "0638_settings_change_withdrawn": "0637_search_section_origin",
    "0640_settings_change_withdrawn": "0639_artifact_wc_md_edits",
    "0641_settings_change_withdrawn": "0640_drop_co_sessions",
    "0642_settings_change_withdrawn": "0641_chat_card_facts",
    "0643_settings_change_withdrawn": "0642_inbox_push",
    "0644_settings_change_withdrawn": "0643_pkg_quality_reports",
    "0645_settings_change_withdrawn": "0644_computer_held_profile",
    "0646_settings_change_withdrawn": "0645_session_facets_brain_use",
    "0647_settings_change_withdrawn": "0646_artifact_data_approvals",
    "0648_settings_change_withdrawn": "0647_cq_recertified_notices",
    "0650_settings_change_withdrawn": "0649_ops_llm_user_daily_filter",
    "0651_settings_change_withdrawn": "0650_artifact_certified_locks",
    "0658_settings_change_withdrawn": "0657_claims_file_corpus_index",
    "0659_settings_change_withdrawn": "0658_user_agent_listings",
    "0660_settings_change_withdrawn": "0659_mcp_oauth_rejected_at",
    "0661_settings_change_withdrawn": "0660_query_input_fingerprints",
    "0662_settings_change_withdrawn": "0661_agent_task_outside_origin",
    "0663_settings_change_withdrawn": "0662_artifact_vectors",
    "0664_settings_change_withdrawn": "0663_chat_admin_changes",
    "0665_settings_change_withdrawn": "0664_revoke_orphan_credentials",
}


def _settings_change_withdrawn_old_stamps() -> list[str]:
    on_disk = {path.stem for path in (REPO_ROOT / "migrations" / "renumbered").glob("*_settings_change_withdrawn.json")}
    return sorted(on_disk | set(SETTINGS_CHANGE_WITHDRAWN_BASE_BY_OLD_STAMP))


@pytest.mark.parametrize("old_stamp", _settings_change_withdrawn_old_stamps())
def test_ensure_repairs_a_database_stamped_before_settings_change_withdrawn_was_renumbered(pg_under_app, old_stamp):
    import sqlalchemy as sa
    from alembic import command
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    from src.db_pg import RENUMBERED_REVISION_REPAIRS, ensure_pg_at_head
    from tests.db_pg._schema_replay import drop_public

    assert old_stamp in RENUMBERED_REVISION_REPAIRS, f"{old_stamp} was published; keep its repair map"
    assert old_stamp in SETTINGS_CHANGE_WITHDRAWN_BASE_BY_OLD_STAMP, f"pin the revision {old_stamp} was built on"
    base_revision = SETTINGS_CHANGE_WITHDRAWN_BASE_BY_OLD_STAMP[old_stamp]
    stamp = RENUMBERED_REVISION_REPAIRS[old_stamp]["stamp"]
    cfg = _alembic_config(str(pg_under_app.url))
    script = ScriptDirectory.from_config(cfg)
    command.upgrade(cfg, base_revision)
    with pg_under_app.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            script.get_revision(stamp).module.upgrade()
        conn.execute(sa.text("UPDATE alembic_version SET version_num = :old"), {"old": old_stamp})
    withdrawal_objects_before = _settings_change_withdrawal_objects(pg_under_app)
    assert _missing_withdrawal_objects(withdrawal_objects_before) == []

    ensure_pg_at_head()

    repaired_schema = _public_schema(pg_under_app)
    assert _settings_change_withdrawal_objects(pg_under_app) == withdrawal_objects_before
    head = script.get_current_head()
    assert stamp in {r.revision for r in script.iterate_revisions(head, base_revision)}
    assert _current_revision(pg_under_app) == head
    drop_public(pg_under_app)
    command.upgrade(cfg, "heads")
    assert _schema_drift(repaired_schema, _public_schema(pg_under_app)) == {}


SETTINGS_CHANGE_WITHDRAWAL_OBJECTS = {
    "ck_agent_settings_changes_status": ("pg_constraint", "conname", "pg_get_constraintdef(oid)", "'withdrawn'"),
    "ix_agent_settings_changes_session": ("pg_class", "relname", "pg_get_indexdef(oid)", "(session_id, created_at)"),
}


def _settings_change_withdrawal_objects(engine) -> dict[str, tuple]:
    import sqlalchemy as sa

    with engine.connect() as conn:
        return {
            name: tuple(
                conn.execute(
                    sa.text(f"SELECT oid, {definition} FROM {catalog} WHERE {name_column} = :name"), {"name": name}
                ).one_or_none()
                or (None, None)
            )
            for name, (catalog, name_column, definition, _) in SETTINGS_CHANGE_WITHDRAWAL_OBJECTS.items()
        }


def _missing_withdrawal_objects(objects: dict[str, tuple]) -> list[str]:
    return [
        name
        for name, (oid, definition) in objects.items()
        if oid is None or SETTINGS_CHANGE_WITHDRAWAL_OBJECTS[name][3] not in definition
    ]


_PUBLIC_SCHEMA_QUERIES = {
    "extensions": "SELECT extname FROM pg_extension",
    "tables": (
        "SELECT c.relname, c.relkind, c.relpersistence, c.relrowsecurity, c.relforcerowsecurity,"
        " pg_get_partkeydef(c.oid), pg_get_expr(c.relpartbound, c.oid) FROM pg_class c"
        " JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'f')"
    ),
    "columns": (
        "SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull,"
        " pg_get_expr(d.adbin, d.adrelid), a.attidentity, a.attgenerated, co.collname"
        " FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace"
        " LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum"
        " LEFT JOIN pg_collation co ON co.oid = a.attcollation"
        " WHERE n.nspname = 'public' AND a.attnum > 0 AND NOT a.attisdropped AND c.relkind IN ('r', 'p', 'f', 'v', 'm')"
    ),
    "constraints": (
        "SELECT cl.relname, co.conname, pg_get_constraintdef(co.oid) FROM pg_constraint co"
        " JOIN pg_class cl ON cl.oid = co.conrelid JOIN pg_namespace n ON n.oid = co.connamespace"
        " WHERE n.nspname = 'public'"
    ),
    "indexes": (
        "SELECT t.relname, i.relname, pg_get_indexdef(i.oid) FROM pg_index x"
        " JOIN pg_class i ON i.oid = x.indexrelid JOIN pg_class t ON t.oid = x.indrelid"
        " JOIN pg_namespace n ON n.oid = i.relnamespace WHERE n.nspname = 'public'"
    ),
    "views": (
        "SELECT c.relname, c.relkind, pg_get_viewdef(c.oid, true) FROM pg_class c"
        " JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relkind IN ('v', 'm')"
    ),
    "sequences": (
        "SELECT sequencename, data_type::text, start_value, min_value, max_value, increment_by, cycle, cache_size"
        " FROM pg_sequences WHERE schemaname = 'public'"
    ),
    "functions": (
        "SELECT p.proname, pg_get_function_identity_arguments(p.oid), pg_get_functiondef(p.oid) FROM pg_proc p"
        " JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'public' AND p.prokind IN ('f', 'p')"
    ),
    "aggregates": (
        "SELECT p.proname, pg_get_function_identity_arguments(p.oid) FROM pg_proc p"
        " JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = 'public' AND p.prokind = 'a'"
    ),
    "triggers": (
        "SELECT c.relname, t.tgname, pg_get_triggerdef(t.oid, true), t.tgenabled FROM pg_trigger t"
        " JOIN pg_class c ON c.oid = t.tgrelid JOIN pg_namespace n ON n.oid = c.relnamespace"
        " WHERE n.nspname = 'public' AND NOT t.tgisinternal"
    ),
    "types": (
        "SELECT t.typname, t.typtype, format_type(t.typbasetype, t.typtypmod), t.typnotnull, t.typdefault,"
        " (SELECT array_agg(e.enumlabel ORDER BY e.enumsortorder) FROM pg_enum e WHERE e.enumtypid = t.oid)::text,"
        " (SELECT array_agg(pg_get_constraintdef(k.oid) ORDER BY k.conname) FROM pg_constraint k"
        " WHERE k.contypid = t.oid)::text"
        " FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace"
        " WHERE n.nspname = 'public' AND t.typtype IN ('e', 'd')"
    ),
    "policies": (
        "SELECT tablename, policyname, permissive, roles::text, cmd, qual, with_check"
        " FROM pg_policies WHERE schemaname = 'public'"
    ),
}


def _public_schema(engine) -> dict[str, set[tuple]]:
    import sqlalchemy as sa

    with engine.connect() as conn:
        return {
            kind: {tuple(row) for row in conn.execute(sa.text(query))} for kind, query in _PUBLIC_SCHEMA_QUERIES.items()
        }


def _schema_drift(repaired: dict[str, set[tuple]], fresh: dict[str, set[tuple]]) -> dict[str, dict[str, list]]:
    return {
        kind: {
            "missing_after_repair": sorted(fresh[kind] - repaired[kind], key=repr),
            "only_after_repair": sorted(repaired[kind] - fresh[kind], key=repr),
        }
        for kind in fresh
        if fresh[kind] != repaired[kind]
    }

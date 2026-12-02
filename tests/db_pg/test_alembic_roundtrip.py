"""Round-trip + drift discipline.

These three tests are the load-bearing safety net of the whole migration
chain. They cost ~zero developer effort to maintain (parametrized) and
fire RED on three common, dangerous mistakes:

  - someone adds an upgrade() body without writing a matching downgrade()
  - someone changes a SQLAlchemy model without committing a migration
  - someone commits a migration without updating the model

Per the parent plan, this is the discipline that retires the
``system.duckdb.pre-migrate`` snapshot dance.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.db_pg.snapshot import _table_snapshot, snapshot_schema


REPO_ROOT = Path(__file__).resolve().parents[2]


def _alembic_config(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _list_revisions():
    """Return all Alembic revisions in chain order (oldest → newest)."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    script = ScriptDirectory.from_config(cfg)
    # walk_revisions emits newest → oldest; reverse for natural order.
    return list(reversed(list(script.walk_revisions())))


def test_full_chain_roundtrip(pg_engine):
    """upgrade head → snapshot → downgrade base → upgrade head → snapshot.

    The two snapshots must be IDENTICAL. If any migration's downgrade()
    leaves residue (e.g. dropped a column but forgot the index), this
    test fires red.
    """
    from alembic import command

    cfg = _alembic_config(str(pg_engine.url))

    command.upgrade(cfg, "heads")
    snap_a = snapshot_schema(pg_engine)

    command.downgrade(cfg, "base")

    # After full downgrade, the only acceptable table is alembic_version
    # (the version tracker itself). Snapshot excludes it.
    inspector = sa.inspect(pg_engine)
    leftover = [
        t for t in inspector.get_table_names(schema="public") if t != "alembic_version" and not t.startswith("pg_")
    ]
    assert leftover == [], f"downgrade base left tables: {leftover}"

    command.upgrade(cfg, "heads")
    snap_b = snapshot_schema(pg_engine)

    assert snap_a == snap_b, (
        "schema after upgrade→downgrade→upgrade differs from clean upgrade; "
        "at least one revision's downgrade is not the true inverse of upgrade"
    )


def _roundtrip_pairs() -> dict[str, str]:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    script = ScriptDirectory.from_config(cfg)

    pairs: dict[str, str] = {}
    for revision_id in [r.revision for r in _list_revisions()]:
        for r in script.walk_revisions():
            if r.down_revision == revision_id:
                pairs[revision_id] = r.revision
                break
    return pairs


def _load_revisions_once(monkeypatch, cfg) -> None:
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(cfg)
    original = ScriptDirectory.from_config
    monkeypatch.setattr(
        ScriptDirectory,
        "from_config",
        classmethod(lambda cls, config: script if config is cfg else original(config)),
    )


@pytest.mark.timeout(600)
def test_pairwise_roundtrip(pg_engine, monkeypatch):
    from alembic import command

    pairs = _roundtrip_pairs()
    assert pairs, "no revision pairs found; the walk would check nothing"
    cfg = _alembic_config(str(pg_engine.url))
    _load_revisions_once(monkeypatch, cfg)

    covered: list[tuple[str, str]] = []
    failures: list[str] = []
    aborted_at: str | None = None

    for revision_id in [r.revision for r in _list_revisions()]:
        try:
            command.upgrade(cfg, revision_id)
        except Exception as exc:
            failures.append(f"{revision_id}: upgrade failed: {exc!r}")
            aborted_at = revision_id
            break

        next_rev = pairs.get(revision_id)
        if next_rev is None:
            continue
        covered.append((revision_id, next_rev))
        pair = f"{next_rev} -> {revision_id}"
        try:
            snap_at_n = snapshot_schema(pg_engine)
            command.upgrade(cfg, next_rev)
            command.downgrade(cfg, revision_id)
            snap_after = snapshot_schema(pg_engine)
        except Exception as exc:
            failures.append(f"downgrade {pair}: raised {exc!r}")
            try:
                command.upgrade(cfg, revision_id)
            except Exception:
                aborted_at = revision_id
                break
            continue
        if snap_at_n != snap_after:
            failures.append(
                f"downgrade {pair} did not restore the schema; diff between "
                f"snapshots indicates a botched downgrade body"
            )

    if aborted_at is not None:
        failures.append(f"walk aborted at {aborted_at}; later pairs were not checked")
    assert not failures, "pairwise round-trip failures:\n" + "\n".join(f"  - {f}" for f in failures)
    assert sorted(covered) == sorted(pairs.items()), (
        "the linear walk did not cover exactly the pairs the pairing rule defines"
    )


def test_bulk_snapshot_equals_per_table_snapshot_at_head(pg_engine):
    from alembic import command

    command.upgrade(_alembic_config(str(pg_engine.url)), "heads")

    inspector = sa.inspect(pg_engine)
    tables = sorted(t for t in inspector.get_table_names(schema="public") if t != "alembic_version")
    assert tables
    reference = {t: _table_snapshot(inspector, t) for t in tables}

    assert snapshot_schema(pg_engine) == reference


def test_upload_description_backfill_is_selective_and_idempotent(pg_engine_at_head):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from alembic.script import ScriptDirectory

    cfg = _alembic_config(str(pg_engine_at_head.url))
    revision = ScriptDirectory.from_config(cfg).get_revision("0699_upload_collection_labels")
    collection_id = "col_1111111111111111"
    orphan_id = "col_2222222222222222"
    archive_id = "col_3333333333333333"
    archive_name = f"Archive in collection {archive_id}"
    legacy = f"Uploaded file sales in collection {collection_id}"
    orphan = f"Uploaded file sales in collection {orphan_id}"
    current = "Uploaded file sales in collection Q4 Sales"
    oldest = f"Uploaded file in collection {collection_id}"
    cases = [
        ("legacy", "collection", collection_id, legacy, current),
        (
            "legacy_renamed",
            "collection",
            collection_id,
            f"Uploaded file Sales-2024 in collection {collection_id}",
            "Uploaded file Sales-2024 in collection Q4 Sales",
        ),
        (
            "legacy_multiword",
            "collection",
            collection_id,
            f"Uploaded file Sales 2024 in collection {collection_id}",
            "Uploaded file Sales 2024 in collection Q4 Sales",
        ),
        (
            "archive_legacy",
            "collection",
            archive_id,
            f"Uploaded file sales in collection {archive_id}",
            f"Uploaded file sales in collection {archive_name}",
        ),
        (
            "archive_current",
            "collection",
            archive_id,
            f"Uploaded file inventory in collection {archive_name}",
            f"Uploaded file inventory in collection {archive_name}",
        ),
        ("oldest", "collection", collection_id, oldest, oldest),
        ("current", "collection", collection_id, current, current),
        ("custom", "collection", collection_id, f"{legacy} (audited)", f"{legacy} (audited)"),
        ("other_source", "manual", collection_id, legacy, legacy),
        ("other_collection", "collection", collection_id, orphan, orphan),
        ("orphan", "collection", orphan_id, orphan, orphan),
    ]
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO file_corpora (id, slug, name, created_by) VALUES (:id, :slug, :name, 'tester')"),
            [
                {"id": collection_id, "slug": "sales", "name": "Q4\t Sales"},
                {"id": archive_id, "slug": "archive", "name": archive_name},
            ],
        )
        conn.execute(
            sa.text(
                "INSERT INTO table_registry (id, name, source_type, bucket, description) "
                "VALUES (:id, :id, :source, :bucket, :description)"
            ),
            [
                {"id": table_id, "source": source, "bucket": bucket, "description": description}
                for table_id, source, bucket, description, _ in cases
            ],
        )
        with Operations.context(MigrationContext.configure(conn)):
            for _ in range(2):
                revision.module.upgrade()
                descriptions = dict(conn.execute(sa.text("SELECT id, description FROM table_registry")).all())
                assert descriptions == {table_id: expected for table_id, _, _, _, expected in cases}


def test_no_model_migration_drift(pg_engine):
    """Run upgrade head, then ask Alembic to autogenerate a diff against
    the live ``Base.metadata``. The diff must be EMPTY.

    Failure modes this catches:
      - model added a column, no migration written → diff has add_column
      - migration changed a type, model didn't update → diff has type change
      - index renamed in only one place → diff has remove+add index

    The test imports ``src.db_pg`` lazily so the suite still runs before
    that module exists (it'll just see an empty metadata and pass
    vacuously; the contract repo tests in later phases will fail loudly
    if the models aren't wired).
    """
    from alembic import command
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    cfg = _alembic_config(str(pg_engine.url))
    command.upgrade(cfg, "heads")

    try:
        from src.db_pg import Base, compare_column_type, include_schema_object
    except ImportError:
        pytest.skip("src.db_pg not present yet; drift test waits for Phase D")
        return

    with pg_engine.connect() as conn:
        mc = MigrationContext.configure(
            conn,
            opts={
                "compare_type": compare_column_type,
                "compare_server_default": True,
                "include_schemas": False,
                "include_object": include_schema_object,
            },
        )
        diff = compare_metadata(mc, Base.metadata)

    # Filter out alembic's own version tracking table — it's never in
    # Base.metadata and would always show as "extra".
    diff_real = [d for d in diff if not _is_alembic_table_diff(d)]
    assert diff_real == [], (
        "model vs migration drift detected:\n"
        + "\n".join(f"  - {d}" for d in diff_real)
        + "\nFix: either run `alembic revision --autogenerate -m '...'` or "
        "update src/db_pg.py to match the migration."
    )


def _is_alembic_table_diff(diff_entry) -> bool:
    """alembic_version is metadata-internal; ignore it in drift comparisons."""
    if isinstance(diff_entry, tuple) and len(diff_entry) >= 2:
        op = diff_entry[0]
        if op in {"remove_table", "add_table"}:
            tbl = diff_entry[1]
            name = getattr(tbl, "name", None) or (tbl if isinstance(tbl, str) else "")
            return name == "alembic_version"
    return False


_SECTION_TABLE_FOLLOW_UPS = ("0634_artifact_section_templates.py", "0637_search_section_origin.py")


def _migration_module(filename: str, name: str):
    import importlib.util

    path = REPO_ROOT / "migrations" / "versions" / filename
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _section_migration():
    return _migration_module("0481_artifact_search_sections.py", "_section_migration_0470")


def _rebuild_section_table(engine, module) -> None:
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    follow_ups = [
        _migration_module(name, f"_section_follow_up_{n}") for n, name in enumerate(_SECTION_TABLE_FOLLOW_UPS)
    ]
    with engine.begin() as conn:
        conn.execute(sa.text("DROP TABLE artifact_search_sections"))
        with Operations.context(MigrationContext.configure(conn)):
            module.upgrade()
            for follow_up in follow_ups:
                follow_up.upgrade()


def _embedding_type(engine) -> str | None:
    from src.repositories.artifact_search_sections_pg import _EMBEDDING_TYPE

    with engine.connect() as conn:
        return conn.execute(sa.text(_EMBEDDING_TYPE)).scalar()


def _skip_without_pgvector(engine) -> None:
    with engine.connect() as conn:
        available = conn.execute(sa.text("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'")).first()
    if available is None:
        pytest.skip("pgvector is not installed on the test Postgres server, so the vector branch cannot run")


def test_section_embedding_without_pgvector_is_real_array_and_converts_once_it_arrives(pg_engine_at_head, monkeypatch):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from src.db_pg import Base, compare_column_type
    from src.repositories.artifact_search_sections_pg import ArtifactSearchSectionsPgRepository

    module = _section_migration()
    monkeypatch.setattr(module, "_vector_available", lambda bind: False)
    _rebuild_section_table(pg_engine_at_head, module)

    assert _embedding_type(pg_engine_at_head) == "real[]"
    with pg_engine_at_head.connect() as conn:
        context = MigrationContext.configure(conn, opts={"compare_type": compare_column_type})
        diff = compare_metadata(context, Base.metadata)
    assert [d for d in diff if "artifact_search_sections" in str(d)] == []
    repo = ArtifactSearchSectionsPgRepository(pg_engine_at_head)
    assert repo.vector_enabled() is False

    _skip_without_pgvector(pg_engine_at_head)
    assert repo.ensure_inline_vectors() is True
    assert repo.enable_vector() is True
    assert str(_embedding_type(pg_engine_at_head)).startswith("vector")
    assert repo.vector_enabled() is True
    with pg_engine_at_head.connect() as conn:
        assert conn.execute(sa.text("SELECT CAST('[1,2,3]' AS vector)::text")).scalar() == "[1,2,3]"
        stored = "SELECT attstorage FROM pg_attribute WHERE attrelid = 'artifact_search_sections'::regclass AND attname = 'embedding'"
        assert conn.execute(sa.text(stored)).scalar() == "m"


@pytest.mark.parametrize(
    ("filename", "table", "columns"),
    [
        ("0634_artifact_section_templates.py", "artifact_search_sections", ("template",)),
        ("0636_outline_source_kind.py", "artifact_revision_outlines", ("source_kind", "parser_settings")),
        (
            "0637_search_section_origin.py",
            "artifact_search_sections",
            ("origin", "section_id", "section_sha256", "parser_version"),
        ),
    ],
)
def test_a_column_migration_ported_from_rnd_can_run_again_and_back_twice(pg_engine_at_head, filename, table, columns):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    module = _migration_module(filename, f"_ported_{filename[:4]}")

    def present() -> set[str]:
        with pg_engine_at_head.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT column_name FROM information_schema.columns WHERE table_name = :t"), {"t": table}
            )
            return {row[0] for row in rows} & set(columns)

    def run(step) -> None:
        with pg_engine_at_head.begin() as conn:
            with Operations.context(MigrationContext.configure(conn)):
                step()

    assert present() == set(columns)
    run(module.upgrade)
    assert present() == set(columns)
    run(module.downgrade)
    run(module.downgrade)
    assert present() == set()
    run(module.upgrade)
    assert present() == set(columns)


def test_section_embedding_is_vector_when_pgvector_is_installable(pg_engine_at_head):
    _skip_without_pgvector(pg_engine_at_head)
    _rebuild_section_table(pg_engine_at_head, _section_migration())
    assert str(_embedding_type(pg_engine_at_head)).startswith("vector")

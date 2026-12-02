"""``tests/db_pg/_schema_replay.py::migrate_to_head``: a replayed schema is the migrated schema."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from tests.db_pg import _schema_replay

REPO_ROOT = Path(__file__).resolve().parents[2]


def _config(engine) -> Config:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(engine.url)
    return cfg


def _schema_only(engine) -> str:
    out = _schema_replay.run_pg_dump(str(engine.url), "--no-owner", "--no-privileges", "-s", "-n", "public")
    return "\n".join(line for line in out.splitlines() if not line.startswith("\\"))


def _normalized(schema: str) -> str:
    """The dump with CHECK and ``= ANY (…)`` predicates reduced to their tokens.

    - Postgres deparses a CHECK or partial-index predicate it re-parses from a dump with other
      casts and parentheses (``ANY ((ARRAY['a'::varchar])::text[])`` vs
      ``ANY (ARRAY[('a'::varchar)::text])``).
    - Every other line is compared verbatim.
    """
    return "\n".join(
        re.sub(r"::[a-z ]+(\[\])?|[()\s]", "", line) if "CHECK" in line or "= ANY (" in line else line
        for line in schema.splitlines()
    )


def _reset_public(engine) -> None:
    with engine.begin() as conn:
        conn.execute(sa.text("DROP SCHEMA IF EXISTS public CASCADE"))
        conn.execute(sa.text("CREATE SCHEMA public"))


def _head_count() -> int:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    return len(ScriptDirectory.from_config(cfg).get_heads())


def test_a_replayed_schema_matches_a_migrated_one(pg_engine, monkeypatch):
    monkeypatch.setattr(_schema_replay, "_state", {"dump": None, "disabled": False})

    _schema_replay.migrate_to_head(_config(pg_engine))  # real migrations + dump
    migrated = _schema_only(pg_engine)
    assert _schema_replay._state["dump"], "the first harness upgrade must leave a dump to replay"

    _reset_public(pg_engine)
    _schema_replay.migrate_to_head(_config(pg_engine))  # replay
    assert _normalized(_schema_only(pg_engine)) == _normalized(migrated)
    with pg_engine.connect() as conn:
        replayed_head = set(conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalars())
    _reset_public(pg_engine)
    command.upgrade(_config(pg_engine), "heads")
    with pg_engine.connect() as conn:
        assert set(conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalars()) == replayed_head


def test_a_non_empty_schema_runs_alembic(pg_engine, monkeypatch):
    calls = []
    monkeypatch.setattr(_schema_replay, "_state", {"dump": "SELECT 1", "disabled": False})
    monkeypatch.setattr(_schema_replay.command, "upgrade", lambda cfg, rev: calls.append(rev))
    with pg_engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE public.already_here (x int)"))

    _schema_replay.migrate_to_head(_config(pg_engine))

    assert calls == ["heads"]


#: Files that test the migration/revision machinery itself; every upgrade in them runs alembic.
_REAL_ALEMBIC_FILES = {"test_startup_revision_check.py"}


def test_setup_migrates_through_migrate_to_head():
    """A db_pg function that only needs a schema at head uses ``migrate_to_head``, not alembic.

    - Per function: one that also upgrades to a named revision or downgrades is a migration
      test and keeps alembic.
    - ``test_alembic_*.py`` and ``_REAL_ALEMBIC_FILES`` are migration tests throughout.
    """
    tests_dirs = [Path(__file__).parent, Path(__file__).parents[1] / "artifacts"]
    offenders = []
    for path in sorted(p for d in tests_dirs for p in d.glob("test_*.py")):
        if (
            path.name == Path(__file__).name
            or path.name.startswith("test_alembic_")
            or path.name in _REAL_ALEMBIC_FILES
        ):
            continue
        text = path.read_text(encoding="utf-8")
        if 'command.upgrade(cfg, "heads")' not in text:
            continue
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                body = ast.get_source_segment(text, node) or ""
                migrates = re.search(r"command\.downgrade\(|command\.upgrade\(cfg, (?!\"heads\")", body)
                if 'command.upgrade(cfg, "heads")' in body and not migrates:
                    offenders.append(f"{path.name}::{node.name}")
    assert not offenders, f"use migrate_to_head(cfg) for schema setup in: {offenders}"


@pytest.fixture
def at_head(pg_engine, monkeypatch):
    monkeypatch.setattr(_schema_replay, "_baseline", None)
    monkeypatch.setattr(_schema_replay, "_state", {"dump": None, "disabled": False})
    assert _schema_replay.reset_to_head(pg_engine) is False
    statements: list[str] = []

    def spy(conn, cursor, statement, *args):
        statements.append(statement)

    sa.event.listen(pg_engine, "before_cursor_execute", spy)
    yield pg_engine, statements
    sa.event.remove(pg_engine, "before_cursor_execute", spy)


def _count(engine, table: str) -> int:
    with engine.connect() as conn:
        return conn.execute(sa.text(f'SELECT count(*) FROM "{table}"')).scalar()


def test_a_reset_reuses_the_schema_and_puts_the_data_back(at_head):
    engine, statements = at_head
    baseline = _schema_replay._baseline
    seeded = {name: _count(engine, name) for name, _, _ in baseline["seeds"]}
    sequence = next(iter(baseline["sequences"]))
    assert baseline["fingerprint"] and seeded and all(seeded.values())
    assert "alembic_version" not in baseline["tables"]
    with engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email, name) VALUES ('u-reset', 'reset@example.com', 'Reset')"))
        conn.execute(sa.text(f'DELETE FROM "{next(iter(seeded))}"'))
        conn.execute(sa.text("SELECT nextval(CAST(:s AS regclass))"), {"s": sequence})
    statements.clear()

    assert _schema_replay.reset_to_head(engine) is True

    assert not [s for s in statements if s.lstrip().upper().startswith(("DROP", "CREATE"))]
    truncates = [s for s in statements if s.lstrip().upper().startswith("TRUNCATE")]
    assert len(truncates) == 1 and '"users"' in truncates[0]
    clean = [t for t in baseline["tables"] if t not in seeded and t != "users"]
    assert not any(f'"{t}"' in truncates[0] for t in clean)
    assert _count(engine, "users") == 0
    assert {name: _count(engine, name) for name in seeded} == seeded
    with engine.connect() as conn:
        assert _schema_replay._sequences(conn) == baseline["sequences"]
    for _ in range(2):
        assert _schema_replay.reset_to_head(engine) is True
    assert {name: _count(engine, name) for name in seeded} == seeded


@pytest.mark.parametrize(
    "held",
    [
        pytest.param("UPDATE users SET name = 'Held' WHERE id = 'u-leak'", id="row-lock"),
        pytest.param("TRUNCATE alembic_version", id="alembic-version-truncated"),
    ],
)
def test_a_transaction_left_open_fails_the_next_reset_instead_of_hanging_it(at_head, monkeypatch, held):
    engine, _ = at_head
    monkeypatch.setattr(_schema_replay, "RESET_LOCK_TIMEOUT", "200ms")
    with engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email, name) VALUES ('u-leak', 'leak@example.com', 'Leak')"))
    leaked = engine.connect()
    try:
        leaked.execute(sa.text(held))
        pid = leaked.execute(sa.text("SELECT pg_backend_pid()")).scalar()

        with pytest.raises(_schema_replay.LeakedTransactionError, match=rf"terminated 1: pid {pid},"):
            _schema_replay.reset_to_head(engine)

        assert _schema_replay.reset_to_head(engine) is True
        assert _count(engine, "users") == 0
        assert _count(engine, "alembic_version") == _head_count()
    finally:
        leaked.invalidate()


def test_a_reset_clears_a_table_whose_name_holds_a_double_quote(pg_engine):
    name = 'report"archive'
    with pg_engine.begin() as conn:
        conn.execute(sa.text('CREATE TABLE public."report""archive" (x int)'))
        conn.execute(sa.text('INSERT INTO public."report""archive" VALUES (1)'))

    with pg_engine.begin() as conn:
        assert _schema_replay.truncate_dirty(conn, [name]) == [name]

    with pg_engine.connect() as conn:
        assert conn.execute(sa.text('SELECT count(*) FROM public."report""archive"')).scalar() == 0


@pytest.mark.parametrize(
    "ddl",
    [
        pytest.param("CREATE TABLE public.left_behind (x int)", id="table"),
        pytest.param("ALTER TABLE public.users ADD COLUMN left_behind int", id="column"),
        pytest.param("ALTER TABLE public.org_sources ALTER COLUMN generated_at TYPE timestamp", id="column-type"),
        pytest.param("CREATE INDEX left_behind_idx ON public.users (email)", id="index"),
        pytest.param("CREATE FUNCTION public.left_behind() RETURNS int LANGUAGE sql AS 'SELECT 1'", id="function"),
        pytest.param("CREATE TYPE public.left_behind AS ENUM ('a')", id="enum"),
        pytest.param("DROP TABLE public.users CASCADE", id="dropped-table"),
        pytest.param(
            "CREATE OR REPLACE VIEW public.facts AS SELECT id, type, created_at FROM nodes WHERE false",
            id="replaced-view",
        ),
        pytest.param(
            "UPDATE alembic_version SET version_num = '0001_not_head' "
            "WHERE version_num = (SELECT max(version_num) FROM alembic_version)",
            id="moved-alembic-version",
        ),
        pytest.param("DROP SCHEMA public CASCADE; CREATE SCHEMA public", id="dropped-public"),
    ],
)
def test_leftover_ddl_is_detected_and_the_schema_rebuilt(at_head, ddl):
    engine, _ = at_head
    with engine.begin() as conn:
        for statement in ddl.split("; "):
            conn.execute(sa.text(statement))

    assert _schema_replay.reset_to_head(engine) is False

    with engine.connect() as conn:
        assert _schema_replay._fingerprint(conn) == _schema_replay._baseline["fingerprint"]
        assert conn.execute(sa.text("SELECT to_regclass('public.left_behind')")).scalar() is None
        assert conn.execute(sa.text("SELECT count(*) FROM facts WHERE false")).scalar() == 0
        assert "WHERE false" not in conn.execute(sa.text("SELECT pg_get_viewdef('public.facts'::regclass)")).scalar()
    assert _schema_replay.reset_to_head(engine) is True


def test_a_reset_does_not_serve_the_enforcement_snapshot_of_an_earlier_test(at_head, monkeypatch, request):
    from src import db_pg
    from src.repositories import table_registry_repo
    from src.source_access import modes

    engine, _ = at_head
    monkeypatch.setenv("AGNES_DB_URL", str(engine.url))
    db_pg.dispose()
    request.addfinalizer(db_pg.dispose)
    request.addfinalizer(modes.reset_enforcement_cache)
    modes.reset_enforcement_cache()

    def register(table_id):
        table_registry_repo().register(
            id=table_id, name=table_id, source_type="bigquery", bucket="b", source_table=table_id, query_mode="remote"
        )

    def snapshot_ids():
        return {str(row["id"]) for row in modes.current_snapshot().rows}

    register("first")
    assert snapshot_ids() == {"first"}

    assert _schema_replay.reset_to_head(engine) is True
    register("second")

    assert snapshot_ids() == {"second"}


def test_a_reset_schema_is_the_migrated_one(at_head):
    engine, _ = at_head
    migrated = _normalized(_schema_only(engine))
    with engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email, name) VALUES ('u-x', 'x@example.com', 'X')"))
    _schema_replay.reset_to_head(engine)
    assert _normalized(_schema_only(engine)) == migrated


@pytest.mark.parametrize("order", ["head-first", "empty-first"])
def test_a_test_naming_both_engines_keeps_the_schema_at_head(order, request):
    if order == "head-first":
        request.getfixturevalue("pg_engine_at_head")
        engine = request.getfixturevalue("pg_engine")
    else:
        request.getfixturevalue("pg_engine")
        engine = request.getfixturevalue("pg_engine_at_head")
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM alembic_version")).scalar() == _head_count()


_HEAD_STARTERS = {"pg_engine_at_head", "state_backend"}
_MOVES_OFF_HEAD = re.compile(r"command\.downgrade\(|command\.upgrade\(\s*\w+\s*,(?!\s*\"heads\")")


def _params(node) -> set[str]:
    args = node.args
    return {a.arg for a in [*args.posonlyargs, *args.args, *args.kwonlyargs]}


def head_starting_offenders(source: str) -> list[str]:
    tree = ast.parse(source)
    defs = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    starting = set(_HEAD_STARTERS)
    changed = True
    while changed:
        changed = False
        for node in defs:
            if node.name not in starting and _params(node) & starting:
                starting.add(node.name)
                changed = True
    return [
        node.name
        for node in defs
        if _params(node) & starting and _MOVES_OFF_HEAD.search(ast.get_source_segment(source, node) or "")
    ]


@pytest.mark.parametrize(
    ("source", "offenders"),
    [
        pytest.param(
            'def test_s9(pg_engine_at_head):\n    command.upgrade(cfg, "0083_x")\n', ["test_s9"], id="intermediate"
        ),
        pytest.param(
            '@pytest.fixture\ndef env(pg_engine_at_head):\n    return pg_engine_at_head\n\ndef test_s9(env):\n    command.upgrade(cfg, "0083_x")\n',
            ["test_s9"],
            id="through-a-fixture",
        ),
        pytest.param("def test_d(state_backend):\n    command.downgrade(cfg, '-1')\n", ["test_d"], id="downgrade"),
        pytest.param(
            'def test_s9(pg_engine):\n    command.upgrade(cfg, "0083_x")\n\ndef test_ok(pg_engine_at_head):\n    command.upgrade(cfg, "heads")\n',
            [],
            id="empty-schema-and-head",
        ),
    ],
)
def test_the_guard_flags_a_head_test_that_moves_off_head(source, offenders):
    assert head_starting_offenders(source) == offenders


def test_no_db_pg_test_starts_from_head_and_then_moves_off_it():
    offenders = []
    for path in sorted(Path(__file__).parent.glob("*.py")):
        if path.name in {Path(__file__).name, "conftest.py"}:
            continue
        offenders += [f"{path.name}::{name}" for name in head_starting_offenders(path.read_text(encoding="utf-8"))]
    assert not offenders, (
        f"these start from pg_engine_at_head/state_backend (schema already at head) and then upgrade to another "
        f"revision or downgrade; take pg_engine and migrate yourself: {offenders}"
    )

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


def test_a_replayed_schema_matches_a_migrated_one(pg_engine, monkeypatch):
    monkeypatch.setattr(_schema_replay, "_state", {"dump": None, "disabled": False})

    _schema_replay.migrate_to_head(_config(pg_engine))  # real migrations + dump
    migrated = _schema_only(pg_engine)
    assert _schema_replay._state["dump"], "the first harness upgrade must leave a dump to replay"

    _reset_public(pg_engine)
    _schema_replay.migrate_to_head(_config(pg_engine))  # replay
    assert _normalized(_schema_only(pg_engine)) == _normalized(migrated)
    with pg_engine.connect() as conn:
        replayed_head = conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar()
    _reset_public(pg_engine)
    command.upgrade(_config(pg_engine), "head")
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar() == replayed_head


def test_a_non_empty_schema_runs_alembic(pg_engine, monkeypatch):
    calls = []
    monkeypatch.setattr(_schema_replay, "_state", {"dump": "SELECT 1", "disabled": False})
    monkeypatch.setattr(_schema_replay.command, "upgrade", lambda cfg, rev: calls.append(rev))
    with pg_engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE public.already_here (x int)"))

    _schema_replay.migrate_to_head(_config(pg_engine))

    assert calls == ["head"]


#: Files that test the migration/revision machinery itself; every upgrade in them runs alembic.
_REAL_ALEMBIC_FILES = {"test_startup_revision_check.py"}


def test_setup_migrates_through_migrate_to_head():
    """A db_pg function that only needs a schema at head uses ``migrate_to_head``, not alembic.

    - Per function: one that also upgrades to a named revision or downgrades is a migration
      test and keeps alembic.
    - ``test_alembic_*.py`` and ``_REAL_ALEMBIC_FILES`` are migration tests throughout.
    """
    tests_dir = Path(__file__).parent
    offenders = []
    for path in sorted(tests_dir.glob("test_*.py")):
        if (
            path.name == Path(__file__).name
            or path.name.startswith("test_alembic_")
            or path.name in _REAL_ALEMBIC_FILES
        ):
            continue
        text = path.read_text(encoding="utf-8")
        if 'command.upgrade(cfg, "head")' not in text:
            continue
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                body = ast.get_source_segment(text, node) or ""
                migrates = re.search(r"command\.downgrade\(|command\.upgrade\(cfg, (?!\"head\")", body)
                if 'command.upgrade(cfg, "head")' in body and not migrates:
                    offenders.append(f"{path.name}::{node.name}")
    assert not offenders, f"use migrate_to_head(cfg) for schema setup in: {offenders}"


# ---------------------------------------------------------------------------
# reset_to_head: the next test starts from the schema the last one left, data put back
# ---------------------------------------------------------------------------


@pytest.fixture
def at_head(pg_engine, monkeypatch):
    """A process with no recorded baseline, ``public`` at head, and a spy on the statements issued."""
    monkeypatch.setattr(_schema_replay, "_baseline", None)
    monkeypatch.setattr(_schema_replay, "_state", {"dump": None, "disabled": False})
    assert _schema_replay.reset_to_head(pg_engine) is False  # no baseline: drop + migrate, then record
    statements: list[str] = []

    def spy(conn, cursor, statement, *args):
        statements.append(statement)

    sa.event.listen(pg_engine, "before_cursor_execute", spy)
    yield pg_engine, statements
    sa.event.remove(pg_engine, "before_cursor_execute", spy)


def _count(engine, table: str) -> int:
    with engine.connect() as conn:
        return conn.execute(sa.text(f'SELECT count(*) FROM "{table}"')).scalar()


def _seeded_table(engine) -> tuple[str, int]:
    baseline = _schema_replay._baseline
    name = baseline["seeds"][0][0]
    return name, _count(engine, name)


def test_the_first_reset_records_the_schema_it_just_built(at_head):
    engine, _ = at_head
    baseline = _schema_replay._baseline

    assert baseline["fingerprint"] and baseline["tables"]
    assert baseline["seeds"], "the migrations seed rows (user_groups at least); the baseline must hold them"
    assert "alembic_version" not in baseline["tables"]
    assert all(name != "alembic_version" for name, _, _ in baseline["seeds"])


def test_a_reset_reuses_the_schema_and_empties_the_tests_rows(at_head):
    engine, statements = at_head
    with engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email, name) VALUES ('u-reset', 'reset@example.com', 'Reset')"))
    statements.clear()

    assert _schema_replay.reset_to_head(engine) is True

    assert _count(engine, "users") == 0
    assert not [s for s in statements if s.lstrip().upper().startswith(("DROP", "CREATE"))]


def test_a_reset_truncates_only_the_tables_that_hold_rows_and_in_one_statement(at_head):
    engine, statements = at_head
    with engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email, name) VALUES ('u-one', 'one@example.com', 'One')"))
    statements.clear()

    _schema_replay.reset_to_head(engine)

    truncates = [s for s in statements if s.lstrip().upper().startswith("TRUNCATE")]
    assert len(truncates) == 1
    assert '"users"' in truncates[0]
    clean = [
        t for t in _schema_replay._baseline["tables"] if t not in {n for n, _, _ in _schema_replay._baseline["seeds"]}
    ]
    assert not any(f'"{t}"' in truncates[0] for t in clean if t != "users")


def test_a_reset_with_nothing_dirty_but_the_seeds_is_idempotent(at_head):
    engine, _ = at_head
    table, before = _seeded_table(engine)

    for _ in range(3):
        assert _schema_replay.reset_to_head(engine) is True

    assert _count(engine, table) == before


def test_a_reset_restores_a_seed_row_a_test_deleted_or_changed(at_head):
    engine, _ = at_head
    table, before = _seeded_table(engine)
    assert before > 0
    with engine.begin() as conn:
        conn.execute(sa.text(f'DELETE FROM "{table}"'))

    assert _schema_replay.reset_to_head(engine) is True

    assert _count(engine, table) == before


def test_a_reset_puts_every_sequence_back_where_the_migrations_left_it(at_head):
    engine, _ = at_head
    sequences = _schema_replay._baseline["sequences"]
    assert sequences, "the schema has sequences; this test needs one to advance"
    name = next(iter(sequences))
    with engine.begin() as conn:
        conn.execute(sa.text("SELECT nextval(CAST(:s AS regclass))"), {"s": name})
        conn.execute(sa.text("SELECT nextval(CAST(:s AS regclass))"), {"s": name})

    assert _schema_replay.reset_to_head(engine) is True

    with engine.connect() as conn:
        assert _schema_replay._sequences(conn) == sequences


@pytest.mark.parametrize(
    "ddl",
    [
        "CREATE TABLE public.left_behind (x int)",
        "ALTER TABLE public.users ADD COLUMN left_behind int",
        "ALTER TABLE public.users ALTER COLUMN name TYPE text",
        "CREATE INDEX left_behind_idx ON public.users (email)",
        "CREATE FUNCTION public.left_behind() RETURNS int LANGUAGE sql AS 'SELECT 1'",
        "CREATE TYPE public.left_behind AS ENUM ('a')",
        "DROP TABLE public.users CASCADE",
    ],
)
def test_leftover_ddl_is_detected_and_the_schema_rebuilt(at_head, ddl):
    engine, _ = at_head
    with engine.begin() as conn:
        conn.execute(sa.text(ddl))

    assert _schema_replay.reset_to_head(engine) is False

    with engine.connect() as conn:
        assert _schema_replay._fingerprint(conn) == _schema_replay._baseline["fingerprint"]
    # the rebuilt schema is again the one a reset can reuse
    assert _schema_replay.reset_to_head(engine) is True
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT to_regclass('public.left_behind')")).scalar() is None


def test_a_moved_alembic_version_is_detected(at_head):
    engine, _ = at_head
    with engine.begin() as conn:
        conn.execute(sa.text("UPDATE alembic_version SET version_num = '0001_not_head'"))

    assert _schema_replay.reset_to_head(engine) is False

    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar() != "0001_not_head"


def test_a_dropped_public_is_rebuilt(at_head):
    engine, _ = at_head
    _schema_replay.drop_public(engine)

    assert _schema_replay.reset_to_head(engine) is False
    assert _count(engine, "user_groups") > 0


def test_a_reset_schema_is_the_migrated_one(at_head):
    engine, _ = at_head
    migrated = _normalized(_schema_only(engine))
    with engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email, name) VALUES ('u-x', 'x@example.com', 'X')"))
    _schema_replay.reset_to_head(engine)
    assert _normalized(_schema_only(engine)) == migrated


def test_pg_engine_stays_empty(pg_engine):
    with pg_engine.connect() as conn:
        assert (
            conn.execute(
                sa.text("SELECT count(*) FROM pg_class c WHERE c.relnamespace = 'public'::regnamespace")
            ).scalar()
            == 0
        )


def test_pg_engine_at_head_is_at_head_with_the_seeds(pg_engine_at_head):
    with pg_engine_at_head.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM alembic_version")).scalar() == 1
        assert conn.execute(sa.text("SELECT count(*) FROM users")).scalar() == 0
        assert conn.execute(sa.text("SELECT count(*) FROM user_groups")).scalar() > 0


def test_a_test_naming_both_engines_keeps_the_schema_at_head(pg_engine, pg_engine_at_head):
    """Whichever pytest builds first, the test that asked for the head schema gets it."""
    with pg_engine_at_head.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM alembic_version")).scalar() == 1


def test_a_test_naming_both_engines_the_other_way_round(pg_engine_at_head, pg_engine):
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM alembic_version")).scalar() == 1


# ---------------------------------------------------------------------------
# guard: a test that moves through intermediate revisions must not start from head
# ---------------------------------------------------------------------------

_HEAD_STARTERS = {"pg_engine_at_head", "state_backend"}
_MOVES_OFF_HEAD = re.compile(r"command\.downgrade\(|command\.upgrade\(\s*\w+\s*,(?!\s*\"head\")")


def _params(node) -> set[str]:
    args = node.args
    return {a.arg for a in [*args.posonlyargs, *args.args, *args.kwonlyargs]}


def head_starting_offenders(source: str) -> list[str]:
    """Functions of ``source`` that start from head (directly or via a fixture of the file) and move off it."""
    tree = ast.parse(source)
    defs = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    starting = set(_HEAD_STARTERS)
    changed = True
    while changed:  # a fixture defined in the file that requests a starter is a starter itself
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


def test_the_guard_flags_a_head_test_that_upgrades_to_an_intermediate_revision():
    bad = """
def test_s9(pg_engine_at_head):
    command.upgrade(cfg, "0083_ingest_runs_source_urls")
    command.upgrade(cfg, "head")
"""
    transitive = """
@pytest.fixture
def env(pg_engine_at_head):
    return pg_engine_at_head

def test_s9(env):
    command.upgrade(cfg, "0083_x")
"""
    downgrade = "def test_d(state_backend):\n    command.downgrade(cfg, '-1')\n"
    fine = """
def test_s9(pg_engine):
    command.upgrade(cfg, "0083_x")

def test_ok(pg_engine_at_head):
    command.upgrade(cfg, "head")
"""
    assert head_starting_offenders(bad) == ["test_s9"]
    assert head_starting_offenders(transitive) == ["test_s9"]
    assert head_starting_offenders(downgrade) == ["test_d"]
    assert head_starting_offenders(fine) == []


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


def test_is_at_head_follows_the_structure(at_head):
    engine, _ = at_head
    assert _schema_replay.is_at_head(engine)

    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE public.left_behind (x int)"))
    assert not _schema_replay.is_at_head(engine)


def test_is_at_head_is_false_before_any_migration(pg_engine, monkeypatch):
    monkeypatch.setattr(_schema_replay, "_baseline", None)
    assert not _schema_replay.is_at_head(pg_engine)


def test_the_parity_sweep_upgrade_is_a_no_op_at_head_and_migrates_an_empty_schema(at_head, monkeypatch):
    from tests.db_pg import _parity_sweep_util

    engine, _ = at_head
    calls = []
    monkeypatch.setattr(_parity_sweep_util, "migrate_to_head", lambda cfg: calls.append(cfg))

    _parity_sweep_util._alembic_upgrade(engine)
    assert calls == []

    _schema_replay.drop_public(engine)
    _parity_sweep_util._alembic_upgrade(engine)
    assert len(calls) == 1

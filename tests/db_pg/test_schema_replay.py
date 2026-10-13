"""``tests/db_pg/_schema_replay.py::migrate_to_head``: a replayed schema is the migrated schema."""

from __future__ import annotations

import ast
import re
from pathlib import Path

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
    - Scans ``tests/db_pg`` and ``tests/artifacts``.
    - ``test_alembic_*.py`` and ``_REAL_ALEMBIC_FILES`` are migration tests throughout.
    """
    # tests/artifacts builds the same per-test schema through ``pg_engine``; its setup helpers
    # must go through ``migrate_to_head`` too (a real upgrade per test cost ~0.7 s each).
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
        if 'command.upgrade(cfg, "head")' not in text:
            continue
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                body = ast.get_source_segment(text, node) or ""
                migrates = re.search(r"command\.downgrade\(|command\.upgrade\(cfg, (?!\"head\")", body)
                if 'command.upgrade(cfg, "head")' in body and not migrates:
                    offenders.append(f"{path.name}::{node.name}")
    assert not offenders, f"use migrate_to_head(cfg) for schema setup in: {offenders}"

"""``tests/db_pg/_schema_replay.py``: harness upgrades replay a dump; everything else runs alembic."""

from __future__ import annotations

import builtins
import re
import types
from pathlib import Path

import pytest
import sqlalchemy as sa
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


def _upgrade(cfg, revision):
    import alembic.command

    alembic.command.upgrade(cfg, revision)


def _call_upgrade_from(module_name: str):
    """``_upgrade`` as if defined in ``module_name`` (the caller check reads the frame's ``__name__``)."""
    return types.FunctionType(_upgrade.__code__, {"__name__": module_name, "__builtins__": builtins})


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
    _schema_replay._real_upgrade(_config(pg_engine), "head")
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar() == replayed_head


@pytest.mark.real_alembic
def test_a_real_alembic_test_is_never_replayed():
    assert _schema_replay._state["disabled"] is True


def test_migration_test_files_are_never_replayed():
    unmarked = types.SimpleNamespace(get_closest_marker=lambda name: None)
    assert _schema_replay.runs_real_alembic(
        types.SimpleNamespace(path=Path("test_alembic_0062_x.py"), **vars(unmarked))
    )
    assert not _schema_replay.runs_real_alembic(
        types.SimpleNamespace(path=Path("test_jobs_contract.py"), **vars(unmarked))
    )


def test_only_test_code_is_replayed(pg_engine, monkeypatch):
    calls = []
    monkeypatch.setattr(_schema_replay, "_real_upgrade", lambda cfg, rev, *a, **k: calls.append(("real", rev)))
    monkeypatch.setattr(_schema_replay, "migrate_to_head", lambda cfg: calls.append(("replay", "head")))
    cfg = _config(pg_engine)

    _call_upgrade_from("src.db_pg")(cfg, "head")
    _call_upgrade_from("tests.db_pg.x")(cfg, "head")
    _call_upgrade_from("tests.db_pg.x")(cfg, "0001")

    assert calls == [("real", "head"), ("replay", "head"), ("real", "0001")]

"""Several heads must reach the same schema in any order.

Two branches that each add a revision on the head they saw leave two heads.
A database upgrades them in whatever order it meets them, so the order must
not matter. A revision that changes an object another head creates or alters
must say so with ``depends_on``.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from tests.db_pg.snapshot import snapshot_schema

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMAS = ("public", "agnes_debug")
DEFINITIONS = (
    "SELECT schemaname, viewname, definition FROM pg_views WHERE schemaname = ANY(:schemas)",
    "SELECT schemaname, matviewname, definition FROM pg_matviews WHERE schemaname = ANY(:schemas)",
    "SELECT n.nspname, p.proname, pg_get_functiondef(p.oid) FROM pg_proc p "
    "JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = ANY(:schemas) AND p.prokind IN ('f', 'p')",
    "SELECT n.nspname, c.relname, pg_get_triggerdef(t.oid) FROM pg_trigger t "
    "JOIN pg_class c ON c.oid = t.tgrelid JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE n.nspname = ANY(:schemas) AND NOT t.tgisinternal",
)


def _config(url: str, versions: Path | None = None) -> Config:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    if versions is not None:
        cfg.set_main_option("version_locations", str(versions))
    cfg.attributes["sqlalchemy.url"] = url
    return cfg


def _reset(engine) -> None:
    with engine.begin() as conn:
        for schema in SCHEMAS:
            conn.execute(sa.text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        conn.execute(sa.text("CREATE SCHEMA public"))


def _full_snapshot(engine) -> tuple:
    with engine.connect() as conn:
        definitions = [
            sorted(tuple(row) for row in conn.execute(sa.text(query), {"schemas": list(SCHEMAS)}))
            for query in DEFINITIONS
        ]
    return snapshot_schema(engine), definitions


def _orders_that_differ(engine, cfg: Config) -> list[str]:
    heads = sorted(ScriptDirectory.from_config(cfg).get_heads())
    snapshots = {}
    for first in heads:
        _reset(engine)
        command.upgrade(cfg, first)
        command.upgrade(cfg, "heads")
        snapshots[first] = _full_snapshot(engine)
    return [first for first, snapshot in snapshots.items() if snapshot != snapshots[heads[0]]]


@pytest.mark.timeout(1800)
def test_every_order_of_the_heads_reaches_the_same_schema(pg_engine):
    cfg = _config(str(pg_engine.url))
    if len(ScriptDirectory.from_config(cfg).get_heads()) < 2:
        pytest.skip("one head: nothing to reorder")

    different = _orders_that_differ(pg_engine, cfg)

    assert not different, (
        f"upgrading {different} first gives a different schema than the first head in name order. "
        "Add depends_on to the revision that changes what the other head creates or alters."
    )


@pytest.mark.parametrize(
    "left, right, differs",
    [
        ("CREATE TABLE left_t (id int)", "CREATE TABLE right_t (id int)", False),
        ("CREATE OR REPLACE VIEW v AS SELECT 1 AS x", "CREATE OR REPLACE VIEW v AS SELECT 2 AS x", True),
    ],
    ids=["commuting", "last-writer-wins"],
)
def test_the_order_check_sees_two_heads(pg_engine, tmp_path, left, right, differs):
    for revision, down, statement in (
        ("t_root", None, "SELECT 1"),
        ("t_left", "t_root", left),
        ("t_right", "t_root", right),
    ):
        (tmp_path / f"{revision}.py").write_text(
            f'from alembic import op\n\nrevision = "{revision}"\ndown_revision = {down!r}\n'
            f"branch_labels = None\ndepends_on = None\n\n\ndef upgrade():\n    op.execute({statement!r})\n",
            encoding="utf-8",
        )

    different = _orders_that_differ(pg_engine, _config(str(pg_engine.url), tmp_path))

    assert different == (["t_right"] if differs else [])

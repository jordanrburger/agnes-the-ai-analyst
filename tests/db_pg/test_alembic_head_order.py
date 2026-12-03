from __future__ import annotations

from itertools import permutations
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
    "SELECT n.nspname, con.conrelid::regclass::text, con.conname, pg_get_constraintdef(con.oid) FROM pg_constraint con "
    "JOIN pg_namespace n ON n.oid = con.connamespace WHERE n.nspname = ANY(:schemas)",
    "SELECT schemaname, indexname, indexdef FROM pg_indexes WHERE schemaname = ANY(:schemas)",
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


def _recreate_foreign_key(action: str) -> str:
    return (
        "DO $$ BEGIN CREATE TABLE IF NOT EXISTS parent_t (id int PRIMARY KEY); "
        "CREATE TABLE IF NOT EXISTS child_t (id int); "
        "ALTER TABLE child_t DROP CONSTRAINT IF EXISTS child_fk; "
        f"ALTER TABLE child_t ADD CONSTRAINT child_fk FOREIGN KEY (id) REFERENCES parent_t ON DELETE {action}; END $$"
    )


def _full_snapshot(engine) -> tuple:
    with engine.connect() as conn:
        definitions = [
            sorted(tuple(row) for row in conn.execute(sa.text(query), {"schemas": list(SCHEMAS)}))
            for query in DEFINITIONS
        ]
    return snapshot_schema(engine), definitions


def _orders_that_differ(engine, cfg: Config) -> list[tuple[str, str]]:
    snapshots = {}
    for order in permutations(sorted(ScriptDirectory.from_config(cfg).get_heads()), 2):
        _reset(engine)
        for head in order:
            command.upgrade(cfg, head)
        command.upgrade(cfg, "heads")
        snapshots[order] = _full_snapshot(engine)
    reference = next(iter(snapshots.values()))
    return [order for order, snapshot in snapshots.items() if snapshot != reference]


@pytest.mark.timeout(1800)
def test_every_order_of_the_heads_reaches_the_same_schema(pg_engine):
    cfg = _config(str(pg_engine.url))
    if len(ScriptDirectory.from_config(cfg).get_heads()) < 2:
        pytest.skip("one head: nothing to reorder")

    different = _orders_that_differ(pg_engine, cfg)

    assert not different, (
        f"upgrading the heads in the order(s) {different} gives another schema than the first order. "
        "Point the unmerged revision's down_revision at the sibling it touches the same object as."
    )


@pytest.mark.parametrize(
    "left, right, differs",
    [
        ("CREATE TABLE left_t (id int)", "CREATE TABLE right_t (id int)", False),
        ("CREATE OR REPLACE VIEW v AS SELECT 1 AS x", "CREATE OR REPLACE VIEW v AS SELECT 2 AS x", True),
        (_recreate_foreign_key("CASCADE"), _recreate_foreign_key("RESTRICT"), True),
    ],
    ids=["commuting", "last-writer-wins", "foreign-key-action"],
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

    assert different == ([("t_right", "t_left")] if differs else [])

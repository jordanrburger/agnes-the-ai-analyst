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


def _config(url: str) -> Config:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = url
    return cfg


def _heads() -> list[str]:
    return sorted(ScriptDirectory.from_config(_config("postgresql://unused")).get_heads())


def _reset(engine) -> None:
    with engine.begin() as conn:
        conn.execute(sa.text("DROP SCHEMA public CASCADE"))
        conn.execute(sa.text("CREATE SCHEMA public"))


@pytest.mark.timeout(1800)
def test_every_order_of_the_heads_reaches_the_same_schema(pg_engine):
    heads = _heads()
    if len(heads) < 2:
        pytest.skip("one head: nothing to reorder")
    cfg = _config(str(pg_engine.url))
    snapshots = {}
    for first in heads:
        _reset(pg_engine)
        command.upgrade(cfg, first)
        command.upgrade(cfg, "heads")
        snapshots[first] = snapshot_schema(pg_engine)
    reference = snapshots[heads[0]]
    different = [first for first, snapshot in snapshots.items() if snapshot != reference]
    assert not different, (
        f"upgrading {different} first gives a different schema than upgrading {heads[0]} first. "
        "Add depends_on to the revision that changes what the other head creates or alters."
    )

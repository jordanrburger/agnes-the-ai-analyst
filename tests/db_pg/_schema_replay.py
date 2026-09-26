"""``alembic upgrade head`` for the db_pg test harness, replayed from one real migration per process.

- The first harness upgrade to ``head`` on an empty ``public`` schema runs the real migrations
  and keeps a ``pg_dump -n public`` of the result; later ones replay that dump.
- Only calls made from test code (a ``tests.*`` module) are replayed. The app's own startup
  upgrade (``src/db_pg.py``), upgrades to a named revision and upgrades onto a non-empty
  schema always run alembic, as does every test in a ``test_alembic_*.py`` file or marked
  ``real_alembic`` (see ``runs_real_alembic``).
- If the dump cannot be taken, every later call runs alembic too.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path

import alembic.command
import sqlalchemy as sa

logger = logging.getLogger(__name__)

_real_upgrade = alembic.command.upgrade
_state: dict[str, str | bool | None] = {"dump": None, "disabled": False}


def _pg_dump_bin() -> str:
    import pixeltable_pgserver

    return str(Path(pixeltable_pgserver.__file__).parent / "pginstall" / "bin" / "pg_dump")


def _public_is_empty(engine: sa.Engine) -> bool:
    with engine.connect() as conn:
        count = conn.execute(
            sa.text(
                "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public'"
            )
        ).scalar()
    return count == 0


def run_pg_dump(url: str, *args: str) -> str:
    """``pg_dump`` of ``url`` with ``args``; the password goes through ``PGPASSWORD``, not argv."""
    target = sa.engine.make_url(url).set(drivername="postgresql")
    env = dict(os.environ)
    if target.password:
        env["PGPASSWORD"] = str(target.password)
    return subprocess.run(
        [_pg_dump_bin(), *args, target.set(password=None).render_as_string(hide_password=False)],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    ).stdout


def _take_dump(url: str) -> str:
    """``public`` as replayable SQL: psql meta-commands and ``CREATE SCHEMA public`` dropped."""
    out = run_pg_dump(url, "--no-owner", "--no-privileges", "-n", "public", "--inserts")
    return "\n".join(
        line for line in out.splitlines() if not line.startswith("\\") and line.strip() != "CREATE SCHEMA public;"
    )


def migrate_to_head(config) -> None:
    """Bring an empty ``public`` to alembic head: real migrations once, then the cached dump."""
    url = config.attributes.get("sqlalchemy.url")
    engine = sa.create_engine(str(url), poolclass=sa.pool.NullPool)
    try:
        if _state["disabled"] or not _public_is_empty(engine):
            _real_upgrade(config, "head")
            return
        if _state["dump"] is None:
            _real_upgrade(config, "head")
            try:
                _state["dump"] = _take_dump(str(url))
            except (OSError, subprocess.CalledProcessError) as exc:
                logger.warning("pg_dump unavailable (%s); db_pg tests run every alembic upgrade", exc)
                _state["disabled"] = True
            return
        raw = engine.raw_connection()
        try:
            raw.cursor().execute(_state["dump"])
            raw.commit()
        finally:
            raw.close()
    finally:
        engine.dispose()


def _upgrade(config, revision, *args, **kwargs):
    caller = sys._getframe(1).f_globals.get("__name__", "")
    if (
        revision != "head"
        or args
        or kwargs
        or not caller.startswith("tests.")
        or not config.attributes.get("sqlalchemy.url")
    ):
        return _real_upgrade(config, revision, *args, **kwargs)
    return migrate_to_head(config)


def runs_real_alembic(node) -> bool:
    """Whether ``node`` tests the migrations themselves, so no upgrade in it may be replayed."""
    return node.path.name.startswith("test_alembic_") or node.get_closest_marker("real_alembic") is not None


def install() -> None:
    """Route ``alembic.command.upgrade`` through the harness replay for the rest of the process."""
    alembic.command.upgrade = _upgrade

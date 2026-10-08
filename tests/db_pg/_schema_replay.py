"""``migrate_to_head``: a db_pg test's schema at alembic head, from one real migration per process.

- Setup calls ``migrate_to_head(cfg)`` where it would call ``command.upgrade(cfg, "head")``.
- The first call in a process on an empty ``public`` runs the real migrations and keeps a
  ``pg_dump -n public`` of the result; later calls replay that dump.
- A non-empty ``public``, or a dump that cannot be taken, runs alembic.
- Tests of the migrations themselves call alembic directly (``test_schema_replay.py`` enforces it
  for every other file).
"""

from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path

import sqlalchemy as sa
from alembic import command

logger = logging.getLogger(__name__)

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
            command.upgrade(config, "head")
            return
        if _state["dump"] is None:
            command.upgrade(config, "head")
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

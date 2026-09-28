"""Alembic 0169 — the usage-telemetry delivery-health singleton table.

Spec: docs/superpowers/specs/2026-09-26-artifact-expiry-reminders-usage-telemetry-design.md
§2. PG-ONLY (A3 ratchet): Alembic is the only schema step, no
``_vN_to_v(N+1)`` in ``src/db.py``.
"""

from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0168_artifact_expiry_telemetry"
_THIS = "0169_usage_telemetry_state"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _tables(engine) -> set[str]:
    return set(sa.inspect(engine).get_table_names())


def _columns(engine, table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(engine).get_columns(table)}


def test_upgrade_creates_singleton_row(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    assert "artifact_usage_telemetry_state" not in _tables(pg_engine)

    command.upgrade(cfg, _THIS)
    assert "artifact_usage_telemetry_state" in _tables(pg_engine)
    assert {
        "id",
        "last_success_at",
        "last_error",
        "paused",
        "consecutive_exhausted_batches",
        "updated_at",
    } <= _columns(pg_engine, "artifact_usage_telemetry_state")

    with pg_engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT id, paused, consecutive_exhausted_batches FROM artifact_usage_telemetry_state")
        ).all()
    assert len(rows) == 1
    row = rows[0]
    assert row.id == "default"
    assert row.paused is False
    assert row.consecutive_exhausted_batches == 0


def test_upgrade_is_idempotent_on_rerun(pg_engine):
    """Re-running upgrade (e.g. a merge that replays it) must not insert a
    second singleton row or fail on the already-created table."""
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    command.upgrade(cfg, _THIS)  # no-op the second time
    with pg_engine.connect() as conn:
        count = conn.execute(sa.text("SELECT COUNT(*) FROM artifact_usage_telemetry_state")).scalar()
    assert count == 1


def test_downgrade_drops_table(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    command.downgrade(cfg, _PREV)
    assert "artifact_usage_telemetry_state" not in _tables(pg_engine)

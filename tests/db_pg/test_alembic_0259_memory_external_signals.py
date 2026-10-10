from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0258_memory_explicit_capture"
_THIS = "0259_memory_external_signals"


def _alembic_config(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _insert_signal(conn, signal_id, origin, **extra):
    columns = {
        "id": signal_id,
        "source": "keboola_kai_memory" if origin == "external_kb" else "chat",
        "thread_id": f"t-{signal_id}",
        "signal_ordinal": 0,
        "prompt_version": 0,
        "signal_kind": "user_taught",
        "subject": "x",
        "origin": origin,
        **extra,
    }
    conn.execute(
        sa.text(
            f"INSERT INTO memory_signals ({', '.join(columns)}) VALUES ({', '.join(':' + c for c in columns)})"
        ),
        columns,
    )


def test_downgrade_drops_external_signals_and_keeps_the_others(pg_engine):
    from alembic import command

    cfg = _alembic_config(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        _insert_signal(conn, "msig_ext", "external_kb", source_ref="conn1", external_id="n1")
        _insert_signal(conn, "msig_cap", "explicit_capture", turn_id="t1", capture_id="c1")
        _insert_signal(conn, "msig_ses", "session_analysis")
    command.downgrade(cfg, _PREV)
    with pg_engine.connect() as conn:
        ids = {r[0] for r in conn.execute(sa.text("SELECT id FROM memory_signals"))}
        evidence = {
            r[0]
            for r in conn.execute(
                sa.text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = 'improvement_proposal_evidence'"
                )
            )
        }
    assert ids == {"msig_cap", "msig_ses"}
    assert not {"approved_upstream", "withdrawn_at"} & evidence

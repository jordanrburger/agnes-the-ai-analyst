from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]
_PREV = "0298_attachment_fetch_faults"
_THIS = "0299_source_gaps_off_review"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _proposal(conn, pid: str, *, status: str, created_by: str, kinds: list[str]) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO improvement_proposals (id, target_kind, action, status, subject, payload, created_by,"
            " support_distinct_users) VALUES (:id, 'memory', 'create', :status, 's', '{}'::jsonb, :by, :support)"
        ),
        {"id": pid, "status": status, "by": created_by, "support": len(kinds)},
    )
    for n, kind in enumerate(kinds):
        conn.execute(
            sa.text(
                "INSERT INTO improvement_proposal_evidence (id, proposal_id, evidence_kind, evidence_key, signal_kind,"
                " statement, evidence_quote, user_id) VALUES (:id, :pid, 'signal', :key, :kind, 's', 'q', :user)"
            ),
            {"id": f"{pid}_e{n}", "pid": pid, "key": f"{pid}_{n}", "kind": kind, "user": f"u{n}"},
        )


def test_upgrade_moves_only_open_or_dismissed_gap_only_agent_proposals(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        _proposal(conn, "gap", status="drafted", created_by="improvement-agent", kinds=["source_gap", "source_gap"])
        _proposal(conn, "gap_verified", status="verified", created_by="improvement-agent", kinds=["source_gap"])
        _proposal(
            conn, "mixed", status="unverified", created_by="improvement-agent", kinds=["source_gap", "user_taught"]
        )
        _proposal(conn, "decided", status="rejected", created_by="improvement-agent", kinds=["source_gap"])
        _proposal(conn, "applied", status="applied", created_by="improvement-agent", kinds=["source_gap"])
        _proposal(conn, "taught", status="drafted", created_by="improvement-agent", kinds=["user_taught"])
        _proposal(conn, "by_admin", status="drafted", created_by="admin1", kinds=["source_gap"])
    command.upgrade(cfg, _THIS)
    with pg_engine.connect() as conn:
        rows = {
            r.id: (r.target_kind, r.status)
            for r in conn.execute(sa.text("SELECT id, target_kind, status FROM improvement_proposals"))
        }
        support = dict(conn.execute(sa.text("SELECT id, support_distinct_users FROM improvement_proposals")).all())
    assert rows == {
        "gap": ("source_gap", "unverified"),
        "gap_verified": ("source_gap", "verified"),
        "mixed": ("memory", "unverified"),
        "decided": ("source_gap", "rejected"),
        "applied": ("memory", "applied"),
        "taught": ("memory", "drafted"),
        "by_admin": ("memory", "drafted"),
    }
    assert (support["mixed"], support["gap"], support["taught"]) == (1, 2, 1)
    command.downgrade(cfg, _PREV)
    with pg_engine.connect() as conn:
        restored = dict(conn.execute(sa.text("SELECT id, support_distinct_users FROM improvement_proposals")).all())
        kinds = {r.target_kind for r in conn.execute(sa.text("SELECT target_kind FROM improvement_proposals"))}
    assert (restored["mixed"], restored["gap"], kinds) == (2, 2, {"memory"})

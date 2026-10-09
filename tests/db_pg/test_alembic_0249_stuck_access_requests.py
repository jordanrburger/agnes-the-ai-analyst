from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0248_rewrite_inbox_row_wording"
_THIS = "0249_resolve_stuck_requests"


def _alembic_config(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _artifact(conn, artifact_id: str, status: str) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO artifacts (id, share_id, owner_user_id, title, status) "
            "VALUES (:id, :id, 'owner', 't', :status)"
        ),
        {"id": artifact_id, "status": status},
    )


def _request(conn, request_id: str, artifact_id: str, status: str, decided_by: str | None = None) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO artifact_access_requests (id, artifact_id, requester_user_id, status, decided_by) "
            "VALUES (:id, :aid, 'req', :status, :by)"
        ),
        {"id": request_id, "aid": artifact_id, "status": status, "by": decided_by},
    )


def _notice(conn, request_id: str, kind: str = "artifact_access_request") -> None:
    conn.execute(
        sa.text(
            "INSERT INTO notifications (id, user_id, kind, title, event_key, target_type, target_id) "
            "VALUES (:id, 'owner', :kind, 'T', :ek, 'artifact_access_request', :tid)"
        ),
        {"id": f"n_{request_id}", "kind": kind, "ek": f"access_request:{request_id}:created", "tid": request_id},
    )


def test_0236_closes_rows_whose_target_went_away_and_keeps_live_ones(pg_engine):
    from alembic import command

    cfg = _alembic_config(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        for uid, name in (("owner", "Olga Owner"), ("req", "Req"), ("admin", "Dana Novak")):
            conn.execute(
                sa.text("INSERT INTO users (id, email, name) VALUES (:i, :e, :n)"),
                {"i": uid, "e": f"{uid}@test.com", "n": name},
            )
        _artifact(conn, "live", "draft")
        _artifact(conn, "binned", "trashed")
        _request(conn, "r_live", "live", "pending")
        _request(conn, "r_binned", "binned", "pending")
        _request(conn, "r_approved", "live", "approved", "admin")
        _request(conn, "r_declined", "live", "declined", "admin")
        _request(conn, "r_resolved", "live", "resolved", "owner")
        _request(conn, "r_cancelled", "live", "cancelled")
        _request(conn, "r_binned_answered", "binned", "approved", "admin")
        for rid in (
            "r_live",
            "r_binned",
            "r_approved",
            "r_declined",
            "r_resolved",
            "r_cancelled",
            "r_binned_answered",
            "r_gone",
        ):
            _notice(conn, rid)
        _notice(conn, "r_other_kind", kind="artifact_mention")
        conn.execute(
            sa.text(
                "INSERT INTO notifications (id, user_id, kind, title, event_key, target_type, target_id, "
                "resolved_at, resolution) VALUES ('n_done', 'owner', 'artifact_access_request', 'T', 'k_done', "
                "'artifact_access_request', 'r_binned', now(), 'Approved by Someone')"
            )
        )

    command.upgrade(cfg, _THIS)

    with pg_engine.connect() as conn:
        rows = {
            r.id: (r.resolution, r.resolved_by, r.resolved_at is not None)
            for r in conn.execute(sa.text("SELECT id, resolution, resolved_by, resolved_at FROM notifications"))
        }
    assert rows == {
        "n_r_live": (None, None, False),
        "n_r_binned": ("Artifact moved to the bin", None, True),
        "n_r_approved": ("Approved by Dana Novak", "admin", True),
        "n_r_declined": ("Declined by Dana Novak", "admin", True),
        "n_r_resolved": ("They already had access", None, True),
        "n_r_cancelled": ("No longer needed", None, True),
        "n_r_binned_answered": ("Approved by Dana Novak", "admin", True),
        "n_r_gone": ("Artifact deleted", None, True),
        "n_r_other_kind": (None, None, False),
        "n_done": ("Approved by Someone", None, True),
    }

    command.downgrade(cfg, _PREV)
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM notifications WHERE resolved_at IS NOT NULL")).scalar() == 8


def test_0236_is_the_single_alembic_head():
    from alembic.script import ScriptDirectory

    script = ScriptDirectory(str(REPO_ROOT / "migrations"))
    heads = script.get_heads()
    assert len(heads) == 1
    assert _THIS in {rev.revision for rev in script.iterate_revisions(heads[0], "base")}
    assert script.get_revision(_THIS).down_revision == _PREV

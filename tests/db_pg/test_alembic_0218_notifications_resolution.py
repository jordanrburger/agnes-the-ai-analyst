from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0217_admin_queue_notify_state"
_THIS = "0218_notifications_resolution"


def _alembic_config(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _artifact(conn, artifact_id: str, *, status: str, expires: bool) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO artifacts (id, share_id, owner_user_id, title, status, expires_at) "
            "VALUES (:id, :id, 'u1', 't', :status, CASE WHEN :exp THEN now() + interval '7 days' END)"
        ),
        {"id": artifact_id, "status": status, "exp": expires},
    )


def _version(conn, artifact_id: str, number: int, review_state: str) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO artifact_versions (artifact_id, number, state, title, source_type, html_key, "
            "code_review_state) VALUES (:id, :n, 'live', 't', 'html', :key, :rs)"
        ),
        {"id": artifact_id, "n": number, "key": f"artifacts/{artifact_id}/v{number}/index.html", "rs": review_state},
    )


def _notify(conn, nid: str, kind: str, event_key: str, target_type: str, target_id: str, age_hours: int) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO notifications (id, user_id, kind, title, event_key, target_type, target_id, created_at) "
            "VALUES (:id, 'u1', :kind, 'T', :ek, :tt, :tid, now() - make_interval(hours => :age))"
        ),
        {"id": nid, "kind": kind, "ek": event_key, "tt": target_type, "tid": target_id, "age": age_hours},
    )


def test_0218_closes_old_work_that_is_already_done_and_keeps_what_still_waits(pg_engine):
    from alembic import command

    cfg = _alembic_config(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email, name) VALUES ('u1', 'u1@test.com', 'U1')"))
        _artifact(conn, "live_exp", status="final", expires=True)
        _artifact(conn, "draft_now", status="draft", expires=False)
        _version(conn, "live_exp", 1, "flagged")
        _version(conn, "live_exp", 2, "approved")
        _notify(conn, "exp_old", "artifact_expiry", "artifact_expiry:n1", "artifact", "live_exp", 48)
        _notify(conn, "exp_new", "artifact_expiry", "artifact_expiry:n2", "artifact", "live_exp", 1)
        _notify(conn, "exp_draft", "artifact_expiry", "artifact_expiry:n3", "artifact", "draft_now", 1)
        _notify(conn, "cr_held", "artifact_code_review", "code_review:live_exp:1:flagged", "artifact", "live_exp", 5)
        _notify(conn, "cr_done", "artifact_code_review", "code_review:live_exp:2:flagged", "artifact", "live_exp", 5)
        _notify(conn, "run_gone", "agent_schedule_attention", "agent_run:r9:attention", "agent_run", "r9", 5)
        _notify(conn, "mention", "artifact_mention", "mention:m1", "artifact", "live_exp", 5)

    command.upgrade(cfg, _THIS)

    with pg_engine.connect() as conn:
        rows = {
            r.id: r.resolution
            for r in conn.execute(sa.text("SELECT id, resolution FROM notifications WHERE resolved_at IS NOT NULL"))
        }
    assert rows == {
        "exp_old": "Replaced by a newer reminder",
        "exp_draft": "No longer expiring",
        "cr_done": "Reviewed again",
        "run_gone": "Nothing is waiting any more",
    }

from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]
_PREV = "0683_chat_message_reactions"
_THIS = "0684_drop_agent_messaging"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _task(conn, task_id: str, subject: str, state: str = "waiting_for_answer") -> None:
    conn.execute(
        sa.text(
            "INSERT INTO agent_tasks (id, agent_id, owner_user_id, subject_id, subject_label, topic_session_id, "
            "state, origin_prompt) VALUES (:id, 'ag1', 'u1', :subject, 'label', :topic, :state, 'prompt')"
        ),
        {"id": task_id, "subject": subject, "topic": f"topic-{task_id}", "state": state},
    )


def test_tasks_waiting_on_a_retired_handoff_or_exchange_are_settled(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email, name) VALUES ('u1', 'u1@test.com', 'U One')"))
        conn.execute(
            sa.text("INSERT INTO agents (id, owner_user_id, name, slug) VALUES ('ag1', 'u1', 'Agent', 'agent')")
        )
        _task(conn, "t_wait", "handoff-wait:h1")
        _task(conn, "t_target", "handoff:h1", "running")
        _task(conn, "t_exchange", "agent-thread:x1", "queued")
        _task(conn, "t_other", "something-else")
        conn.execute(
            sa.text(
                "INSERT INTO agent_handoffs (id, owner_user_id, from_agent_id, to_agent_id, origin, goal, from_task_id) "
                "VALUES ('h1', 'u1', 'ag1', 'ag1', 'chat', 'goal', 't_other')"
            )
        )
    command.upgrade(cfg, _THIS)
    with pg_engine.connect() as conn:
        rows = {
            r.id: (r.state, r.end_code)
            for r in conn.execute(sa.text("SELECT id, state, end_code FROM agent_tasks"))
        }
    assert rows["t_wait"] == ("cancelled", "messaging_retired")
    assert rows["t_target"] == ("cancelled", "messaging_retired")
    assert rows["t_exchange"] == ("cancelled", "messaging_retired")
    assert rows["t_other"] == ("cancelled", "messaging_retired")
    command.downgrade(cfg, _PREV)

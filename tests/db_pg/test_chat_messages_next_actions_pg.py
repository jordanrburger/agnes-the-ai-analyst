"""The two Postgres reads behind the next-actions loop on real tables:
``assistant_message_for_turn`` and ``assistant_contents_since`` (spec
2026-09-16 §1.2/§1.3). Alembic-head fixture idiom from test_chat_pg.py."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.chat.types import Surface
from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]
FENCED = "Answer.\n\n```next_actions\n- Break it down\n- Chart it\n```\n"


@pytest.fixture
def engine(pg_engine):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)
    return pg_engine


@pytest.fixture
def sessions(engine):
    from src.repositories.chat_sessions_pg import ChatSessionPgRepository

    return ChatSessionPgRepository(engine)


@pytest.fixture
def messages(engine):
    from src.repositories.chat_messages_pg import ChatMessagePgRepository

    return ChatMessagePgRepository(engine)


def test_assistant_contents_since_counts_only_the_asked_surface(sessions, messages):
    web = sessions.create_session(user_email="w@x.com", surface=Surface.WEB)
    slack = sessions.create_session(user_email="s@x.com", surface=Surface.SLACK_DM, slack_channel_id="C-na-1")
    messages.append_message(session_id=web.id, role="assistant", content=FENCED, turn_id="t-web")
    messages.append_message(session_id=web.id, role="assistant", content="no chips here", turn_id="t-web2")
    messages.append_message(session_id=web.id, role="user", content=FENCED)
    messages.append_message(session_id=slack.id, role="assistant", content=FENCED, turn_id="t-slack")
    upper = FENCED.replace("```next_actions", "```NEXT_ACTIONS")
    messages.append_message(session_id=web.id, role="assistant", content=upper, turn_id="t-web3")
    got = messages.assistant_contents_since(None, limit=10, surface="web")
    assert sorted(got) == sorted([FENCED, upper]), "the fence name is matched case-insensitively, like the extractor"
    assert len(messages.assistant_contents_since(None, limit=10)) == 3, "unfiltered: every surface"
    assert messages.assistant_contents_since(None, limit=10, surface="api") == []


def test_assistant_message_for_turn_is_scoped_to_the_session(sessions, messages):
    a = sessions.create_session(user_email="a@x.com", surface=Surface.WEB)
    b = sessions.create_session(user_email="b@x.com", surface=Surface.WEB)
    messages.append_message(session_id=a.id, role="user", content="q", turn_id="t1")
    m = messages.append_message(session_id=a.id, role="assistant", content=FENCED, turn_id="t1")
    got = messages.assistant_message_for_turn(a.id, "t1")
    assert got is not None and got.id == m.id and got.role == "assistant" and got.turn_id == "t1"
    assert messages.assistant_message_for_turn(b.id, "t1") is None, "another session cannot reach the turn"
    assert messages.assistant_message_for_turn(a.id, "nope") is None

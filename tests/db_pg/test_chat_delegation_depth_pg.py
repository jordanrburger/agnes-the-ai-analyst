"""A delegate child's depth survives on its row (migration 0167, Postgres-only).

Postgres twin of ``tests/test_formal_chat_turn_delegation_depth.py``: there
the DuckDB app-state backend has no column and a rebuild in a new process
fails closed; here the depth is read back from ``chat_sessions`` by every
rebuild, so a delegate child stays at depth 1 and an ordinary session keeps
its one hop across a restart.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
import sqlalchemy as sa

from app.chat.types import Surface
from src.duckdb_conn import _open_duckdb

REPO_ROOT = Path(__file__).resolve().parents[2]


def _upgrade(pg_engine, target: str = "head") -> None:
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    command.upgrade(cfg, target)


@pytest.fixture
def chat_repo(pg_engine, monkeypatch):
    _upgrade(pg_engine)
    # `ChatRepository` wires its Postgres delegates only when `use_pg()` is
    # true AT CONSTRUCTION — set the env first.
    monkeypatch.setenv("DATABASE_URL", str(pg_engine.url))
    from app.chat.persistence import ChatRepository

    repo = ChatRepository(_open_duckdb(":memory:"))
    assert repo._sessions_pg is not None, "the repository fell back to DuckDB — this test proves nothing"
    return repo


def test_the_depth_round_trips(chat_repo):
    child = chat_repo.create_session(user_email="u@x", surface=Surface.API, agent_id="a1", delegation_depth=1)
    plain = chat_repo.create_session(user_email="u@x", surface=Surface.API, agent_id="a1")

    assert chat_repo.get_session(child.id).delegation_depth == 1
    assert chat_repo.get_session(plain.id).delegation_depth == 0


def test_the_backfill_leaves_only_pre_existing_agent_api_rows_unknown(pg_engine):
    _upgrade(pg_engine, "0166_merge_upload_graphrename")
    with pg_engine.begin() as conn:
        for sid, surface, agent in (("s_web", "web", None), ("s_api", "api", None), ("s_agent", "api", "a1")):
            conn.execute(
                sa.text(
                    "INSERT INTO chat_sessions (id, user_email, surface, agent_id) VALUES (:id, 'u@x', :surface, :agent)"
                ),
                {"id": sid, "surface": surface, "agent": agent},
            )
    _upgrade(pg_engine)
    with pg_engine.connect() as conn:
        depths = dict(conn.execute(sa.text("SELECT id, delegation_depth FROM chat_sessions")).all())

    # An agent-API session is the only kind a delegation creates; whether a
    # pre-existing one was a delegate child is unknowable, so it is refused.
    assert depths == {"s_web": 0, "s_api": 0, "s_agent": None}


def test_a_delegate_child_rebuilt_by_a_new_process_reads_its_depth_back(chat_repo, tmp_path):
    from app.chat.workdir import WorkdirManager
    from app.coordination.factory import reset_coordination_for_tests
    from tests.chat_fakes import FakeProvider, FakeWS, _wait_until
    from tests.test_formal_chat_turn_delegation_depth import _delegation_reason, _mgr

    reset_coordination_for_tests()
    bundled = tmp_path / "bundled"
    bundled.mkdir()
    (bundled / "CLAUDE.md").write_text("d")
    workdir_mgr = WorkdirManager(
        data_dir=tmp_path / "data",
        repo=chat_repo,
        bundled_template_dir=bundled,
        server_url="https://example",
        agnes_version="0.55.0",
        get_marketplace_sha=lambda: "sha-1",
        get_template_status=lambda: None,
    )
    provider = FakeProvider()
    mgr1 = _mgr(chat_repo, workdir_mgr, provider)

    async def _run():
        child = await mgr1.create_session(user_email="u@x", surface=Surface.API, delegation_depth=1)
        plain = await mgr1.create_session(user_email="u@x", surface=Surface.API)
        # A new process: nothing in memory, only the rows.
        mgr2 = _mgr(chat_repo, workdir_mgr, provider)
        results = {}
        for s in (child, plain):
            await mgr2.attach(s.id, FakeWS())
            await _wait_until(lambda s=s: s.id in mgr2._live)
            results[s.id] = (mgr2._live[s.id].delegation_depth, await _delegation_reason(mgr2, s.id))
            await mgr2.kill(s.id, reason="test_done")
        return results[child.id], results[plain.id]

    try:
        child_result, plain_result = asyncio.run(_run())
    finally:
        reset_coordination_for_tests()
    assert child_result == (1, "depth_exceeded")
    assert plain_result[0] == 0 and plain_result[1].startswith("passed_guards"), plain_result


def test_a_pre_0167_row_of_unknown_depth_is_refused_only_if_it_could_be_a_child(chat_repo, pg_engine):
    from app.chat.config import ChatConfig
    from app.chat.manager import _MAX_DELEGATION_DEPTH, ChatManager

    agent_api = chat_repo.create_session(user_email="u@x", surface=Surface.API, agent_id="a1")
    web = chat_repo.create_session(user_email="u@x", surface=Surface.WEB)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE chat_sessions SET delegation_depth = NULL"))
    mgr = ChatManager(provider=None, workdir_mgr=None, repo=chat_repo, config=ChatConfig(enabled=True))

    assert mgr._delegation_depth_of(chat_repo.get_session(agent_api.id)) == _MAX_DELEGATION_DEPTH
    assert mgr._delegation_depth_of(chat_repo.get_session(web.id)) == 0

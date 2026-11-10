from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

OWNER = {"id": "pgowner1", "email": "pg-owner@test.com", "is_admin": False}


@pytest.fixture
def api(pg_engine_at_head, monkeypatch):
    from fastapi import Depends, FastAPI
    from fastapi.testclient import TestClient

    from app.api.chat import require_chat_access
    from app.api.chat import router as chat_router
    from app.auth.dependencies import get_current_user
    from app.chat.config import ChatConfig
    from app.chat.manager import ChatManager
    from app.chat.persistence import ChatRepository
    from src.duckdb_conn import _open_duckdb

    monkeypatch.setenv("DATABASE_URL", str(pg_engine_at_head.url))
    repo = ChatRepository(_open_duckdb(":memory:"))
    app = FastAPI()
    app.include_router(chat_router)
    app.state.chat_repo = repo
    app.state.chat_manager = ChatManager(
        provider=MagicMock(spawn=AsyncMock()),
        workdir_mgr=MagicMock(),
        repo=repo,
        config=ChatConfig(enabled=True, provider="docker"),
    )

    async def _granted(u: dict = Depends(get_current_user)) -> dict:
        return u

    app.dependency_overrides[get_current_user] = lambda: OWNER
    app.dependency_overrides[require_chat_access] = _granted
    monkeypatch.setattr("app.chat.artifact_harvest.object_store", lambda: None)
    return SimpleNamespace(client=TestClient(app), repo=repo)


def _outputs(name: str, data: bytes) -> SimpleNamespace:
    entries = [SimpleNamespace(name=name, size=len(data), type="file")]
    return SimpleNamespace(
        files=SimpleNamespace(list=AsyncMock(return_value=entries), read=AsyncMock(return_value=data))
    )


def test_a_reload_keeps_the_file_card_of_a_turn_recorded_without_an_object_store(api):
    from app.chat.turn_outputs import record_turn_outputs
    from app.chat.types import Surface

    session = api.repo.create_session(user_email=OWNER["email"], surface=Surface.WEB)
    for turn_id in ("t1", "t2", "t3"):
        api.repo.append_message(session_id=session.id, role="assistant", content=turn_id, turn_id=turn_id)
    asyncio.run(record_turn_outputs(session.id, "t1", _outputs("primes.csv", b"n,prime\n1,2\n")))

    rows = api.client.get(f"/api/chat/sessions/{session.id}/messages").json()
    assert rows[0]["files"] == [{"path": "outputs/primes.csv", "name": "primes.csv", "size_bytes": 12}]

    asyncio.run(record_turn_outputs(session.id, "t2", _outputs("primes.csv", b"n,prime\n1,2\n")))
    asyncio.run(record_turn_outputs(session.id, "t3", _outputs("primes.csv", b"n,prime\n1,3\n")))

    rows = api.client.get(f"/api/chat/sessions/{session.id}/messages").json()
    assert [[f["name"] for f in row["files"]] for row in rows] == [[], [], ["primes.csv"]]


def test_a_large_file_listed_without_a_modification_time_is_not_read_every_turn(api):
    from app.chat.turn_outputs import record_turn_outputs
    from app.chat.types import Surface

    session = api.repo.create_session(user_email=OWNER["email"], surface=Surface.WEB)
    big = _outputs("report.parquet", b"x" * (512 * 1024))

    first = asyncio.run(record_turn_outputs(session.id, "t1", big))
    again = asyncio.run(record_turn_outputs(session.id, "t2", big))

    assert [f["name"] for f in first] == ["report.parquet"]
    assert again == []
    assert big.files.read.await_count == 0

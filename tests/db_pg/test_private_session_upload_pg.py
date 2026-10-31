from __future__ import annotations

import json

import pytest

pytestmark = pytest.mark.pg


@pytest.fixture
def world(pg_engine_with_schema, monkeypatch, tmp_path):
    from src.repositories import users_repo
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, _ = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine_with_schema)
    for user_id in ("owner1", "other1"):
        users_repo().create(id=user_id, email=f"{user_id}@example.com", name=user_id)
    processed: list[tuple[str, str]] = []
    monkeypatch.setattr("app.api.upload.process_single_session", lambda *args: processed.append(args))
    return client, tmp_path, processed


def _headers(user_id: str) -> dict:
    from app.auth.jwt import create_access_token

    return {"Authorization": f"Bearer {create_access_token(user_id, f'{user_id}@example.com')}"}


def _transcript(session_id: str) -> bytes:
    turns = [
        {"type": "summary", "summary": "x"},
        {"type": "user", "sessionId": session_id, "message": {"content": "secret plan"}},
        {"type": "assistant", "sessionId": session_id, "message": {"content": [{"type": "text", "text": "ok"}]}},
    ]
    return "\n".join(json.dumps(t) for t in turns).encode()


def _codex_rollout(session_id: str) -> bytes:
    meta = {"type": "session_meta", "payload": {"id": session_id, "cwd": "/w"}}
    turn = {"type": "response_item", "payload": {"type": "message", "role": "user", "content": "secret plan"}}
    return "\n".join(json.dumps(t) for t in (meta, turn)).encode()


def _upload(client, user_id: str, name: str, body: bytes):
    response = client.post("/api/upload/sessions", files={"file": (name, body)}, headers=_headers(user_id))
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize(
    ("name", "body"),
    [
        ("sess-p1.jsonl", _transcript("sess-p1")),
        ("codex-sess-p1.jsonl", _codex_rollout("sess-p1")),
        ("renamed.jsonl", _transcript("sess-p1")),
        ("rollout-2026-10-31-sess-p1.jsonl", _codex_rollout("sess-p1")),
    ],
)
def test_an_upload_of_a_session_its_uploader_marked_private_is_not_stored_or_processed(world, name, body):
    from src.repositories import audit_repo

    client, data_dir, processed = world
    marked = client.put("/api/upload/private-sessions/sess-p1", headers=_headers("owner1"))
    assert marked.status_code == 200, marked.text

    answer = _upload(client, "owner1", name, body)

    assert answer["skipped"] == "private" and answer["session_id"] == "sess-p1"
    assert not (data_dir / "user_sessions" / "owner1" / name).exists()
    assert processed == []
    refused, _ = audit_repo().query(user_id="owner1", action="session.upload_refused")
    assert [row["params"]["session_id"] for row in refused] == ["sess-p1"]


def test_a_private_mark_only_refuses_the_uploader_who_made_it(world):
    client, data_dir, processed = world
    client.put("/api/upload/private-sessions/sess-p2", headers=_headers("owner1"))

    assert "skipped" not in _upload(client, "owner1", "sess-public.jsonl", _transcript("sess-public"))
    assert "skipped" not in _upload(client, "other1", "sess-p2.jsonl", _transcript("sess-p2"))

    assert (data_dir / "user_sessions" / "owner1" / "sess-public.jsonl").exists()
    assert (data_dir / "user_sessions" / "other1" / "sess-p2.jsonl").exists()
    assert sorted(processed) == [("other1", "sess-p2.jsonl"), ("owner1", "sess-public.jsonl")]

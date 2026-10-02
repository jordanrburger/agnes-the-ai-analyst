from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.chat import session_export
from app.chat.session_export import ensure_chat_transcript_current, export_chat_session_jsonl
from app.chat.types import Surface
from src import session_purge
from src.db import get_system_db

OWNER_ID = "u_owner"
OWNER_EMAIL = "owner@example.com"


@pytest.fixture
def chat_api(e2e_env, shared_app, monkeypatch):
    from app.auth.jwt import create_access_token
    from app.chat.persistence import ChatRepository
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository
    from src.repositories.users import UserRepository
    from tests.test_chat_api import _make_mock_manager

    session_dir = e2e_env["data_dir"] / "user_sessions"
    monkeypatch.setenv("SESSION_DATA_DIR", str(session_dir))
    conn = get_system_db()
    UserRepository(conn).create(id=OWNER_ID, email=OWNER_EMAIL, name="Owner")
    grp = UserGroupsRepository(conn).create(name="chat-owners", description="chat", created_by="test")
    UserGroupMembersRepository(conn).add_member(OWNER_ID, grp["id"], source="admin", added_by="test")
    ResourceGrantsRepository(conn).create(
        group_id=grp["id"], resource_type="chat", resource_id="chat", assigned_by="test", requirement="required"
    )
    repo = ChatRepository(conn)
    shared_app.state.chat_repo = repo
    shared_app.state.chat_manager = _make_mock_manager(repo)
    headers = {"Authorization": f"Bearer {create_access_token(OWNER_ID, OWNER_EMAIL)}"}
    yield {"client": TestClient(shared_app), "headers": headers, "repo": repo, "dir": session_dir / OWNER_ID}
    conn.close()


def _chat_with_messages(repo) -> str:
    session = repo.create_session(user_email=OWNER_EMAIL, surface=Surface.WEB)
    repo.append_message(session_id=session.id, role="user", content="what did ACME buy last quarter?")
    repo.append_message(session_id=session.id, role="assistant", content="Three licences.")
    return session.id


def _let_days_pass(monkeypatch, days: int) -> None:
    later = datetime.now(UTC) + timedelta(days=days)
    monkeypatch.setattr(
        session_export,
        "transcript_expired",
        lambda last_activity, retention_days: session_purge.transcript_expired(
            last_activity, retention_days, now=later
        ),
    )


def _audit_params(action: str, resource: str) -> dict:
    from src.repositories import audit_repo

    rows, _ = audit_repo().query(action=action, limit=10)
    row = next(row for row in rows if row["resource"] == resource)
    params = row["params"]
    return json.loads(params) if isinstance(params, str) else params


def test_a_permanently_deleted_chat_leaves_no_transcript_behind(chat_api):
    chat_id = _chat_with_messages(chat_api["repo"])
    kept_id = _chat_with_messages(chat_api["repo"])
    transcript = export_chat_session_jsonl(chat_id)
    kept = export_chat_session_jsonl(kept_id)
    assert transcript is not None and transcript.is_file()

    response = chat_api["client"].delete(f"/api/chat/sessions/{chat_id}/permanent", headers=chat_api["headers"])

    assert response.status_code == 204, response.text
    assert sorted(path.name for path in chat_api["dir"].iterdir()) == [kept.name, f"{kept.name}.watermark"]
    assert _audit_params("chat.session.delete", f"session:{chat_id}")["transcript_files"] == 2


def test_an_archived_chat_keeps_its_transcript(chat_api):
    chat_id = _chat_with_messages(chat_api["repo"])

    response = chat_api["client"].put(
        f"/api/chat/sessions/{chat_id}/archived", json={"archived": True}, headers=chat_api["headers"]
    )

    assert response.status_code == 200, response.text
    assert (chat_api["dir"] / f"chat-{chat_id}.jsonl").is_file()


def test_an_export_that_loses_the_race_with_a_delete_removes_what_it_wrote(chat_api, monkeypatch):
    chat_id = _chat_with_messages(chat_api["repo"])
    write_watermark = session_export._write_export_watermark

    def delete_the_session_mid_export(target, watermark):
        write_watermark(target, watermark)
        chat_api["repo"].hard_delete_session(chat_id)

    monkeypatch.setattr(session_export, "_write_export_watermark", delete_the_session_mid_export)

    assert export_chat_session_jsonl(chat_id) is None
    assert list(chat_api["dir"].iterdir()) == []


def test_an_export_that_cannot_confirm_the_chat_still_exists_keeps_nothing(chat_api, monkeypatch):
    import src.repositories as repositories

    chat_id = _chat_with_messages(chat_api["repo"])
    session_repo = repositories.chat_session_repo
    write_watermark = session_export._write_export_watermark

    def break_the_session_store_after_the_write(target, watermark):
        write_watermark(target, watermark)

        def unavailable():
            raise RuntimeError("session store unavailable")

        monkeypatch.setattr(repositories, "chat_session_repo", unavailable)

    monkeypatch.setattr(session_export, "_write_export_watermark", break_the_session_store_after_the_write)

    assert export_chat_session_jsonl(chat_id) is None
    monkeypatch.setattr(repositories, "chat_session_repo", session_repo)
    assert list(chat_api["dir"].iterdir()) == []


def test_a_chat_past_the_retention_window_is_not_exported_again(chat_api, monkeypatch):
    chat_id = _chat_with_messages(chat_api["repo"])
    _let_days_pass(monkeypatch, 45)
    monkeypatch.setattr(session_export, "get_session_transcripts_retention_days", lambda: 30)

    assert export_chat_session_jsonl(chat_id) is None
    freshness = ensure_chat_transcript_current(chat_id)

    assert freshness.retention_expired is True
    assert freshness.path is None
    assert not chat_api["dir"].exists()


def test_retention_off_exports_a_chat_however_old(chat_api, monkeypatch):
    chat_id = _chat_with_messages(chat_api["repo"])
    _let_days_pass(monkeypatch, 4000)

    assert export_chat_session_jsonl(chat_id) is not None


def test_the_viewer_says_why_an_expired_transcript_is_missing_or_frozen():
    from app.api.admin_sessions import _chat_transcript_freshness_note, _chat_transcript_not_found_detail
    from app.chat.session_export import ChatTranscriptFreshness

    expired = ChatTranscriptFreshness(
        path=None,
        session_found=True,
        lookup_failed=False,
        export_disabled=False,
        message_count=2,
        last_message_at=datetime.now(UTC) - timedelta(days=45),
        retention_expired=True,
    )

    assert _chat_transcript_not_found_detail(expired)["error"] == "chat_transcript_expired"
    note = _chat_transcript_freshness_note(expired, served="{}")
    assert note["verified"] is False
    assert note["reason"] == "chat_transcript_expired"

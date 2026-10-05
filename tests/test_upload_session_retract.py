import io
import json
from datetime import UTC, datetime
from pathlib import Path

from src.db import get_system_db


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _user_id(role):
    from src.repositories import users_repo

    email = {"analyst": "analyst@test.com", "admin": "admin@test.com"}[role]
    return users_repo().get_by_email(email)["id"]


def _upload(seeded_app, role, name, body=b'{"type":"user"}\n'):
    resp = seeded_app["client"].post(
        "/api/upload/sessions",
        files={"file": (name, io.BytesIO(body), "application/x-ndjson")},
        headers=_auth(seeded_app[f"{role}_token"]),
    )
    assert resp.status_code == 200
    return resp


def _stored(role, name) -> Path:
    from app.utils import get_data_dir

    return get_data_dir() / "user_sessions" / _user_id(role) / name


def _delete(seeded_app, role, name):
    return seeded_app["client"].delete(f"/api/upload/sessions/{name}", headers=_auth(seeded_app[f"{role}_token"]))


def test_retract_removes_own_file_and_reports_counts(seeded_app):
    _upload(seeded_app, "analyst", "abc.jsonl")
    assert _stored("analyst", "abc.jsonl").is_file()
    resp = _delete(seeded_app, "analyst", "abc.jsonl")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["filename"] == "abc.jsonl"
    assert body["removed"]["transcript_files"] >= 1
    assert body["failed"] == []
    assert not _stored("analyst", "abc.jsonl").exists()


def test_retract_codex_filename(seeded_app):
    _upload(seeded_app, "analyst", "codex-0199-aaaa.jsonl")
    resp = _delete(seeded_app, "analyst", "codex-0199-aaaa.jsonl")
    assert resp.status_code == 200
    assert not _stored("analyst", "codex-0199-aaaa.jsonl").exists()


def test_retract_purges_derived_rows(seeded_app):
    from src.repositories import session_processor_state_repo

    _upload(seeded_app, "analyst", "derived.jsonl")
    key = f"{_user_id('analyst')}/derived.jsonl"
    session_processor_state_repo().mark_processed(
        processor_name="usage",
        session_file=key,
        username="analyst@test.com",
        items_count=1,
        file_hash="h",
        read_at=datetime.now(UTC),
    )
    resp = _delete(seeded_app, "analyst", "derived.jsonl")
    assert resp.json()["removed"]["processor_state"] >= 1
    assert not session_processor_state_repo().is_processed("usage", key, "h")


def test_retract_leaves_other_users_file(seeded_app):
    _upload(seeded_app, "admin", "shared-name.jsonl")
    _upload(seeded_app, "analyst", "shared-name.jsonl")
    assert _delete(seeded_app, "analyst", "shared-name.jsonl").status_code == 200
    assert not _stored("analyst", "shared-name.jsonl").exists()
    assert _stored("admin", "shared-name.jsonl").is_file()


def test_retract_missing_file_is_idempotent(seeded_app):
    resp = _delete(seeded_app, "analyst", "never-there.jsonl")
    assert resp.status_code == 200
    assert resp.json()["removed"]["transcript_files"] == 0


def test_retract_rejects_bad_filename(seeded_app):
    assert _delete(seeded_app, "analyst", "a$b.jsonl").status_code == 400
    assert _delete(seeded_app, "analyst", ".hidden").status_code == 400
    assert _delete(seeded_app, "analyst", "..").status_code in (400, 404, 405)


def test_retract_cannot_escape_into_another_directory(seeded_app):
    _upload(seeded_app, "admin", "victim.jsonl")
    admin_id = _user_id("admin")
    resp = seeded_app["client"].delete(
        f"/api/upload/sessions/..%2F{admin_id}%2Fvictim.jsonl", headers=_auth(seeded_app["analyst_token"])
    )
    assert resp.status_code in (400, 404, 405)
    assert _stored("admin", "victim.jsonl").is_file()


def test_retract_requires_auth(seeded_app):
    assert seeded_app["client"].delete("/api/upload/sessions/abc.jsonl").status_code == 401


def test_retract_writes_audit_row_without_content(seeded_app):
    _upload(seeded_app, "analyst", "audited.jsonl", b'{"secret":"do-not-log"}\n')
    _delete(seeded_app, "analyst", "audited.jsonl")
    conn = get_system_db()
    rows = conn.execute("SELECT params FROM audit_log WHERE action='session.retract'").fetchall()
    conn.close()
    assert len(rows) == 1
    params = json.loads(rows[0][0])
    assert params["filename"] == "audited.jsonl"
    assert "do-not-log" not in rows[0][0]


def test_server_advertises_retract_capability(seeded_app):
    caps = seeded_app["client"].get("/api/health").headers.get("X-Agnes-Accepts", "")
    assert "session-retract" in [t.strip() for t in caps.split(",")]


def test_one_shot_processing_does_not_resurrect_a_retracted_session(seeded_app, monkeypatch):
    from services.session_pipeline import runner
    from services.session_processors.usage import UsageProcessor
    from src.repositories import session_processor_state_repo

    _upload(seeded_app, "analyst", "racing.jsonl")
    user_id = _user_id("analyst")
    key = f"{user_id}/racing.jsonl"
    original = UsageProcessor.process_session

    def retract_while_processing(self, path, *args, **kwargs):
        result = original(self, path, *args, **kwargs)
        _delete(seeded_app, "analyst", "racing.jsonl")
        return result

    monkeypatch.setattr(UsageProcessor, "process_session", retract_while_processing)
    session_processor_state_repo().delete_for_session_files([key])
    runner.process_single_session(user_id, "racing.jsonl")
    assert not _stored("analyst", "racing.jsonl").exists()
    assert not session_processor_state_repo().is_processed("usage", key, "anything")
    state = session_processor_state_repo().delete_for_session_files([key])
    assert state == 0


def test_the_scheduled_sweep_does_not_resurrect_a_retracted_session(seeded_app, monkeypatch):
    from app.utils import get_data_dir
    from services.session_pipeline import runner
    from services.session_processors.usage import UsageProcessor
    from src.repositories import session_processor_state_repo

    _upload(seeded_app, "analyst", "sweeping.jsonl")
    user_id = _user_id("analyst")
    key = f"{user_id}/sweeping.jsonl"
    session_processor_state_repo().delete_for_session_files([key])
    original = UsageProcessor.process_session

    def retract_while_processing(self, path, *args, **kwargs):
        result = original(self, path, *args, **kwargs)
        if Path(path).name == "sweeping.jsonl":
            _delete(seeded_app, "analyst", "sweeping.jsonl")
        return result

    monkeypatch.setattr(UsageProcessor, "process_session", retract_while_processing)
    runner.run_processor(None, UsageProcessor(), session_data_dir=get_data_dir() / "user_sessions")
    assert not _stored("analyst", "sweeping.jsonl").exists()
    assert session_processor_state_repo().delete_for_session_files([key]) == 0

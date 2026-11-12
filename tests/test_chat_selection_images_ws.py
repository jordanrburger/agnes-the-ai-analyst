from __future__ import annotations

import asyncio
import inspect
import threading

import pytest

from app.api import chat as chat_mod
from app.chat.artifact_selection_images import SelectionImageStaging
from tests.test_artifact_selection_image_staging import _Uploads
from tests.test_artifact_selection_rich_images import _png
from tests.test_artifacts_companion_context import USER, _agent, _AgentsRepo, _ArtifactsRepo, _pub

EMAIL = USER["email"]


class _RecordingWs:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send_json(self, frame: dict) -> None:
        self.sent.append(frame)


class _Repo:
    def __init__(self) -> None:
        self.duplicate = False
        self.lookups = 0

    def get_session(self, chat_id):
        from tests.test_artifact_selection_grounding import _session

        return _session() if chat_id == "chat-1" else None

    def get_message_by_client_msg_id(self, session_id, client_msg_id):
        self.lookups += 1
        return {"id": "row-1"} if self.duplicate else None


@pytest.fixture
def env(tmp_path, monkeypatch):
    from tests.test_artifact_selection_grounding import _Service

    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _ArtifactsRepo(_pub()))
    monkeypatch.setattr("src.repositories.agents_repo", lambda: _AgentsRepo([_agent()]))
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, pub: "read")
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: True)
    monkeypatch.setattr("app.instance_config.artifact_chat_selection_images", lambda: 3)
    monkeypatch.setattr("src.artifacts.service.service", lambda: _Service())
    monkeypatch.setattr(chat_mod, "log_safe", lambda **kw: None)
    monkeypatch.setattr(
        "src.repositories.users_repo",
        lambda: type("U", (), {"get_by_email": lambda self, e: dict(USER) if e == EMAIL else None})(),
    )
    uploads = _Uploads()
    monkeypatch.setattr("src.repositories.chat_uploads_repo", lambda: uploads)
    return {"uploads": uploads, "files": tmp_path / "data" / "users" / EMAIL / "workspace" / "uploads"}


def _files(env) -> list[str]:
    return sorted(p.name for p in env["files"].iterdir()) if env["files"].exists() else []


def _pick():
    return {"kind": "pick", "text": "MRR", "image": _png()}


def _compose(repo, *, staging, client_msg_id="s1", raw_artifacts=None, ws=None):
    return asyncio.run(
        chat_mod._compose_user_msg(
            ws or _RecordingWs(),
            repo,
            "chat-1",
            EMAIL,
            "Why?",
            _pick(),
            client_msg_id=client_msg_id,
            raw_artifacts=raw_artifacts,
            images=staging,
        )
    )


def test_a_refused_attachment_stages_no_image(env, monkeypatch):
    from app.chat.artifact_attachments import AttachmentRefused

    def _refusing(user, refs):
        raise AttachmentRefused("artifact_not_found")

    monkeypatch.setattr("app.chat.artifact_attachments.resolve_attachments", _refusing)
    ws = _RecordingWs()
    staging = SelectionImageStaging(EMAIL, "chat-1")
    assert _compose(_Repo(), staging=staging, raw_artifacts=[{"ref": "art1"}], ws=ws) is None
    assert ws.sent[-1]["reason"] == "artifact_not_found"
    assert _files(env) == [] and env["uploads"].rows == {} and staging.names == []


def test_a_duplicate_submit_stages_nothing(env):
    repo = _Repo()
    repo.duplicate = True
    staging = SelectionImageStaging(EMAIL, "chat-1")
    assert _compose(repo, staging=staging) is not None
    assert repo.lookups == 1 and _files(env) == [] and staging.names == []


def test_a_clean_submit_stages_once_after_every_check(env):
    repo = _Repo()
    staging = SelectionImageStaging(EMAIL, "chat-1")
    out = _compose(repo, staging=staging)
    assert _files(env) == staging.names and len(staging.names) == 1
    assert f"uploads/{staging.names[0]}" in out


def test_the_budget_includes_the_attachment_block(env, monkeypatch):
    from app.chat import artifact_attachments

    seen: list[str] = []
    real = artifact_attachments.render_attached

    def _render(items, question):
        seen.append(question)
        return real(items, question)

    monkeypatch.setattr(artifact_attachments, "resolve_attachments", lambda user, refs: [])
    monkeypatch.setattr(artifact_attachments, "render_attached", _render)
    _compose(_Repo(), staging=SelectionImageStaging(EMAIL, "chat-1"), raw_artifacts=[{"ref": "art1"}])
    assert len(seen) == 2 and "artifact-selection-00000000-000000-00000000-0.png" in seen[0]


class _Lands:
    def __init__(self, message_id="msg-1"):
        self.message_id = message_id

    async def send_user_message(self, *args, **kwargs):
        return self.message_id


class _Explodes:
    async def send_user_message(self, *args, **kwargs):
        raise ValueError("db down before persist")


def _deliver(ws, mgr, outcome):
    return asyncio.run(
        chat_mod._deliver_user_msg(ws, mgr, "chat-x", "hello", sender_email=EMAIL, client_msg_id="s1", outcome=outcome)
    )


def test_a_persisted_but_undelivered_submit_counts_as_persisted():
    from app.chat.manager import UserMessagePersistedButUndelivered

    class _Undelivered:
        async def send_user_message(self, *args, **kwargs):
            raise UserMessagePersistedButUndelivered(client_msg_id="s1", message_id="m1")

    outcome: dict = {}
    _deliver(_RecordingWs(), _Undelivered(), outcome)
    assert outcome == {"persisted": True}


def test_the_ws_owner_keeps_images_only_for_a_persisted_row(env):
    async def _run(mgr, ws):
        return await chat_mod._submit_with_selection(
            ws,
            mgr,
            _Repo(),
            "chat-1",
            EMAIL,
            "Why?",
            _pick(),
            client_msg_id="s1",
            raw_artifacts=None,
            budget=None,
        )

    asyncio.run(_run(_Lands(), _RecordingWs()))
    kept = _files(env)
    assert len(kept) == 1 and set(env["uploads"].rows) == set(kept)

    asyncio.run(_run(_Explodes(), _RecordingWs()))
    assert _files(env) == kept

    asyncio.run(_run(_Lands(message_id=None), _RecordingWs()))
    assert _files(env) == kept

    class _GoneWs(_RecordingWs):
        async def send_json(self, frame):
            raise RuntimeError("socket closed")

    with pytest.raises(RuntimeError):
        asyncio.run(_run(_Lands(), _GoneWs()))
    assert len(_files(env)) == 2


def test_cancelling_the_compose_strands_no_staged_file(env, monkeypatch):
    from app.chat import artifact_selection_images as staging_mod

    entered = threading.Event()
    release = threading.Event()
    real_write = staging_mod._write

    def _slow_write(*args, **kwargs):
        entered.set()
        release.wait(5)
        return real_write(*args, **kwargs)

    monkeypatch.setattr(staging_mod, "_write", _slow_write)

    async def _main():
        task = asyncio.create_task(
            chat_mod._submit_with_selection(
                _RecordingWs(),
                _Lands(),
                _Repo(),
                "chat-1",
                EMAIL,
                "Why?",
                _pick(),
                client_msg_id="s1",
                raw_artifacts=None,
                budget=None,
            )
        )
        assert await asyncio.to_thread(entered.wait, 5)
        task.cancel()
        for _ in range(5):
            await asyncio.sleep(0)
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(_main())
    assert _files(env) == [] and env["uploads"].rows == {}


def test_open_in_full_chat_rescopes_only_uploads_the_source_chat_could_see(monkeypatch):
    from app.chat.sandbox_uploads import referenced_upload_names, rescope_referenced_uploads

    texts = [
        (
            'Selection {"images": ["uploads/artifact-selection-20260929-100000-abcdef01-1.png", '
            '"uploads/artifact-selection-20260929-100000-abcdef01-2.png"]}\n\nWhy?'
        ),
        "[Attached image: uploads/pasted-20260901-101530-1.png — open it with the Read tool before answering.]",
        (
            "again uploads/artifact-selection-20260929-100000-abcdef01-1.png and /data/uploads/not-a-ref.png "
            "and uploads/../etc"
        ),
    ]
    assert referenced_upload_names(texts) == [
        "artifact-selection-20260929-100000-abcdef01-1.png",
        "artifact-selection-20260929-100000-abcdef01-2.png",
        "pasted-20260901-101530-1.png",
    ]
    uploads = _Uploads()
    uploads.rows = {
        "artifact-selection-20260929-100000-abcdef01-1.png": {"companion-1"},
        "pasted-20260901-101530-1.png": {"another-chat"},
    }
    monkeypatch.setattr("src.repositories.chat_uploads_repo", lambda: uploads)
    assert rescope_referenced_uploads(EMAIL, texts, "new-1", source_chat_id="companion-1") == 1
    assert uploads.rows["artifact-selection-20260929-100000-abcdef01-1.png"] == {"companion-1", "new-1"}
    assert uploads.rows["pasted-20260901-101530-1.png"] == {"another-chat"}
    assert rescope_referenced_uploads(EMAIL, texts, "new-2", source_chat_id="unrelated") == 0
    assert rescope_referenced_uploads(EMAIL, ["no uploads here"], "new-3", source_chat_id="companion-1") == 0

    src = inspect.getsource(chat_mod.open_in_full_chat)
    assert "rescope_referenced_uploads(" in src and "source_chat_id=chat_id" in src


def test_an_already_failed_admission_closes_staged_images_without_blocking_the_gateway(env, monkeypatch):
    from concurrent.futures import Future

    staging = SelectionImageStaging(EMAIL, "chat-1")
    _compose(_Repo(), staging=staging)
    assert len(_files(env)) == 1
    completed = Future()
    completed.set_exception(RuntimeError("transaction rejected"))
    entered = threading.Event()
    release = threading.Event()
    closed = threading.Event()
    real_close = staging.close

    def gated_close():
        entered.set()
        try:
            assert release.wait(3)
        finally:
            real_close()
            closed.set()

    monkeypatch.setattr(staging, "close", gated_close)

    async def run():
        try:
            chat_mod._release_selection_after_admission(staging, completed)
            assert await asyncio.to_thread(entered.wait, 3)
            assert not closed.is_set()
            progressed = asyncio.Event()
            asyncio.get_running_loop().call_soon(progressed.set)
            await progressed.wait()
            release.set()
            assert await asyncio.to_thread(closed.wait, 3)
        finally:
            release.set()

    asyncio.run(run())
    assert _files(env) == [] and env["uploads"].rows == {}

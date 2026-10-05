from __future__ import annotations

from pathlib import Path

from app.chat.sandbox_uploads import visible_upload_paths
from app.chat.workdir import UPLOAD_STORAGE_BY_ID, upload_storage_path


def _row(upload_id: str, chat_id: str) -> dict:
    return {
        "id": upload_id,
        "owner_email": "fallback@x.com",
        "owner_chat_id": chat_id,
        "filename": "data.csv",
        "visible_chat_ids": ["chat-B"],
        "storage": UPLOAD_STORAGE_BY_ID,
    }


def test_a_missing_newest_upload_yields_to_an_older_visible_one(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    newest = _row("cup_" + "b" * 16, "chat-B")
    older = _row("cup_" + "a" * 16, "chat-A")
    kept = upload_storage_path("fallback@x.com", older["id"], "data.csv")
    kept.parent.mkdir(parents=True)
    kept.write_bytes(b"x\n1\n")

    class Repo:
        def visible_uploads(self, owner_email, chat_id):
            return [newest, older]

    monkeypatch.setattr("src.repositories.chat_uploads_repo", lambda: Repo())

    assert visible_upload_paths("fallback@x.com", "chat-B") == {"data.csv": Path(kept)}


def test_the_newest_upload_wins_while_its_bytes_exist(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    newest = _row("cup_" + "b" * 16, "chat-B")
    older = _row("cup_" + "a" * 16, "chat-A")
    for row in (newest, older):
        path = upload_storage_path("fallback@x.com", row["id"], "data.csv")
        path.parent.mkdir(parents=True)
        path.write_bytes(b"x\n1\n")

    class Repo:
        def visible_uploads(self, owner_email, chat_id):
            return [newest, older]

    monkeypatch.setattr("src.repositories.chat_uploads_repo", lambda: Repo())

    assert visible_upload_paths("fallback@x.com", "chat-B")["data.csv"] == upload_storage_path(
        "fallback@x.com", newest["id"], "data.csv"
    )

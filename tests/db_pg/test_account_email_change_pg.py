from __future__ import annotations

from types import SimpleNamespace

import pytest
import yaml

from tests.db_pg._parity_sweep_util import build_seeded_client

OLD = "analyst@test.com"
NEW = "new@example.com"


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    monkeypatch.delenv("LOCAL_DEV_MODE", raising=False)
    monkeypatch.delenv("SEED_ADMIN_EMAIL", raising=False)
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    from app.chat.persistence import ChatRepository

    client.app.state.chat_repo = ChatRepository(None)
    return SimpleNamespace(client=client, admin={"Authorization": f"Bearer {admin_token}"}, data_dir=tmp_path)


def _switch_on(env) -> None:
    body = {"sections": {"features": {"account_email_change_and_merge": True}}}
    saved = env.client.post("/api/admin/server-config", json=body, headers=env.admin)
    assert saved.status_code == 200, saved.text


def _change(env, email: str = NEW, **body):
    return env.client.post("/api/users/analyst1/email", json={"email": email, **body}, headers=env.admin)


def _seed_analyst(env) -> str:
    from app.chat.types import Surface
    from src.repositories import chat_session_repo, chat_uploads_repo

    session = chat_session_repo().create_session(user_email=OLD, surface=Surface.WEB)
    chat_uploads_repo().record_upload(owner_email=OLD, chat_id=session.id, filename="report.csv")
    workspace = env.data_dir / "users" / OLD / "workspace"
    workspace.mkdir(parents=True)
    (workspace / "x.txt").write_text("kept")
    return session.id


def _email_of(user_id: str) -> str:
    from src.repositories import users_repo

    return users_repo().get_by_id(user_id)["email"]


def test_change_email_moves_chats_uploads_and_workdir(env):
    from app.utils import local_md_filename
    from src.repositories import chat_session_repo, chat_uploads_repo

    _switch_on(env)
    chat_id = _seed_analyst(env)
    orphan_md = env.data_dir / "user_local_md" / local_md_filename(NEW)
    orphan_md.parent.mkdir(parents=True)
    orphan_md.write_text("a former account's")

    changed = _change(env)

    assert changed.status_code == 200, changed.text
    report = changed.json()
    assert report["rewritten"]["chat_sessions.user_email"]["moved"] == 1
    assert report["rewritten"]["chat_uploads.owner_email"]["moved"] == 1
    assert _email_of("analyst1") == NEW
    assert chat_id in [session.id for session in chat_session_repo().list_sessions(NEW)]
    assert [row["filename"] for row in chat_uploads_repo().list_for_user(NEW)] == ["report.csv"]
    assert (env.data_dir / "users" / NEW / "workspace" / "x.txt").read_text() == "kept"
    assert not (env.data_dir / "users" / OLD).exists()
    assert [p.read_text() for p in orphan_md.parent.glob(f"orphaned-*/{orphan_md.name}")] == ["a former account's"]


def test_change_email_refuses_taken_address(env):
    from src.repositories import users_repo

    _switch_on(env)
    users_repo().create(id="other1", email="taken@example.com", name="Other")

    refused = _change(env, "Taken@example.com")

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "email_taken"
    assert _email_of("analyst1") == OLD


def test_change_email_refuses_listed_address(env):
    from app.instance_config import reset_cache

    state = env.data_dir / "state"
    state.mkdir(parents=True, exist_ok=True)
    (state / "instance.yaml").write_text(yaml.dump({"access": {"super_admins": [NEW]}}))
    reset_cache()
    _switch_on(env)

    refused = _change(env)

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "privileged_address"
    assert _email_of("analyst1") == OLD


def test_change_email_dry_run_writes_nothing(env):
    from src.repositories import chat_session_repo

    _switch_on(env)
    chat_id = _seed_analyst(env)

    preview = _change(env, dry_run=True)

    assert preview.status_code == 200, preview.text
    report = preview.json()
    assert report["dry_run"] is True
    assert report["rewritten"]["chat_sessions.user_email"]["moved"] == 1
    assert _email_of("analyst1") == OLD
    assert chat_session_repo().get_session(chat_id).user_email == OLD
    assert (env.data_dir / "users" / OLD / "workspace" / "x.txt").exists()
    assert not (env.data_dir / "users" / NEW).exists()


def test_change_email_404_when_switch_off(env):
    refused = _change(env)

    assert refused.status_code == 404, refused.text
    assert refused.json()["detail"]["code"] == "feature_disabled"
    assert _email_of("analyst1") == OLD

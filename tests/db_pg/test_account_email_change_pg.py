from __future__ import annotations

import os
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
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
    return SimpleNamespace(
        client=client, admin={"Authorization": f"Bearer {admin_token}"}, data_dir=tmp_path, engine=pg_engine
    )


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


@pytest.mark.parametrize(
    ("held", "asked", "code"),
    [
        ("taken@example.com", "Taken@example.com", "email_taken"),
        ("a_b@example.com", "a+b@example.com", "workdir_collision"),
    ],
    ids=["same-address", "same-workspace-folder"],
)
def test_change_email_refuses_an_address_another_account_holds(env, held, asked, code):
    from src.repositories import users_repo

    _switch_on(env)
    users_repo().create(id="other1", email=held, name="Other")

    refused = _change(env, asked)

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == code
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


def test_relink_removes_sign_in_links_and_reports_whether_any_existed(env):
    from src.repositories import group_sync_state_repo, user_external_identities_repo

    _switch_on(env)
    user_external_identities_repo().link(
        user_id="analyst1", provider_type="entra_oidc", tenant_id="t1", subject="sub-1", email_at_link=OLD
    )
    group_sync_state_repo().record("analyst1", "entra", "ok", applied=True)

    first = _change(env, relink=True)
    again = _change(env, "newer@example.com", relink=True)

    assert first.status_code == 200, first.text
    assert first.json()["relinked"] is True
    with env.engine.connect() as conn:
        for table in ("user_external_identities", "group_sync_state"):
            assert conn.execute(sa.text(f"SELECT count(*) FROM {table} WHERE user_id = 'analyst1'")).scalar() == 0
    assert again.status_code == 200, again.text
    assert again.json()["relinked"] is False


def test_rename_losing_the_race_for_the_address_is_refused_not_a_500(env):
    _switch_on(env)
    with env.engine.begin() as conn:
        conn.execute(
            sa.text(
                "CREATE FUNCTION race_for_address() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
                "IF NEW.email = 'new@example.com' THEN "
                "INSERT INTO users (id, email, name) VALUES ('racer', 'new@example.com', 'Racer'); END IF; "
                "RETURN NEW; END $$"
            )
        )
        conn.execute(
            sa.text(
                "CREATE TRIGGER race_for_address BEFORE UPDATE OF email ON users "
                "FOR EACH ROW EXECUTE FUNCTION race_for_address()"
            )
        )

    refused = _change(env)

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "email_taken"
    assert _email_of("analyst1") == OLD
    with env.engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM users WHERE id = 'racer'")).scalar() == 0


@pytest.mark.parametrize("address", ["new @example.com", "new@localhost"])
def test_change_email_refuses_malformed_address(env, address):
    _switch_on(env)

    refused = _change(env, address)

    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == "invalid_email"
    assert _email_of("analyst1") == OLD


ROOT_IGNORES_MODES = pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file permissions")


def _files_status() -> str:
    from src.repositories import account_email_changes_repo

    return account_email_changes_repo().get("analyst1")["files_status"]


def _seed_instructions(env) -> None:
    from app.utils import local_md_filename

    instructions = env.data_dir / "user_local_md" / local_md_filename(OLD)
    instructions.parent.mkdir(parents=True, exist_ok=True)
    instructions.write_text("my instructions")


def _assert_both_paths_landed(env) -> None:
    from app.utils import local_md_filename

    assert (env.data_dir / "users" / NEW / "workspace" / "x.txt").read_text() == "kept"
    assert not (env.data_dir / "users" / OLD).exists()
    assert list((env.data_dir / "users").glob("orphaned-*")) == []
    assert (env.data_dir / "user_local_md" / local_md_filename(NEW)).read_text() == "my instructions"


@contextmanager
def _mode(path, mode: int):
    before = path.stat().st_mode
    path.chmod(mode)
    try:
        yield
    finally:
        path.chmod(before)


@ROOT_IGNORES_MODES
def test_a_rename_whose_file_step_failed_finishes_when_the_same_change_is_repeated(env):
    _switch_on(env)
    _seed_analyst(env)

    with _mode(env.data_dir / "users", 0o500):
        first = _change(env)

    assert first.status_code == 200, first.text
    assert "error:PermissionError" in first.json()["files"].values()
    assert _email_of("analyst1") == NEW
    assert (env.data_dir / "users" / OLD / "workspace" / "x.txt").exists()
    assert _files_status() == "partial"

    repeated = _change(env)

    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["replay"] is True
    assert repeated.json()["old_email"] == OLD
    assert (env.data_dir / "users" / NEW / "workspace" / "x.txt").read_text() == "kept"
    assert not (env.data_dir / "users" / OLD).exists()
    assert _files_status() == "done"
    assert _change(env).json()["detail"]["code"] == "same_email"


@ROOT_IGNORES_MODES
def test_a_repeated_rename_keeps_a_path_the_failed_attempt_already_moved(env):
    _switch_on(env)
    _seed_analyst(env)
    _seed_instructions(env)

    with _mode(env.data_dir / "user_local_md", 0o500):
        first = _change(env)

    assert first.status_code == 200, first.text
    assert (env.data_dir / "users" / NEW / "workspace" / "x.txt").read_text() == "kept"
    assert _files_status() == "partial"

    repeated = _change(env)

    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["replay"] is True
    assert "error:" not in str(repeated.json()["files"])
    _assert_both_paths_landed(env)
    assert _files_status() == "done"


@ROOT_IGNORES_MODES
def test_unreadable_instructions_do_not_hold_back_the_workspace(env):
    _switch_on(env)
    _seed_analyst(env)
    _seed_instructions(env)

    with _mode(env.data_dir / "user_local_md", 0o000):
        first = _change(env)

    assert first.status_code == 200, first.text
    assert "error:PermissionError" in first.json()["files"].values()
    assert (env.data_dir / "users" / NEW / "workspace" / "x.txt").read_text() == "kept"
    assert _files_status() == "partial"

    repeated = _change(env)

    assert repeated.status_code == 200, repeated.text
    _assert_both_paths_landed(env)
    assert _files_status() == "done"


def test_a_repeated_rename_keeps_moved_paths_whose_outcome_was_never_recorded(env):
    _switch_on(env)
    _seed_analyst(env)
    _seed_instructions(env)
    with env.engine.begin() as conn:
        conn.execute(
            sa.text(
                "CREATE FUNCTION lose_files_outcome() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
                "IF NEW.files_status <> 'pending' THEN RAISE EXCEPTION 'database went away'; END IF; "
                "RETURN NEW; END $$"
            )
        )
        conn.execute(
            sa.text(
                "CREATE TRIGGER lose_files_outcome BEFORE UPDATE ON account_email_changes "
                "FOR EACH ROW EXECUTE FUNCTION lose_files_outcome()"
            )
        )

    first = _change(env)

    assert first.status_code == 200, first.text
    assert first.json()["files"]["rename_record"].startswith("error:")
    assert _files_status() == "pending"

    with env.engine.begin() as conn:
        conn.execute(sa.text("DROP TRIGGER lose_files_outcome ON account_email_changes"))
    repeated = _change(env)

    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["replay"] is True
    _assert_both_paths_landed(env)
    assert _files_status() == "done"

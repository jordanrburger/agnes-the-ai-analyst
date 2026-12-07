from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
import yaml

from tests.db_pg._parity_sweep_util import build_seeded_client

ORIGINAL = "analyst@test.com"
DUPLICATE = "new@example.com"
TOMBSTONE = "dup1@merged.invalid"
TENANT = "11111111-2222-3333-4444-555555555555"


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    monkeypatch.delenv("LOCAL_DEV_MODE", raising=False)
    monkeypatch.delenv("SEED_ADMIN_EMAIL", raising=False)
    monkeypatch.setenv("SESSION_DATA_DIR", str(tmp_path / "session_data"))
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    from src.repositories import users_repo

    users_repo().create(id="dup1", email=DUPLICATE, name="Duplicate")
    return SimpleNamespace(
        data_dir=tmp_path,
        engine=pg_engine,
        client=client,
        admin={"Authorization": f"Bearer {admin_token}"},
    )


@pytest.fixture
def refuse_membership_updates(env):
    with env.engine.begin() as conn:
        conn.execute(
            sa.text(
                "CREATE FUNCTION merge_test_refuse() RETURNS trigger LANGUAGE plpgsql AS "
                "$$ BEGIN RAISE EXCEPTION 'forced mid-merge failure'; END $$"
            )
        )
        conn.execute(
            sa.text(
                "CREATE TRIGGER merge_test_refuse BEFORE UPDATE ON user_group_members "
                "FOR EACH ROW EXECUTE FUNCTION merge_test_refuse()"
            )
        )
    yield
    with env.engine.begin() as conn:
        conn.execute(sa.text("DROP TRIGGER merge_test_refuse ON user_group_members"))
        conn.execute(sa.text("DROP FUNCTION merge_test_refuse()"))


def _merge(**overrides):
    from src.accounts.merge import merge_accounts

    kwargs = {"keep_email": "merged", "actor_id": "admin1"}
    kwargs.update(overrides)
    return merge_accounts("analyst1", "dup1", **kwargs)


def _account(user_id: str) -> tuple[str, bool]:
    from src.repositories import users_repo

    row = users_repo().get_by_id(user_id)
    return row["email"], bool(row["active"])


def _scalar(env, sql: str, **params):
    with env.engine.connect() as conn:
        return conn.execute(sa.text(sql), params).scalar()


def _seed_artifact(env, owner: str) -> None:
    with env.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, owner_user_id, title, head_version) "
                "VALUES ('a1', 'a1', :owner, 't', 1)"
            ),
            {"owner": owner},
        )
        conn.execute(
            sa.text(
                "INSERT INTO artifact_versions (artifact_id, number, state, title, source_type, html_key, "
                "author_user_id) VALUES ('a1', 1, 'live', 't', 'html', 'artifacts/a1/v1/index.html', :owner)"
            ),
            {"owner": owner},
        )


def _seed_scoped_memory(env) -> None:
    with env.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO improvement_proposals (id, action, status, subject, payload) VALUES "
                "('p1', 'create', 'unverified', 's', CAST('{\"scope\": \"agent:a1/user:dup1\"}' AS jsonb))"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO memory_items (id, current_revision, provenance, scope_kind, scope_user_id) "
                "VALUES ('m1', 1, 'session', 'user', 'dup1')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO memory_item_revisions (id, item_id, revision, title, statement, scope) VALUES "
                "('r1', 'm1', 1, 't', 's', 'user:dup1'), ('r2', 'm1', 2, 't', 's', 'user:dup10')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO memory_signals (id, origin, source, thread_id, signal_ordinal, prompt_version, "
                "signal_kind, owner_user_id, subject, statement) VALUES "
                "('sig1', 'personal_capture', 'chat', 't1', 0, 5, 'user_stated_self', 'dup1', 's', 's'), "
                "('sig2', 'personal_capture', 'chat', 't1', 1, 5, 'user_stated_self', 'dup1', 's', 's')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO memory_signal_placements (signal_id, place, scope) VALUES "
                "('sig1', 'brief', 'user:dup1'), ('sig2', 'brief', 'agent:a1/user:dup1')"
            )
        )


def test_merge_moves_everything_and_deactivates_duplicate(env):
    from app.chat.types import Surface
    from src.repositories import (
        access_token_repo,
        account_merges_repo,
        chat_session_repo,
        chat_uploads_repo,
        user_group_members_repo,
        user_groups_repo,
    )

    chat = chat_session_repo().create_session(user_email=DUPLICATE, surface=Surface.WEB)
    chat_uploads_repo().record_upload(owner_email=DUPLICATE, chat_id=chat.id, filename="report.csv")
    shared = user_groups_repo().create("Shared")["id"]
    own = user_groups_repo().create("Duplicate only")["id"]
    members = user_group_members_repo()
    members.add_member("analyst1", shared, source="admin")
    members.add_member("dup1", shared, source="admin")
    members.add_member("dup1", own, source="admin")
    access_token_repo().create(id="pat1", user_id="dup1", name="laptop", token_hash="h", prefix="p")
    _seed_artifact(env, "dup1")
    _seed_scoped_memory(env)
    (env.data_dir / "users" / ORIGINAL).mkdir(parents=True)
    (env.data_dir / "users" / ORIGINAL / "notes.txt").write_text("survivor")
    (env.data_dir / "users" / DUPLICATE / "workspace").mkdir(parents=True)
    (env.data_dir / "users" / DUPLICATE / "workspace" / "x.txt").write_text("duplicate")
    (env.data_dir / "users" / ORIGINAL / "workspace" / "notes").mkdir(parents=True)
    (env.data_dir / "users" / ORIGINAL / "workspace" / "notes" / "n.txt").write_text("survivor")
    (env.data_dir / "users" / DUPLICATE / "workspace" / "notes").mkdir(parents=True)
    (env.data_dir / "users" / DUPLICATE / "workspace" / "notes" / "n.txt").write_text("duplicate")
    for owner, upload_id in ((ORIGINAL, "cup_" + "a" * 16), (DUPLICATE, "cup_" + "b" * 16)):
        stored = env.data_dir / "users" / owner / "workspace" / "uploads" / ".objects" / upload_id
        stored.mkdir(parents=True)
        (stored / "report.csv").write_text(owner)
    (env.data_dir / "user_sessions" / "dup1").mkdir(parents=True)
    (env.data_dir / "user_sessions" / "dup1" / "s1.jsonl").write_text("{}")

    report = _merge(keep_email="survivor")

    assert report.final_email == ORIGINAL
    assert report.moved["user_group_members.user_id"].moved == 1
    assert report.moved["user_group_members.user_id"].kept_conflict == 1
    assert _account("analyst1") == (ORIGINAL, True)
    assert _account("dup1") == (TOMBSTONE, False)
    assert chat_session_repo().get_session(chat.id).user_email == ORIGINAL
    assert [row["filename"] for row in chat_uploads_repo().list_for_user(ORIGINAL)] == ["report.csv"]
    assert set(members.list_group_names_for_user("analyst1")) >= {"Shared", "Duplicate only"}
    assert _scalar(env, "SELECT user_id FROM personal_access_tokens WHERE id = 'pat1'") == "analyst1"
    assert _scalar(env, "SELECT owner_user_id FROM artifacts WHERE id = 'a1'") == "analyst1"
    assert _scalar(env, "SELECT author_user_id FROM artifact_versions WHERE artifact_id = 'a1'") == "analyst1"
    assert _scalar(env, "SELECT string_agg(scope, ',' ORDER BY signal_id) FROM memory_signal_placements") == (
        "user:analyst1,agent:a1/user:analyst1"
    )
    assert _scalar(env, "SELECT string_agg(scope, ',' ORDER BY id) FROM memory_item_revisions") == (
        "user:analyst1,user:dup10"
    )
    assert (
        _scalar(env, "SELECT payload->>'scope' FROM improvement_proposals WHERE id = 'p1'") == "agent:a1/user:analyst1"
    )
    record = account_merges_repo().get("dup1")
    assert (record["survivor_user_id"], record["files_status"]) == ("analyst1", "done")
    assert record["report"]["moved"]["personal_access_tokens.user_id"]["moved"] == 1
    assert (env.data_dir / "users" / ORIGINAL / "workspace" / "x.txt").read_text() == "duplicate"
    assert (env.data_dir / "users" / ORIGINAL / "notes.txt").read_text() == "survivor"
    assert not (env.data_dir / "users" / DUPLICATE).exists()
    assert (env.data_dir / "user_sessions" / "analyst1" / "s1.jsonl").exists()
    survivor_workspace = env.data_dir / "users" / ORIGINAL / "workspace"
    assert (survivor_workspace / "notes" / "n.txt").read_text() == "survivor"
    assert (survivor_workspace / "notes" / "merged-dup1" / "n.txt").read_text() == "duplicate"
    for owner, upload_id in ((ORIGINAL, "cup_" + "a" * 16), (DUPLICATE, "cup_" + "b" * 16)):
        assert (survivor_workspace / "uploads" / ".objects" / upload_id / "report.csv").read_text() == owner
    assert not (survivor_workspace / "merged-dup1").exists()


def _files(root) -> dict[str, str]:
    return {str(path.relative_to(root)): path.read_text() for path in sorted(root.rglob("*")) if path.is_file()}


def test_merge_keep_merged_email_survivor_rows_win(env):
    from src.accounts.files import merge_user_paths

    users = env.data_dir / "users"
    with env.engine.begin() as conn:
        for email, marker in ((ORIGINAL, "survivor"), (DUPLICATE, "duplicate")):
            conn.execute(
                sa.text("INSERT INTO user_workdirs (user_email, marketplace_sha) VALUES (:e, :m)"),
                {"e": email, "m": marker},
            )
            (users / email).mkdir(parents=True)
            (users / email / "shared.txt").write_text(marker)
            (users / email / f"{marker}-only.txt").write_text(marker)

    report = _merge()

    assert report.moved["user_workdirs.user_email"].kept_conflict == 1
    assert report.moved["email:renamed:user_workdirs.user_email"].moved == 1
    assert _account("analyst1") == (DUPLICATE, True)
    with env.engine.connect() as conn:
        rows = dict(conn.execute(sa.text("SELECT user_email, marketplace_sha FROM user_workdirs")).all())
    assert rows == {DUPLICATE: "survivor", TOMBSTONE: "duplicate"}
    merged_files = {
        f"{DUPLICATE}/shared.txt": "survivor",
        f"{DUPLICATE}/survivor-only.txt": "survivor",
        f"{DUPLICATE}/duplicate-only.txt": "duplicate",
        f"{DUPLICATE}/merged-dup1/shared.txt": "duplicate",
    }
    assert _files(users) == merged_files

    again = merge_user_paths("dup1", "analyst1", DUPLICATE, DUPLICATE, ORIGINAL)

    assert set(again.values()) <= {"absent", "unchanged"}
    assert _files(users) == merged_files


def test_merge_swaps_to_most_recent_linked_identity(env):
    from app.auth.providers.sso import bind_external_identity
    from src.repositories import user_external_identities_repo

    identities = user_external_identities_repo()
    for user_id, subject, email in (("analyst1", "old-sub", ORIGINAL), ("dup1", "new-sub", DUPLICATE)):
        identities.link(
            user_id=user_id, provider_type="entra_oidc", tenant_id=TENANT, subject=subject, email_at_link=email
        )
    with env.engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE user_external_identities SET last_login_at = CASE user_id "
                "WHEN 'analyst1' THEN now() - interval '1 day' ELSE now() END"
            )
        )

    report = _merge()

    assert report.identity_swaps == {"user_external_identities": "swapped"}
    user, error, _follow = bind_external_identity(
        provider_type="entra_oidc", subject="new-sub", tenant_id=TENANT, email=DUPLICATE, name="Person"
    )
    assert error is None
    assert user["id"] == "analyst1"


def test_merge_identity_swap_falls_back_to_link_time(env):
    from src.repositories import user_external_identities_repo

    identities = user_external_identities_repo()
    for user_id, subject, email in (("analyst1", "survivor-sub", ORIGINAL), ("dup1", "dup-sub", DUPLICATE)):
        identities.link(
            user_id=user_id, provider_type="entra_oidc", tenant_id=TENANT, subject=subject, email_at_link=email
        )
    with env.engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE user_external_identities SET "
                "last_login_at = CASE user_id WHEN 'analyst1' THEN NULL ELSE now() - interval '2 days' END, "
                "linked_at = CASE user_id WHEN 'analyst1' THEN now() ELSE now() - interval '3 days' END"
            )
        )

    report = _merge()

    assert report.identity_swaps == {"user_external_identities": "kept_survivor"}
    assert _scalar(env, "SELECT user_id FROM user_external_identities WHERE subject = 'survivor-sub'") == "analyst1"
    assert _scalar(env, "SELECT user_id FROM user_external_identities WHERE subject = 'dup-sub'") == "dup1"


def test_merge_rolls_back_when_the_self_check_finds_a_reference_left_behind(env):
    from src.accounts.errors import AccountChangeRefused
    from src.repositories import access_token_repo, account_merges_repo

    access_token_repo().create(id="pat1", user_id="dup1", name="laptop", token_hash="h", prefix="p")
    with env.engine.begin() as conn:
        conn.execute(
            sa.text(
                "CREATE FUNCTION merge_test_late_token() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
                "INSERT INTO personal_access_tokens (id, user_id, name, token_hash, prefix) "
                "VALUES ('pat2', 'dup1', 'late', 'h2', 'p2'); RETURN NULL; END $$"
            )
        )
        conn.execute(
            sa.text(
                "CREATE TRIGGER merge_test_late_token AFTER UPDATE ON personal_access_tokens "
                "FOR EACH STATEMENT EXECUTE FUNCTION merge_test_late_token()"
            )
        )

    with pytest.raises(AccountChangeRefused) as refused:
        _merge()

    assert (refused.value.code, refused.value.status) == ("self_check_failed", 500)
    assert _account("analyst1") == (ORIGINAL, True)
    assert _account("dup1") == (DUPLICATE, True)
    assert account_merges_repo().get("dup1") is None
    assert _scalar(env, "SELECT string_agg(id || ':' || user_id, ',') FROM personal_access_tokens") == "pat1:dup1"


def test_merge_losing_the_race_for_the_final_address_is_refused(env):
    from src.repositories import account_merges_repo

    with env.engine.begin() as conn:
        conn.execute(
            sa.text(
                "CREATE FUNCTION race_for_address() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
                "IF NEW.email = 'new@example.com' THEN "
                "INSERT INTO users (id, email, name) VALUES ('racer', NEW.email, 'Racer'); END IF; "
                "RETURN NEW; END $$"
            )
        )
        conn.execute(
            sa.text(
                "CREATE TRIGGER race_for_address BEFORE UPDATE OF email ON users "
                "FOR EACH ROW EXECUTE FUNCTION race_for_address()"
            )
        )

    refused = _api_merge(env, keep_email="merged")

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "email_taken"
    assert _account("analyst1") == (ORIGINAL, True)
    assert _account("dup1") == (DUPLICATE, True)
    assert account_merges_repo().get("dup1") is None
    assert _scalar(env, "SELECT count(*) FROM users WHERE id = 'racer'") == 0


def test_merge_rolls_back_on_mid_merge_failure(env, refuse_membership_updates):
    from app.chat.types import Surface
    from src.repositories import account_merges_repo, chat_session_repo, user_group_members_repo, user_groups_repo

    chat = chat_session_repo().create_session(user_email=DUPLICATE, surface=Surface.WEB)
    group = user_groups_repo().create("Duplicate only")["id"]
    user_group_members_repo().add_member("dup1", group, source="admin")

    with pytest.raises(sa.exc.DBAPIError, match="forced mid-merge failure"):
        _merge()

    assert _account("analyst1") == (ORIGINAL, True)
    assert _account("dup1") == (DUPLICATE, True)
    assert user_group_members_repo().list_group_names_for_user("dup1") == ["Duplicate only"]
    assert chat_session_repo().get_session(chat.id).user_email == DUPLICATE
    assert account_merges_repo().get("dup1") is None


def test_merge_refuses_privileged_address(env):
    from app.instance_config import reset_cache
    from src.accounts.errors import AccountChangeRefused

    state = env.data_dir / "state"
    state.mkdir(parents=True, exist_ok=True)
    (state / "instance.yaml").write_text(yaml.dump({"access": {"super_admins": [DUPLICATE]}}))
    reset_cache()

    with pytest.raises(AccountChangeRefused) as refused:
        _merge()

    assert refused.value.code == "privileged_address"
    assert _account("analyst1") == (ORIGINAL, True)
    assert _account("dup1") == (DUPLICATE, True)


def test_chained_merge_finishes_files_into_the_current_survivor(env):
    from src.accounts.errors import AccountChangeRefused
    from src.accounts.merge import merge_accounts
    from src.repositories import users_repo

    users_repo().create(id="third", email="third@example.com", name="Third")
    sessions = env.data_dir / "user_sessions"
    for owner, marker in (("dup1", "duplicate"), ("analyst1", "survivor")):
        (sessions / owner).mkdir(parents=True)
        (sessions / owner / "s1.jsonl").write_text(marker)
    blocker = sessions / "analyst1" / "merged-dup1"
    blocker.write_text("a file where the aside folder goes")
    assert _merge(keep_email="survivor").files_status == "partial"
    blocker.unlink()
    merge_accounts("third", "analyst1", keep_email="survivor", actor_id="admin1")
    users = env.data_dir / "users"
    for folder, marker in ((ORIGINAL, "left over"), ("third@example.com", "third")):
        (users / folder).mkdir(parents=True, exist_ok=True)
        (users / folder / "notes.txt").write_text(marker)

    with pytest.raises(AccountChangeRefused) as refused:
        _merge(keep_email="survivor")
    replay = merge_accounts("third", "dup1", keep_email="survivor", actor_id="admin1")

    assert (refused.value.code, refused.value.status) == ("account_merged", 409)
    assert "third" in refused.value.message
    assert (replay.replay, replay.survivor_id, replay.files_status) == (True, "third", "done")
    assert replay.survivor_email == "third@example.com"
    assert replay.files["user_sessions/dup1"] == "merged"
    assert (users / "third@example.com" / "notes.txt").read_text() == "third"
    assert (users / "third@example.com" / "merged-dup1" / "notes.txt").read_text() == "left over"
    assert (sessions / "third" / "s1.jsonl").read_text() == "survivor"
    assert (sessions / "third" / "merged-dup1" / "s1.jsonl").read_text() == "duplicate"
    assert not (sessions / "dup1").exists()
    assert not (sessions / "analyst1").exists()


def _api_merge(env, **body):
    payload = {"merged_user_id": "dup1", "keep_email": "survivor", **body}
    return env.client.post("/api/users/analyst1/merge", json=payload, headers=env.admin)


def test_merge_moves_pat_and_it_authenticates_as_survivor(env):
    from app.auth.jwt import create_access_token

    session = create_access_token("dup1", DUPLICATE)
    minted = env.client.post(
        "/auth/tokens",
        json={"name": "laptop", "expires_in_days": 30},
        headers={"Authorization": f"Bearer {session}"},
    )
    assert minted.status_code == 201, minted.text

    merged = _api_merge(env)

    assert merged.status_code == 200, merged.text
    me = env.client.get("/api/me", headers={"Authorization": f"Bearer {minted.json()['token']}"})
    assert me.status_code == 200, me.text
    assert me.json()["account_id"] == "analyst1"
    shown = env.client.get("/api/users/dup1", headers=env.admin)
    assert shown.json()["merged_into"] == "analyst1"


def test_activate_refuses_merged_account(env):
    assert _api_merge(env).status_code == 200

    refused = env.client.post("/api/users/dup1/activate", headers=env.admin)

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "account_merged"
    assert _account("dup1") == (TOMBSTONE, False)
    assert [
        env.client.delete(f"/api/users/{user_id}", headers=env.admin).status_code for user_id in ("dup1", "analyst1")
    ] == [204, 204]


def test_merged_account_stays_locked_after_its_survivor_is_deleted(env):
    pat = _mint_pat(env, "dup1", DUPLICATE)
    assert _api_merge(env).status_code == 200
    assert env.client.get("/api/me", headers=pat).status_code == 200

    assert env.client.delete("/api/users/analyst1", headers=env.admin).status_code == 204

    activated = env.client.patch("/api/users/dup1", json={"active": True}, headers=env.admin)
    renamed = env.client.post("/api/users/dup1/email", json={"email": "other@example.com"}, headers=env.admin)
    assert (activated.status_code, activated.json()["detail"]["code"]) == (409, "account_merged")
    assert (renamed.status_code, renamed.json()["detail"]["code"]) == (409, "account_merged"), renamed.text
    assert _account("dup1") == (TOMBSTONE, False)
    assert env.client.get("/api/me", headers=pat).status_code == 401
    assert env.client.get("/api/users/dup1", headers=env.admin).json()["merged_into"] is None


def _mint_pat(env, user_id: str, email: str) -> dict:
    from app.auth.jwt import create_access_token

    session = create_access_token(user_id, email)
    minted = env.client.post(
        "/auth/tokens",
        json={"name": "laptop", "expires_in_days": 30},
        headers={"Authorization": f"Bearer {session}"},
    )
    assert minted.status_code == 201, minted.text
    return {"Authorization": f"Bearer {minted.json()['token']}"}


def test_pat_of_deactivated_unmerged_account_stays_refused(env):
    from src.repositories import users_repo

    pat = _mint_pat(env, "dup1", DUPLICATE)
    users_repo().update("dup1", active=False)

    assert env.client.get("/api/me", headers=pat).status_code == 401


def test_pat_row_not_moved_to_the_survivor_stays_refused(env):
    pat = _mint_pat(env, "dup1", DUPLICATE)
    assert _api_merge(env).status_code == 200
    with env.engine.begin() as conn:
        conn.execute(sa.text("UPDATE personal_access_tokens SET user_id = 'dup1'"))

    assert env.client.get("/api/me", headers=pat).status_code == 401


def _knowledge_repository(user_id: str) -> None:
    from src.knowledge_repository.storage import repo_path
    from src.repositories import knowledge_repositories_repo

    knowledge_repositories_repo().create(user_id, [])
    path = repo_path(user_id)
    path.mkdir(parents=True)
    (path / "HEAD").write_text(user_id)


def _repository_owners(env) -> list[str]:
    with env.engine.connect() as conn:
        return list(conn.execute(sa.text("SELECT user_id FROM knowledge_repositories ORDER BY user_id")).scalars())


def test_merge_moves_the_duplicates_knowledge_repository_when_the_survivor_has_none(env):
    from src.knowledge_repository.owner_shares import WRITE_BACK_KIND
    from src.knowledge_repository.storage import repo_path

    _knowledge_repository("dup1")
    with env.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO knowledge_repository_leases (user_id, holder_kind, holder_ref, token_hash, generation, "
                "acquired_at, expires_at) VALUES ('dup1', 'laptop', 'mac', 'h', 3, now(), now() + interval '1 hour')"
            )
        )

    report = _merge()

    with env.engine.connect() as conn:
        lease = conn.execute(
            sa.text("SELECT user_id, holder_kind, token_hash, generation FROM knowledge_repository_leases")
        ).one()
    assert tuple(lease) == ("analyst1", None, None, 4)
    with env.engine.connect() as conn:
        write_backs = conn.execute(
            sa.text("SELECT idempotency_key FROM jobs WHERE kind = :kind"), {"kind": WRITE_BACK_KIND}
        ).scalars()
        assert list(write_backs) == [f"{WRITE_BACK_KIND}:analyst1"]
    assert _repository_owners(env) == ["analyst1"]
    assert (repo_path("analyst1") / "HEAD").read_text() == "dup1"
    assert not repo_path("dup1").exists()
    assert "moved" in report.files.values()


def test_merge_keeps_the_duplicates_knowledge_repository_when_the_survivor_has_one(env):
    from src.knowledge_repository.storage import repo_path

    _knowledge_repository("analyst1")
    _knowledge_repository("dup1")

    report = _merge()

    assert _repository_owners(env) == ["analyst1", "dup1"]
    assert (repo_path("analyst1") / "HEAD").read_text() == "analyst1"
    assert (repo_path("dup1") / "HEAD").read_text() == "dup1"
    assert report.kept_by_policy["knowledge_repositories.user_id"].startswith("the merged account's own")


def test_merge_keeps_a_prepared_numbers_consent_with_the_duplicate(env):
    from datetime import UTC, datetime

    from src.repositories import artifact_prepared_numbers_repo

    _seed_artifact(env, "dup1")
    artifact_prepared_numbers_repo().give_consent(
        artifact_id="a1",
        user_id="dup1",
        computation_digest="d",
        data_mode="viewer",
        credential_identity=None,
        source_ids=[],
        now=datetime.now(UTC),
    )

    report = _merge()

    assert _scalar(env, "SELECT user_id FROM artifact_prepared_consents") == "dup1"
    assert "artifact_prepared_consents.user_id" in report.kept_by_policy


def _agent(user_id: str, **modes) -> None:
    from src.repositories import agents_repo

    agents_repo().create(id="agent-dup", owner_user_id=user_id, name="Helper", slug="helper", **modes)


def test_agent_session_token_minted_before_a_merge_stays_refused(env, monkeypatch):
    from datetime import datetime, timedelta

    import app.auth.jwt as jwt_module
    from app.auth.access import mint_agent_session_jwt
    from app.auth.pat_resolver import resolve_token_to_user
    from app.chat.types import Surface
    from src.repositories import chat_session_repo, users_repo

    class _Earlier(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) - timedelta(seconds=60)

    _agent("dup1")
    before = chat_session_repo().create_session(user_email=DUPLICATE, surface=Surface.API, agent_id="agent-dup")
    with monkeypatch.context() as clock:
        clock.setattr(jwt_module, "datetime", _Earlier)
        stale = mint_agent_session_jwt(before.id)
    _merge()
    with env.engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE account_merges SET merged_at = merged_at - interval '30 seconds' WHERE merged_user_id = 'dup1'"
            )
        )
    survivor_email = users_repo().get_by_id("analyst1")["email"]
    after = chat_session_repo().create_session(user_email=survivor_email, surface=Surface.API, agent_id="agent-dup")
    fresh = mint_agent_session_jwt(after.id)

    assert resolve_token_to_user(None, stale) == (None, "invalid_token")
    principal, reason = resolve_token_to_user(None, fresh)
    assert reason is None
    assert (principal.owner_user_id, principal.caller_user_id) == ("analyst1", "analyst1")


def test_survivor_chat_session_token_minted_before_a_merge_is_refused(env, monkeypatch):
    import time

    from app.auth.access import mint_session_jwt
    from app.auth.pat_resolver import resolve_token_to_user
    from app.chat.types import Surface
    from src.repositories import chat_session_repo, users_repo

    survivor_email = users_repo().get_by_id("analyst1")["email"]
    chat = chat_session_repo().create_session(user_email=survivor_email, surface=Surface.WEB)
    real_time = time.time
    with monkeypatch.context() as clock:
        clock.setattr(time, "time", lambda: real_time() - 60)
        stale = mint_session_jwt(survivor_email, chat.id)
    _merge(keep_email="survivor")
    with env.engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE account_merges SET merged_at = merged_at - interval '30 seconds' WHERE merged_user_id = 'dup1'"
            )
        )
    fresh = mint_session_jwt(survivor_email, chat.id)

    assert resolve_token_to_user(None, stale) == (None, "invalid_token")
    user, reason = resolve_token_to_user(None, fresh)
    assert reason is None
    assert user["id"] == "analyst1"


def test_a_chat_token_minted_just_after_the_merge_is_accepted_and_one_without_micros_is_not(env):
    import jwt

    from app.auth.access import mint_session_jwt
    from app.auth.jwt import ALGORITHM, get_signing_secret
    from app.auth.pat_resolver import resolve_token_to_user
    from app.chat.types import Surface
    from src.repositories import chat_session_repo, users_repo

    _merge(keep_email="survivor")
    survivor_email = users_repo().get_by_id("analyst1")["email"]
    chat = chat_session_repo().create_session(user_email=survivor_email, surface=Surface.WEB)
    fresh = mint_session_jwt(survivor_email, chat.id)
    claims = jwt.decode(fresh, options={"verify_signature": False})
    with env.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE account_merges SET merged_at = to_timestamp(:at) WHERE merged_user_id = 'dup1'"),
            {"at": (claims["iat"] * 1_000_000 + (claims["iat_us"] - claims["iat"] * 1_000_000) // 2) / 1_000_000},
        )
    legacy = jwt.encode(
        {key: value for key, value in claims.items() if key != "iat_us"}, get_signing_secret(), algorithm=ALGORITHM
    )

    user, reason = resolve_token_to_user(None, fresh)

    assert reason is None
    assert user["id"] == "analyst1"
    assert resolve_token_to_user(None, legacy) == (None, "invalid_token")


def test_the_mention_scan_marks_a_column_it_could_not_finish_in_time(env, monkeypatch):
    from src.accounts import moves

    with env.engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE slow_mentions (payload jsonb)"))
        conn.execute(
            sa.text(
                "INSERT INTO slow_mentions SELECT jsonb_build_object('n', g, 'pad', repeat('x', 200)) "
                "FROM generate_series(1, 300000) g"
            )
        )
    monkeypatch.setattr(moves, "SCAN_COLUMN_TIMEOUT_MS", 1)

    with env.engine.connect() as conn:
        found = moves.scan_unhandled_json(conn, ["dup1"], [("slow_mentions", "payload")], set())

    assert found == {"slow_mentions.payload": moves.NOT_SCANNED}


def _agent_pat(env) -> str:
    from app.auth.jwt import create_access_token

    _agent("dup1", **{mode: "selected" for mode in ("plugins_mode", "connections_mode", "tables_mode", "memory_mode")})
    session = create_access_token("dup1", DUPLICATE)
    minted = env.client.post(
        "/api/v1/agents/agent-dup/tokens", json={"name": "ci"}, headers={"Authorization": f"Bearer {session}"}
    )
    assert minted.status_code in (200, 201), minted.text
    return minted.json()["token"]


def _merged_agent_pat(env) -> str:
    token = _agent_pat(env)
    assert _api_merge(env).status_code == 200
    return token


def _resolve_on_agent_surface(token: str):
    from starlette.requests import Request

    from app.auth.pat_resolver import resolve_token_to_user

    path = "/api/v1/agents/agent-dup/runs"
    request = Request({"type": "http", "method": "GET", "path": path, "headers": [], "query_string": b""})
    return resolve_token_to_user(None, token, request)


def test_agent_pat_of_a_moved_agent_authenticates_as_survivor(env):
    token = _merged_agent_pat(env)

    user, reason = _resolve_on_agent_surface(token)

    assert reason is None
    assert (user["id"], user["pat_kind"]) == ("analyst1", "agent_pat")


@pytest.mark.parametrize(
    "left_behind",
    [
        "UPDATE personal_access_tokens SET user_id = 'dup1' WHERE agent_id = 'agent-dup'",
        "UPDATE agents SET owner_user_id = 'dup1' WHERE id = 'agent-dup'",
    ],
    ids=["token-row", "agent"],
)
def test_agent_pat_left_with_the_merged_account_stays_refused(env, left_behind):
    token = _merged_agent_pat(env)
    with env.engine.begin() as conn:
        conn.execute(sa.text(left_behind))

    assert _resolve_on_agent_surface(token) == (None, "deactivated")


def test_agent_pat_of_a_deactivated_unmerged_account_stays_refused(env):
    from src.repositories import users_repo

    token = _agent_pat(env)
    users_repo().update("dup1", active=False)

    assert _resolve_on_agent_surface(token) == (None, "deactivated")


def _mcp_oauth_token(**claims) -> str:
    import time
    import uuid
    from datetime import timedelta

    from app.auth.jwt import create_access_token
    from src.repositories import oauth_clients_repo

    token = create_access_token(
        "dup1",
        DUPLICATE,
        expires_delta=timedelta(hours=1),
        token_id=uuid.uuid4().hex,
        typ="session",
        extra_claims={"scope": "mcp-oauth", **claims},
    )
    oauth_clients_repo().save_access_token(
        token=token, client_id="test-connector", scopes=[], expires_at=int(time.time()) + 3600, subject="dup1"
    )
    return token


def test_mcp_oauth_token_of_merged_account_authenticates_as_survivor(env):
    token = _mcp_oauth_token()
    assert _api_merge(env).status_code == 200

    me = env.client.get("/api/me", headers={"Authorization": f"Bearer {token}"})

    assert me.status_code == 200, me.text
    assert me.json()["account_id"] == "analyst1"


def test_mcp_oauth_token_whose_row_stayed_with_the_merged_account_stays_refused(env):
    from app.auth.jwt import create_access_token

    token = _mcp_oauth_token()
    browser_session = create_access_token("dup1", DUPLICATE)
    assert _api_merge(env).status_code == 200
    with env.engine.begin() as conn:
        conn.execute(sa.text("UPDATE oauth_access_tokens SET subject = 'dup1'"))

    for credential in (token, browser_session):
        assert env.client.get("/api/me", headers={"Authorization": f"Bearer {credential}"}).status_code == 401


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _streamable_accepts(token: str) -> bool:
    import asyncio

    from app.auth.mcp_oauth import AgnesMCPOAuthProvider

    return asyncio.run(AgnesMCPOAuthProvider().load_access_token(token)) is not None


@pytest.mark.parametrize("ended", ["revoked_at = now()", "expires_at = 1"], ids=["revoked", "expired"])
def test_ended_mcp_oauth_token_of_merged_account_stays_refused(env, ended):
    token = _mcp_oauth_token()
    with env.engine.begin() as conn:
        conn.execute(sa.text(f"UPDATE oauth_access_tokens SET {ended}"))
    assert _api_merge(env).status_code == 200

    assert env.client.get("/api/me", headers=_bearer(token)).status_code == 401
    assert not _streamable_accepts(token)


def test_merge_does_not_bring_back_mcp_tokens_an_earlier_session_revocation_ended(env, monkeypatch):
    from datetime import datetime, timedelta

    class _HalfAnHourAgo(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) - timedelta(minutes=30)

    with monkeypatch.context() as clock:
        clock.setattr("app.auth.jwt.datetime", _HalfAnHourAgo)
        stale = _mcp_oauth_token()
    with env.engine.begin() as conn:
        conn.execute(sa.text("UPDATE oauth_access_tokens SET created_at = created_at - interval '30 minutes'"))
    assert env.client.post("/api/admin/users/dup1/revoke-sessions", headers=env.admin).status_code == 200
    with env.engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE users SET session_revoked_before = session_revoked_before - interval '10 minutes' "
                "WHERE id = 'dup1'"
            )
        )
    fresh = _mcp_oauth_token()
    assert env.client.get("/api/me", headers=_bearer(stale)).status_code == 401

    merged = _api_merge(env)

    assert merged.status_code == 200, merged.text
    assert merged.json()["oauth_tokens_revoked"] == 1
    assert env.client.get("/api/me", headers=_bearer(stale)).status_code == 401
    assert not _streamable_accepts(stale)
    me = env.client.get("/api/me", headers=_bearer(fresh))
    assert me.status_code == 200, me.text
    assert me.json()["account_id"] == "analyst1"
    assert _streamable_accepts(fresh)


def test_merging_an_already_deactivated_duplicate_does_not_bring_back_its_credentials(env):
    import asyncio
    import time

    from app.auth.mcp_oauth import AgnesMCPOAuthProvider
    from src.repositories import oauth_clients_repo

    pat = _mint_pat(env, "dup1", DUPLICATE)["Authorization"].removeprefix("Bearer ")
    agent_token = _agent_pat(env)
    mcp_token = _mcp_oauth_token()
    oauth_clients_repo().save_refresh_token(
        token="refresh-1",
        client_id="test-connector",
        scopes=["mcp"],
        subject="dup1",
        expires_at=int(time.time()) + 3600,
    )
    assert env.client.post("/api/users/dup1/deactivate", headers=env.admin).status_code == 200

    merged = _api_merge(env)

    assert merged.status_code == 200, merged.text
    assert merged.json()["deactivated_credentials_revoked"] == {
        "personal_access_tokens": 2,
        "oauth_access_tokens": 1,
        "oauth_refresh_tokens": 1,
    }
    for token in (pat, mcp_token):
        assert env.client.get("/api/me", headers=_bearer(token)).status_code == 401
        assert not _streamable_accepts(token)
    assert _resolve_on_agent_surface(agent_token)[0] is None
    assert not _streamable_accepts(agent_token)
    connector = SimpleNamespace(client_id="test-connector")
    assert asyncio.run(AgnesMCPOAuthProvider().load_refresh_token(connector, "refresh-1")) is None


def test_merging_an_already_deactivated_duplicate_releases_its_phone_numbers_and_pauses_what_it_ran(env):
    from datetime import UTC, datetime, timedelta

    from src.repositories import agent_pauses_repo, agents_repo, user_phone_numbers_repo, user_phone_pins_repo
    from src.voice.enrolment import code_hash, verify_enrolment

    _agent("dup1")
    default = agents_repo().get_or_create_default("dup1")["id"]
    with env.engine.begin() as conn:
        for sql in (
            "INSERT INTO user_phone_numbers (id, user_id, e164, verified_at) VALUES ('ph1', 'dup1', '+15550100', now())",
            "INSERT INTO user_phone_pins (user_id, pin_hash) VALUES ('dup1', 'h')",
            "INSERT INTO phone_enrolment_challenges (id, user_id, e164, code_hash, expires_at) "
            "VALUES ('ch1', 'dup1', '+15550101', 'h', now() + interval '10 minutes')",
            "INSERT INTO agent_schedules (id, agent_id, name, schedule, prompt) "
            "VALUES ('sch1', 'agent-dup', 'daily', '0 9 * * *', 'p')",
            "INSERT INTO artifacts (id, share_id, owner_user_id, title, head_version) "
            "VALUES ('wf1', 'wf1', 'dup1', 'w', 1)",
            "INSERT INTO workflows (artifact_id, owner_user_id) VALUES ('wf1', 'dup1')",
            "INSERT INTO agent_schedules (id, agent_id, name, schedule, prompt) "
            "VALUES ('sch-default', :default, 'daily', '0 9 * * *', 'p')",
            "INSERT INTO agent_triggers (id, agent_id, name, verifier, secret_enc, prompt_template, created_by) "
            "VALUES ('trg-default', :default, 'inbound', 'agnes', decode('00', 'hex'), 'p', 'dup1')",
        ):
            conn.execute(sa.text(sql), {"default": default})
    assert env.client.post("/api/users/dup1/deactivate", headers=env.admin).status_code == 200
    phones = user_phone_numbers_repo()

    preview = _api_merge(env, dry_run=True)

    assert preview.status_code == 200, preview.text
    assert preview.json()["phone_numbers_released"] == 1
    assert phones.number_owner("+15550100") == "dup1"

    merged = _api_merge(env)

    assert merged.status_code == 200, merged.text
    body = merged.json()
    assert body["deactivated_credentials_revoked"] == {"user_phone_pins": 1, "phone_enrolment_challenges": 1}
    assert (body["phone_numbers_released"], body["agents_paused"], body["workflows_paused"]) == (1, 1, 1)
    assert body["default_agent_disabled"] == {
        "agent_schedules": 1,
        "agent_triggers": 1,
        "agent_trigger_secrets_revoked": 1,
    }
    assert "user_phone_numbers.user_id" not in body["kept_by_policy"] | body["moved"]
    assert {"user_phone_pins.user_id", "phone_enrolment_challenges.user_id"} <= set(body["kept_by_policy"])
    assert phones.number_owner("+15550100") is None
    assert phones.lookup_active_user("+15550100") is None
    assert phones.get_challenge("ch1", "analyst1") is None
    assert user_phone_pins_repo().get("analyst1") is None
    assert user_phone_pins_repo().get("dup1")["locked_at"] is not None
    assert _scalar(env, "SELECT expires_at <= now() FROM phone_enrolment_challenges WHERE id = 'ch1'") is True
    assert agents_repo().get_by_id("agent-dup")["owner_user_id"] == "analyst1"
    assert agent_pauses_repo().is_paused("agent-dup")
    assert _scalar(env, "SELECT agent_id FROM agent_schedules WHERE id = 'sch1'") == "agent-dup"
    assert _scalar(env, "SELECT owner_user_id || ':' || paused_reason FROM workflows WHERE artifact_id = 'wf1'") == (
        "analyst1:ownership_transfer"
    )
    assert agents_repo().get_by_id(default)["owner_user_id"] == "analyst1"
    assert not agent_pauses_repo().is_paused(default)
    assert _scalar(env, "SELECT bool_or(enabled) FROM agent_schedules WHERE agent_id = :a", a=default) is False
    assert _scalar(env, "SELECT bool_or(enabled) FROM agent_triggers WHERE agent_id = :a", a=default) is False
    phones.create_challenge(
        challenge_id="ch2",
        user_id="analyst1",
        e164="+15550100",
        code_hash=code_hash("ch2", "123456"),
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    assert verify_enrolment({"id": "analyst1"}, "ch2", "123456")["e164"] == "+15550100"
    assert phones.lookup_active_user("+15550100") == "analyst1"


def _join_admin_group(user_id: str) -> str:
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories import user_group_members_repo, user_groups_repo

    group = next(group for group in user_groups_repo().list_all() if group["name"] == SYSTEM_ADMIN_GROUP)
    user_group_members_repo().add_member(user_id, group["id"], source="admin")
    return str(group["id"])


def _own_group(env, owner_id: str, name: str) -> str:
    from src.repositories import owned_groups_repo

    with env.engine.begin() as conn:
        return str(owned_groups_repo().create(conn, name, None, owner_id, DUPLICATE)["id"])


def _binding(email: str) -> str:
    return json.dumps({"bindings": {"approver": {"person": email}}})


@pytest.mark.parametrize("keep_email", ["survivor", "merged"])
def test_merging_an_already_deactivated_duplicate_keeps_its_groups_and_grants(env, keep_email):
    from app.auth.access import is_user_admin
    from app.chat.persistence import ChatRepository

    final = ORIGINAL if keep_email == "survivor" else DUPLICATE
    env.client.app.state.chat_repo = ChatRepository(None)
    admin_group = _join_admin_group("dup1")
    owned_group = _own_group(env, "dup1", "Team of the duplicate")
    _agent("admin1")
    with env.engine.begin() as conn:
        for artifact_id, owner in (("wf-foreign", "admin1"), ("wf-own", "dup1")):
            conn.execute(
                sa.text(
                    "INSERT INTO artifacts (id, share_id, owner_user_id, title, head_version) "
                    "VALUES (:a, :a, :o, 't', 1)"
                ),
                {"a": artifact_id, "o": owner},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO artifact_versions (artifact_id, number, state, title, source_type, html_key, "
                    "author_user_id) VALUES (:a, 1, 'live', 't', 'html', :key, :o)"
                ),
                {"a": artifact_id, "o": owner, "key": f"artifacts/{artifact_id}/v1/index.html"},
            )
    with env.engine.begin() as conn:
        conn.execute(sa.text("SET LOCAL session_replication_role = replica"))
        for sql, params in (
            (
                "INSERT INTO workflow_approvals (id, root_run_id, invocation_id, policy, payload_hash, "
                "evidence_digest, policy_digest, authority_epoch, assignee_user_id, expires_at) "
                "VALUES ('ap1', 'r1', 'i1', 'person', 'h', 'd', 'pd', 0, 'dup1', now() + interval '1 day')",
                {},
            ),
            (
                "INSERT INTO workflow_human_tasks (id, root_run_id, run_id, step_run_id, step_name, assignee_user_id, "
                "authority_epoch, task, output_schema, schema_digest, expires_at) VALUES ('task1', 'r1', 'r1', 's1', "
                "'ask', 'dup1', 0, 't', CAST('{}' AS jsonb), 'sd', now() + interval '1 day')",
                {},
            ),
            (
                "INSERT INTO workflow_human_tasks (id, root_run_id, run_id, step_run_id, step_name, assignee_user_id, "
                "authority_epoch, task, output_schema, schema_digest, expires_at, escalated_to_user_id, "
                "escalation_mode) VALUES ('task2', 'r1', 'r1', 's2', 'ask', 'admin1', 0, 't', CAST('{}' AS jsonb), "
                "'sd', now() + interval '1 day', 'dup1', 'hand_over')",
                {},
            ),
            (
                "INSERT INTO spending_mandates (id, wallet_id, funding_user_id, agent_id, task, amount_atomic, "
                "expires_at) VALUES ('md1', 'w1', 'dup1', 'agent-dup', 't', 1, now() + interval '1 day')",
                {},
            ),
            ("INSERT INTO issue_participants (issue_id, user_id) VALUES ('iss1', 'dup1')", {}),
            (
                "INSERT INTO agent_exchange_policies (owner_user_id, agent_id, allowed_emails) "
                "VALUES ('admin1', 'agent-dup', CAST(:emails AS jsonb))",
                {"emails": json.dumps([DUPLICATE])},
            ),
            (
                "INSERT INTO source_connections (id, name, source_type, config) VALUES ('sc1', 'sc1', 'keboola', :c)",
                {"c": json.dumps({"user_email": DUPLICATE})},
            ),
            (
                "INSERT INTO workflows (artifact_id, owner_user_id) VALUES ('wf-foreign', 'admin1'), "
                "('wf-own', 'dup1')",
                {},
            ),
            (
                "INSERT INTO workflow_versions (artifact_id, version_number, definition, digest, schema_version) "
                "VALUES ('wf-foreign', 1, CAST(:d AS jsonb), :g, 1), ('wf-own', 1, CAST(:d AS jsonb), :g, 1)",
                {"d": _binding(DUPLICATE), "g": "sha256:" + "0" * 64},
            ),
            (
                "INSERT INTO artifact_ownership_transfers (id, artifact_id, from_user_id, to_user_id) "
                "VALUES ('offer1', 'a2', 'admin1', 'dup1')",
                {},
            ),
        ):
            conn.execute(sa.text(sql), params)
    with env.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, owner_user_id, title, head_version) "
                "VALUES ('a2', 'a2', 'admin1', 't', 1)"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO artifact_user_grants (artifact_id, user_id, level, assigned_by) "
                "VALUES ('a2', 'dup1', 'read', 'admin1')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO artifact_access_ends (artifact_id, target_kind, target_id, ends_at, schedule_id, set_by) "
                "VALUES ('a2', 'user', 'dup1', now() + interval '7 days', gen_random_uuid(), 'admin1')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO source_user_credentials (connection_key, user_id, access_token_enc, subject, display_key) "
                "VALUES ('conn1', 'dup1', decode('00', 'hex'), 's', 'd')"
            )
        )
    assert env.client.post("/api/users/dup1/deactivate", headers=env.admin).status_code == 200
    with env.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_ownership_transfers (id, artifact_id, from_user_id, to_user_id) "
                "VALUES ('offer2', 'wf-own', 'dup1', 'admin1')"
            )
        )

    merged = _api_merge(env, keep_email=keep_email)

    assert merged.status_code == 200, merged.text
    kept = {
        f"group Admin ({admin_group}) (privileged)",
        "artifact a2 (read)",
        "source connection credential conn1",
        "workflow approval ap1",
        "workflow task task1",
        "workflow task task2 (escalated to it)",
        "spending mandate md1 (funding)",
        "issue iss1",
        "agent exchange allow-list of admin1",
        "workflow person binding wf-foreign",
        "source connection owner sc1",
        "artifact ownership offer offer2 (cancelled)",
        f"owned group Team of the duplicate ({owned_group})",
    }
    access_kept = set(merged.json()["access_kept"])
    assert kept <= access_kept
    assert not {"workflow person binding wf-own", "artifact ownership offer offer1 (cancelled)"} & access_kept
    assert merged.json()["groups_brought"] == {}
    assert merged.json()["owned_groups_brought"] == {}
    assert _scalar(env, "SELECT owner_id FROM user_groups WHERE id = :g", g=owned_group) == "dup1"
    assert not is_user_admin("analyst1")
    assert _scalar(env, "SELECT count(*) FROM artifact_user_grants WHERE user_id = 'analyst1'") == 0
    assert _scalar(env, "SELECT target_id FROM artifact_access_ends WHERE artifact_id = 'a2'") == "dup1"
    assert _scalar(env, "SELECT user_id FROM source_user_credentials WHERE connection_key = 'conn1'") == "dup1"
    assert _scalar(env, "SELECT assignee_user_id FROM workflow_approvals WHERE id = 'ap1'") == "dup1"
    assert _scalar(env, "SELECT assignee_user_id FROM workflow_human_tasks WHERE id = 'task1'") == "dup1"
    assert _scalar(env, "SELECT escalated_to_user_id FROM workflow_human_tasks WHERE id = 'task2'") == "dup1"
    assert _scalar(env, "SELECT funding_user_id FROM spending_mandates WHERE id = 'md1'") == "dup1"
    assert _scalar(env, "SELECT user_id FROM issue_participants WHERE issue_id = 'iss1'") == "dup1"
    assert _scalar(env, "SELECT allowed_emails FROM agent_exchange_policies WHERE owner_user_id = 'admin1'") == [
        TOMBSTONE
    ]
    assert json.loads(_scalar(env, "SELECT config FROM source_connections WHERE id = 'sc1'")) == {
        "user_email": TOMBSTONE
    }
    person = "SELECT definition->'bindings'->'approver'->>'person' FROM workflow_versions WHERE artifact_id = :a"
    assert _scalar(env, person, a="wf-foreign") == TOMBSTONE
    assert _scalar(env, person, a="wf-own") == final
    assert _scalar(env, "SELECT owner_user_id FROM workflows WHERE artifact_id = 'wf-own'") == "analyst1"
    offers = "SELECT string_agg(id || ':' || status || ':' || close_reason, ',' ORDER BY id) "
    offers += "FROM artifact_ownership_transfers"
    assert _scalar(env, offers) == "offer1:cancelled:deactivated,offer2:cancelled:account_merged"
    closed = "SELECT string_agg(params->>'transfer_id' || ':' || (params->>'close_reason'), ',' "
    closed += "ORDER BY params->>'transfer_id') FROM audit_log WHERE action = 'artifact.ownership.offer_close'"
    assert _scalar(env, closed) == "offer1:deactivated,offer2:account_merged"


def test_merge_moves_a_time_limited_artifact_share_with_its_end(env):
    with env.engine.begin() as conn:
        for artifact_id, grants, ends in (
            ("a3", ("dup1",), (("dup1", "7 days"),)),
            ("a4", ("dup1", "analyst1"), (("dup1", "7 days"),)),
            ("a5", ("dup1",), (("dup1", "7 days"), ("analyst1", "30 days"))),
        ):
            conn.execute(
                sa.text(
                    "INSERT INTO artifacts (id, share_id, owner_user_id, title, head_version) "
                    "VALUES (:a, :a, 'admin1', 't', 1)"
                ),
                {"a": artifact_id},
            )
            for user_id in grants:
                conn.execute(
                    sa.text(
                        "INSERT INTO artifact_user_grants (artifact_id, user_id, level, assigned_by) "
                        "VALUES (:a, :u, 'read', 'admin1')"
                    ),
                    {"a": artifact_id, "u": user_id},
                )
            for user_id, after in ends:
                conn.execute(
                    sa.text(
                        "INSERT INTO artifact_access_ends (artifact_id, target_kind, target_id, ends_at, schedule_id, "
                        "set_by) VALUES (:a, 'user', :u, now() + CAST(:after AS interval), gen_random_uuid(), 'admin1')"
                    ),
                    {"a": artifact_id, "u": user_id, "after": after},
                )
    ends = "SELECT string_agg(target_id || ':' || ends_at, ',' ORDER BY target_id) FROM artifact_access_ends "
    ends += "WHERE artifact_id = :a"
    duplicate_end = _scalar(env, "SELECT ends_at FROM artifact_access_ends WHERE artifact_id = 'a3'")
    held_end = _scalar(env, ends, a="a4")

    _merge()

    assert _scalar(env, "SELECT user_id FROM artifact_user_grants WHERE artifact_id = 'a3'") == "analyst1"
    assert _scalar(env, "SELECT target_id FROM artifact_access_ends WHERE artifact_id = 'a3'") == "analyst1"
    assert _scalar(env, "SELECT ends_at FROM artifact_access_ends WHERE artifact_id = 'a3'") == duplicate_end
    assert _scalar(env, ends, a="a4") == held_end
    assert _scalar(env, "SELECT target_id FROM artifact_access_ends WHERE artifact_id = 'a4'") == "dup1"
    assert _scalar(env, "SELECT count(*) FROM artifact_access_ends WHERE artifact_id = 'a5'") == 1
    assert _scalar(env, "SELECT target_id FROM artifact_access_ends WHERE artifact_id = 'a5'") == "analyst1"
    assert _scalar(env, "SELECT ends_at < now() + interval '8 days' FROM artifact_access_ends WHERE artifact_id = 'a5'")


def test_merge_keeps_one_reaction_per_comment_and_drops_reactions_to_ones_own_comment(env):
    from src.repositories.artifact_comments_pg import ArtifactCommentsPgRepository

    _seed_artifact(env, "admin1")
    comments = ArtifactCommentsPgRepository(env.engine)
    own, both, only_duplicate = (
        comments.create_thread(artifact_id="a1", version_number=1, selector=None, body=body, author_user_id=author)[
            "id"
        ]
        for body, author in (("own", "analyst1"), ("both", "admin1"), ("alone", "admin1"))
    )
    for thread_id, user_id, reaction in (
        (own, "dup1", "up"),
        (both, "dup1", "down"),
        (both, "analyst1", "heart"),
        (only_duplicate, "dup1", "up"),
    ):
        comments.set_reaction(thread_id=thread_id, target_id=thread_id, user_id=user_id, reaction=reaction)

    _merge()

    rows = "SELECT string_agg(user_id || ':' || reaction, ',' ORDER BY user_id) FROM artifact_comment_reactions "
    rows += "WHERE target_id = :t"
    assert _scalar(env, rows, t=own) is None
    assert _scalar(env, rows, t=both) == "analyst1:heart"
    assert _scalar(env, rows, t=only_duplicate) == "analyst1:up"
    assert _scalar(env, "SELECT count(*) FROM artifact_comment_reactions WHERE user_id = 'dup1'") == 0


def test_merge_moves_email_client_identities_to_the_final_address(env):
    with env.engine.begin() as conn:
        for identity_id, kind in (("ci-email", "email"), ("ci-other", "machine")):
            conn.execute(
                sa.text(
                    "INSERT INTO client_identities (id, kind, value, first_seen_at, last_seen_at) "
                    "VALUES (:id, :kind, :value, now(), now())"
                ),
                {"id": identity_id, "kind": kind, "value": DUPLICATE},
            )

    _merge(keep_email="survivor")

    values = "SELECT value FROM client_identities WHERE id = :id"
    assert _scalar(env, values, id="ci-email") == ORIGINAL
    assert _scalar(env, values, id="ci-other") == DUPLICATE


def test_merge_moves_notices_about_the_duplicate_without_duplicating_open_ones(env):
    with env.engine.begin() as conn:
        for notice_id, user_id, key, resolved in (
            ("n-screen", "dup1", "memory_screen:dup10:dup1", False),
            ("n-open-dup", "dup1", "open:dup1", False),
            ("n-open-own", "analyst1", "open:analyst1", False),
            ("n-closed-dup", "dup1", "closed:dup1", False),
            ("n-closed-own", "analyst1", "closed:analyst1", True),
        ):
            conn.execute(
                sa.text(
                    "INSERT INTO notifications (id, user_id, kind, title, target_type, target_id, event_key, "
                    "resolved_at) VALUES (:id, :u, 'k', 't', 'user', :u, :key, "
                    "CASE WHEN :resolved THEN now() END)"
                ),
                {"id": notice_id, "u": user_id, "key": key, "resolved": resolved},
            )

    _merge()

    notice = "SELECT user_id || '|' || target_id || '|' || event_key || '|' || (resolved_at IS NULL) "
    notice += "FROM notifications WHERE id = :id"
    assert _scalar(env, notice, id="n-screen") == "analyst1|analyst1|memory_screen:dup10:analyst1|true"
    assert _scalar(env, notice, id="n-open-dup") == "analyst1|dup1|open:dup1|false"
    assert _scalar(env, notice, id="n-open-own") == "analyst1|analyst1|open:analyst1|true"
    assert _scalar(env, notice, id="n-closed-dup") == "dup1|analyst1|closed:analyst1|true"
    assert _scalar(env, notice, id="n-closed-own") == "analyst1|analyst1|closed:analyst1|false"


def test_merge_flags_the_groups_the_duplicate_brings_and_hands_over_the_ones_it_owns(env):
    admin_group = _join_admin_group("dup1")
    owned_group = _own_group(env, "dup1", "Team of the duplicate")

    preview = _api_merge(env, dry_run=True)

    assert preview.status_code == 200, preview.text
    assert preview.json()["groups_brought"] == {admin_group: {"name": "Admin", "privileged": True}}
    assert preview.json()["owned_groups_brought"] == {owned_group: "Team of the duplicate"}
    assert preview.json()["access_kept"] == []
    assert _api_merge(env).json()["owned_groups_brought"] == {owned_group: "Team of the duplicate"}
    assert _scalar(env, "SELECT owner_id FROM user_groups WHERE id = :g", g=owned_group) == "analyst1"


def test_merge_whose_files_step_fails_after_the_commit_is_still_audited(env):
    with env.engine.begin() as conn:
        conn.execute(
            sa.text(
                "CREATE FUNCTION merge_test_refuse_files() RETURNS trigger LANGUAGE plpgsql AS "
                "$$ BEGIN RAISE EXCEPTION 'files step failed'; END $$"
            )
        )
        conn.execute(
            sa.text(
                "CREATE TRIGGER merge_test_refuse_files BEFORE UPDATE ON account_merges "
                "FOR EACH ROW EXECUTE FUNCTION merge_test_refuse_files()"
            )
        )

    merged = _api_merge(env)

    assert merged.status_code == 200, merged.text
    assert merged.json()["files_status"] == "partial"
    assert merged.json()["files"]["merge_record"].startswith("error:")
    assert _account("dup1") == (TOMBSTONE, False)
    assert _scalar(env, "SELECT count(*) FROM audit_log WHERE action = 'user.merge'") == 1


def test_streamable_mcp_caller_after_a_merge_is_the_survivor(env, monkeypatch):
    import asyncio

    import app.api.mcp_streamable as streamable
    from app.auth.mcp_oauth import AgnesMCPOAuthProvider
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    pat = _mint_pat(env, "dup1", DUPLICATE)["Authorization"].removeprefix("Bearer ")
    _agent("dup1")
    chat = chat_session_repo().create_session(user_email=DUPLICATE, surface=Surface.WEB, agent_id="agent-dup")
    engine_token = _mcp_oauth_token(chat_session_id=chat.id)
    _merge()
    provider = AgnesMCPOAuthProvider()

    pat_access = asyncio.run(provider.load_access_token(pat))
    monkeypatch.setattr(streamable, "get_access_token", lambda: pat_access)
    assert streamable._current_caller_id() == "analyst1"

    engine_access = asyncio.run(provider.load_access_token(engine_token))
    monkeypatch.setattr(streamable, "get_access_token", lambda: engine_access)
    assert streamable._current_caller_id() == "analyst1"
    assert streamable._current_caller_agent_id() == "agent-dup"


def test_replayed_merge_through_the_api_revokes_and_stops_nothing_again(env, monkeypatch):
    import app.api.users as users_api

    stopped = []
    original = users_api.stop_user_sessions

    async def counting(request, conn, user_id, *args, **kwargs):
        stopped.append(user_id)
        return await original(request, conn, user_id, *args, **kwargs)

    monkeypatch.setattr(users_api, "stop_user_sessions", counting)
    first = _api_merge(env, keep_email="merged")
    assert first.status_code == 200, first.text
    assert sorted(stopped) == ["analyst1", "dup1"]
    revoked = _scalar(env, "SELECT session_revoked_before FROM users WHERE id = 'dup1'")
    survivor_revoked = _scalar(env, "SELECT session_revoked_before FROM users WHERE id = 'analyst1'")
    stopped.clear()

    replay = _api_merge(env, keep_email="merged")

    assert replay.status_code == 200, replay.text
    assert replay.json()["replay"] is True
    assert _scalar(env, "SELECT count(*) FROM audit_log WHERE action = 'user.merge'") == 2
    assert stopped == []
    assert _scalar(env, "SELECT session_revoked_before FROM users WHERE id = 'dup1'") == revoked
    assert _scalar(env, "SELECT session_revoked_before FROM users WHERE id = 'analyst1'") == survivor_revoked


def _assistant(env, user_id: str, email: str, about: str) -> tuple[str, str]:
    from app.chat.types import Surface
    from src.repositories import agent_conversation_repo, agents_repo, chat_session_repo, personal_agents_repo

    default = agents_repo().get_or_create_default(user_id)["id"]
    with env.engine.begin() as conn:
        personal_agents_repo().insert(conn, user_id, default)
    personal_agents_repo().set_about(user_id, about)
    agent_conversation_repo().ensure_main(user_email=email, agent_id=default)
    plain = chat_session_repo().create_session(user_email=email, surface=Surface.WEB, agent_id=default)
    return default, plain.id


def _chief_of_staff_on(monkeypatch) -> None:
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name == "chief_of_staff" else real(name))


def test_merge_folds_the_duplicates_assistant_into_the_survivors_and_a_dry_run_only_counts(env, monkeypatch):
    import app.api.users as users_api
    from src.repositories import agent_schedules_repo, agents_repo, personal_agents_repo, standing_instructions_repo

    async def stopped(*args, **kwargs):
        return None

    monkeypatch.setattr(users_api, "stop_user_sessions", stopped)
    _chief_of_staff_on(monkeypatch)
    kept, _ = _assistant(env, "analyst1", ORIGINAL, "I run analytics.")
    gone, chat = _assistant(env, "dup1", DUPLICATE, "I like short answers.")
    agent_schedules_repo().create(id="s-dup", agent_id=gone, name="Brief", schedule="daily 08:00", prompt="Brief me.")
    with env.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO agent_webhooks (id, agent_id, owner_user_id, url, secret) "
                "VALUES ('wh-dup', :gone, 'dup1', 'https://hooks.example.com/x', 'whsec')"
            ),
            {"gone": gone},
        )

    preview = _api_merge(env, dry_run=True)

    assert preview.status_code == 200, preview.text
    counted = preview.json()["assistant_merged"]
    assert (counted.get("conversations"), counted.get("agent_schedules"), counted.get("binding_dropped")) == (2, 1, 1)
    assert (preview.json()["assistant_kept"], preview.json()["assistants_retired"]) == (kept, [gone])
    assert personal_agents_repo().get("dup1")["agent_id"] == gone
    assert agents_repo().get_by_id(gone)["deleted_at"] is None
    assert _scalar(env, "SELECT agent_id FROM agent_schedules WHERE id = 's-dup'") == gone

    merged = _api_merge(env)

    assert merged.status_code == 200, merged.text
    assistant = merged.json()["assistant_merged"]
    assert (assistant["about_kept_as_instruction"], assistant["agent_webhooks_disabled"], assistant["retired"]) == (
        1,
        1,
        1,
    )
    assert personal_agents_repo().get("dup1") is None
    binding = personal_agents_repo().get("analyst1")
    assert (binding["agent_id"], binding["merged_agent_id"], binding["about"]) == (kept, gone, "I run analytics.")
    assert agents_repo().get_by_id(gone)["deleted_at"] is not None
    assert _scalar(env, "SELECT agent_id FROM agent_schedules WHERE id = 's-dup'") == kept
    assert _scalar(env, "SELECT agent_id || ':' || user_email FROM chat_sessions WHERE id = :id", id=chat) == (
        f"{kept}:{ORIGINAL}"
    )
    mains = "SELECT count(*) FROM chat_sessions WHERE agent_id = :kept AND agent_thread = 'main'"
    assert _scalar(env, mains, kept=kept) == 1
    instructions = standing_instructions_repo().list_active(kept, "analyst1")
    assert [row["text"] for row in instructions] == ["I like short answers."]
    audited = _scalar(
        env, "SELECT params FROM audit_log WHERE action = 'user.merge' ORDER BY timestamp DESC, id DESC LIMIT 1"
    )
    params = audited if isinstance(audited, dict) else json.loads(audited)
    assert params["assistant_merged"]["binding_dropped"] == 1


def test_merge_moves_the_duplicates_assistant_whole_when_the_survivor_has_none(env):
    from src.repositories import agents_repo, personal_agents_repo

    gone, chat = _assistant(env, "dup1", DUPLICATE, "I like short answers.")

    report = _merge(keep_email="survivor")

    assert report.assistant_merged == {}
    binding = personal_agents_repo().get("analyst1")
    assert (binding["agent_id"], binding["about"]) == (gone, "I like short answers.")
    assert agents_repo().get_by_id(gone)["owner_user_id"] == "analyst1"
    assert agents_repo().get_by_id(gone)["deleted_at"] is None
    assert _scalar(env, "SELECT agent_id FROM chat_sessions WHERE id = :id", id=chat) == gone


def _legacy_assistant(env, user_id: str, slug: str) -> str:
    from src.repositories import agents_repo, personal_agents_repo

    agent_id = f"cos-{user_id}"
    agents_repo().create(
        id=agent_id, owner_user_id=user_id, name="Chief of Staff", slug=slug, system_prompt="", status="ready"
    )
    with env.engine.begin() as conn:
        personal_agents_repo().rebind(conn, user_id, agent_id)
    return agent_id


def test_merge_folds_a_separate_chief_of_staff_of_either_account_and_its_links_keep_resolving(env, monkeypatch):
    from src.repositories import agent_schedules_repo, agents_repo, personal_agents_repo

    _chief_of_staff_on(monkeypatch)
    kept, _ = _assistant(env, "analyst1", ORIGINAL, "I run analytics.")
    gone, _ = _assistant(env, "dup1", DUPLICATE, "I like short answers.")
    survivor_legacy = _legacy_assistant(env, "analyst1", "chief-of-staff")
    merged_legacy = _legacy_assistant(env, "dup1", "chief-of-staff-dup")
    agent_schedules_repo().create(
        id="s-old", agent_id=survivor_legacy, name="Brief", schedule="daily 08:00", prompt="Brief me."
    )
    agent_schedules_repo().create(
        id="s-dup", agent_id=merged_legacy, name="Brief", schedule="daily 09:00", prompt="Brief me too."
    )

    preview = _merge(keep_email="survivor", dry_run=True)

    assert (preview.assistant_kept, preview.assistants_retired) == (kept, [survivor_legacy, merged_legacy, gone])
    assert personal_agents_repo().get("analyst1")["agent_id"] == survivor_legacy

    report = _merge(keep_email="survivor")

    assert (report.assistant_kept, report.assistants_retired) == (kept, [survivor_legacy, merged_legacy, gone])
    assert report.assistant_merged["retired"] == 3
    binding = personal_agents_repo().get("analyst1")
    assert (binding["agent_id"], binding["merged_agent_id"]) == (kept, survivor_legacy)
    assert personal_agents_repo().get("dup1") is None
    for retired in (survivor_legacy, merged_legacy, gone):
        assert agents_repo().get_by_id(retired)["deleted_at"] is not None
    moved = "SELECT string_agg(agent_id, ',' ORDER BY id) FROM agent_schedules WHERE id IN ('s-old', 's-dup')"
    assert _scalar(env, moved) == f"{kept},{kept}"
    for ref in (survivor_legacy, "chief-of-staff", gone):
        assert agents_repo().get_runnable_by_slug("analyst1", ref)["id"] == kept


def test_merging_a_deactivated_duplicate_turns_off_its_legacy_assistants_automation_before_the_fold(env, monkeypatch):
    import hashlib
    import hmac
    import time

    from cryptography.fernet import Fernet

    import app.api.agent_triggers as triggers_api
    import app.api.users as users_api
    from app.secrets_vault import decrypt_optional, encrypt_secret
    from src.repositories import agent_schedules_repo

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(triggers_api, "_inbound_enabled", lambda: True)

    async def stopped(*args, **kwargs):
        return None

    monkeypatch.setattr(users_api, "stop_user_sessions", stopped)
    _chief_of_staff_on(monkeypatch)
    kept, _ = _assistant(env, "analyst1", ORIGINAL, "I run analytics.")
    _assistant(env, "dup1", DUPLICATE, "I like short answers.")
    legacy = _legacy_assistant(env, "dup1", "chief-of-staff-dup")
    agent_schedules_repo().create(
        id="s-legacy", agent_id=legacy, name="Brief", schedule="daily 09:00", prompt="Brief me."
    )
    secret = "old-sender-secret"
    with env.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO agent_triggers (id, agent_id, name, verifier, secret_enc, prompt_template, created_by) "
                "VALUES ('trg-legacy', :legacy, 'inbound', 'agnes', :secret, 'p', 'dup1')"
            ),
            {"legacy": legacy, "secret": encrypt_secret(secret)},
        )
    assert env.client.post("/api/users/dup1/deactivate", headers=env.admin).status_code == 200

    merged = _api_merge(env, keep_email="survivor")

    assert merged.status_code == 200, merged.text
    body = merged.json()
    assert body["default_agent_disabled"] == {
        "agent_schedules": 1,
        "agent_triggers": 1,
        "agent_trigger_secrets_revoked": 1,
    }
    assert legacy in body["assistants_retired"]
    moved = "SELECT agent_id || ':' || enabled FROM {table} WHERE id = :id"
    assert _scalar(env, moved.format(table="agent_schedules"), id="s-legacy") == f"{kept}:false"
    assert _scalar(env, moved.format(table="agent_triggers"), id="trg-legacy") == f"{kept}:false"
    stored = _scalar(env, "SELECT secret_enc FROM agent_triggers WHERE id = 'trg-legacy'")
    assert decrypt_optional(stored) is None
    with env.engine.begin() as conn:
        conn.execute(sa.text("UPDATE agent_triggers SET enabled = TRUE WHERE id = 'trg-legacy'"))
    payload = json.dumps({"ticket": "T-1"}).encode()
    stamp = str(int(time.time()))
    signature = hmac.new(secret.encode(), stamp.encode() + b"." + payload, hashlib.sha256).hexdigest()
    fired = env.client.post(
        "/api/v1/triggers/trg-legacy/fire",
        content=payload,
        headers={
            "X-Agnes-Signature": f"sha256={signature}",
            "X-Agnes-Timestamp": stamp,
            "X-Agnes-Event": "ticket.created",
            "X-Agnes-Delivery": "d-1",
            "Content-Type": "application/json",
        },
    )
    assert fired.status_code == 401, fired.text


def test_merge_with_the_chief_of_staff_switch_off_leaves_both_assistants_as_before(env, monkeypatch):
    from app import switches
    from src.repositories import agents_repo, personal_agents_repo

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: False if name == "chief_of_staff" else real(name))
    kept, _ = _assistant(env, "analyst1", ORIGINAL, "I run analytics.")
    gone, chat = _assistant(env, "dup1", DUPLICATE, "I like short answers.")

    report = _merge(keep_email="survivor")

    assert (report.assistant_merged, report.assistant_kept, report.assistants_retired) == ({}, None, [])
    survivor = personal_agents_repo().get("analyst1")
    assert (survivor["agent_id"], survivor["merged_agent_id"], survivor["about"]) == (kept, None, "I run analytics.")
    assert personal_agents_repo().get("dup1")["agent_id"] == gone
    assert agents_repo().get_by_id(gone)["deleted_at"] is None
    assert _scalar(env, "SELECT agent_id FROM chat_sessions WHERE id = :id", id=chat) == gone

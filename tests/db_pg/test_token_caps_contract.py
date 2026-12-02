from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta


def _setup_token(cap: int) -> tuple[str, int]:
    from src.repositories import setup_tokens_repo

    token_id = str(uuid.uuid4())
    seen = setup_tokens_repo().create_unless_at_cap(
        id=token_id,
        user_id="analyst1",
        token_hash=uuid.uuid4().hex,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
        cap=cap,
    )
    return token_id, seen


def _device_token(name: str, cap: int, scopes: str = "telemetry") -> tuple[str, int | None]:
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    replaced = access_token_repo().create_replacing_device_token(
        id=token_id,
        user_id="analyst1",
        name=name,
        token_hash=uuid.uuid4().hex,
        prefix=token_id[:8],
        scopes=scopes,
        cap=cap,
    )
    return token_id, replaced


def _active(token_id: str) -> bool:
    from src.repositories import access_token_repo

    row = access_token_repo().get_by_id(token_id)
    return row is not None and row["revoked_at"] is None


def test_setup_token_cap_inserts_only_below_the_cap(seeded_app_both):
    from src.repositories import setup_tokens_repo

    assert [_setup_token(2)[1] for _ in range(2)] == [0, 1]
    refused_id, seen = _setup_token(2)
    assert seen == 2
    active_ids = {r["id"] for r in setup_tokens_repo().list_active_for_user("analyst1")}
    assert len(active_ids) == 2
    assert refused_id not in active_ids


def test_unexpired_setup_token_lookup_is_owner_only_and_keeps_used_rows(seeded_app_both):
    from src.repositories import setup_tokens_repo

    repo = setup_tokens_repo()
    token_id = _setup_token(10)[0]
    assert repo.mark_used(token_id)
    assert repo.get_unexpired_for_user(token_id, "analyst1")["id"] == token_id
    assert repo.get_unexpired_for_user(token_id, "admin1") is None

    expired_id = str(uuid.uuid4())
    repo.create(
        id=expired_id,
        user_id="analyst1",
        token_hash=uuid.uuid4().hex,
        expires_at=datetime.now(UTC) - timedelta(minutes=1),
    )
    assert repo.get_unexpired_for_user(expired_id, "analyst1") is None


def test_device_token_cap_refuses_a_new_device_and_replaces_a_known_one(seeded_app_both):
    from src.repositories import access_token_repo

    general = _device_token("telemetry · d1", cap=100, scopes="cli-login")[0]
    first_d1, replaced = _device_token("telemetry · d1", cap=2)
    assert replaced == 0
    assert _device_token("telemetry · d2", cap=2)[1] == 0

    refused, replaced = _device_token("telemetry · d3", cap=2)
    assert replaced is None
    assert access_token_repo().get_by_id(refused) is None

    second_d1, replaced = _device_token("telemetry · d1", cap=2)
    assert replaced == 1
    assert not _active(first_d1)
    assert _active(second_d1)
    assert _active(general)


def test_device_token_cap_ignores_expired_rows(seeded_app_both):
    from src.repositories import access_token_repo

    for n in range(2):
        access_token_repo().create(
            id=str(uuid.uuid4()),
            user_id="analyst1",
            name=f"legacy-{n}",
            token_hash=uuid.uuid4().hex,
            prefix="legacy00",
            expires_at=datetime.now(UTC) - timedelta(minutes=1),
            scopes="telemetry",
        )
    assert _device_token("telemetry · d1", cap=2)[1] == 0
    assert _device_token("telemetry · d2", cap=2)[1] == 0
    assert _device_token("telemetry · d3", cap=2)[1] is None


def test_token_scopes_and_the_expiry_warning_are_postgres_only(seeded_app_both):
    import pytest

    from src.repositories import access_token_repo, use_pg, users_repo
    from src.repository_errors import RequiresPostgresBackend

    repo = access_token_repo()
    now = datetime.now(UTC)
    window = now + timedelta(days=14)

    def token(token_id: str, user_id: str, days: int, token_scopes: list[str] | None = None) -> None:
        repo.create(
            id=token_id,
            user_id=user_id,
            name=token_id,
            token_hash=uuid.uuid4().hex,
            prefix=token_id[:8],
            expires_at=now + timedelta(days=days),
            token_scopes=token_scopes,
        )

    if not use_pg():
        with pytest.raises(RequiresPostgresBackend):
            token("t-scoped", "analyst1", 3, ["read:data"])
        with pytest.raises(RequiresPostgresBackend):
            repo.list_service_account_tokens_to_warn(now, window)
        with pytest.raises(RequiresPostgresBackend):
            repo.mark_expiry_warned("t-scoped")
        return

    users_repo().create_service_account(id="svc-t", email="svc-t@service.local", name="Svc")
    token("t-scoped", "svc-t", 3, ["read:data"])
    token("t-later", "svc-t", 30)
    token("t-person", "analyst1", 3)

    assert repo.get_by_id("t-scoped")["token_scopes"] == ["read:data"]
    assert [t["id"] for t in repo.list_service_account_tokens_to_warn(now, window)] == ["t-scoped"]
    assert (repo.mark_expiry_warned("t-scoped"), repo.mark_expiry_warned("t-scoped")) == (True, False)
    assert repo.list_service_account_tokens_to_warn(now, window) == []


def test_repeat_revoke_keeps_the_first_revocation_time_and_audits_once(seeded_app_both):
    from src.repositories import access_token_repo, audit_repo

    client = seeded_app_both["client"]
    headers = {"Authorization": f"Bearer {seeded_app_both['admin_token']}"}
    token_id = _device_token("repeat revoke", cap=100, scopes="cli-login")[0]

    assert client.delete(f"/auth/admin/tokens/{token_id}", headers=headers).status_code == 204
    first = access_token_repo().get_by_id(token_id)["revoked_at"]
    assert first is not None
    assert client.delete(f"/auth/admin/tokens/{token_id}", headers=headers).status_code == 204

    assert access_token_repo().get_by_id(token_id)["revoked_at"] == first
    assert access_token_repo().revoke(token_id) is False
    rows, _ = audit_repo().query(action="token.admin_revoke")
    assert [r["resource"] for r in rows] == [f"token:{token_id}"]


def test_tokens_of_several_people_come_back_from_one_read(seeded_app_both):
    from src.repositories import access_token_repo, users_repo

    repo = access_token_repo()
    users_repo().create(id="other1", email="other@test.com", name="Other")
    for token_id, user_id in (("a1", "analyst1"), ("a2", "analyst1"), ("m1", "admin1"), ("o1", "other1")):
        repo.create(id=token_id, user_id=user_id, name=token_id, token_hash=token_id, prefix=token_id)
    repo.revoke("a2")

    def ids(**kwargs) -> set[str]:
        return {t["id"] for t in repo.list_for_users(["analyst1", "admin1"], **kwargs)}

    assert ids() >= {"a1", "a2", "m1"} and "o1" not in ids()
    assert "a2" not in ids(include_revoked=False) and "a1" in ids(include_revoked=False)
    assert repo.list_for_users([]) == []


def test_repeat_use_advances_the_timestamp_only_for_the_recorded_ip(seeded_app_both):
    from src.repositories import access_token_repo

    repo = access_token_repo()
    token_id = uuid.uuid4().hex
    repo.create(
        id=token_id,
        user_id="analyst1",
        name="repeat use",
        token_hash=uuid.uuid4().hex,
        prefix=token_id[:8],
    )
    repo.mark_used(token_id, ip="10.0.0.1")
    original = repo.get_by_id(token_id)

    repo.mark_repeat_use(token_id, ip="10.0.0.2")
    assert repo.get_by_id(token_id)["last_used_at"] == original["last_used_at"]

    repo.mark_repeat_use(token_id, ip="10.0.0.1")
    updated = repo.get_by_id(token_id)
    assert updated["last_used_at"] > original["last_used_at"]
    assert updated["last_used_ip"] == original["last_used_ip"] == "10.0.0.1"

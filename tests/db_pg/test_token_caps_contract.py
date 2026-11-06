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

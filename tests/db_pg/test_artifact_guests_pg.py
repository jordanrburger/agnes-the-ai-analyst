from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.artifacts import guests
from src.artifacts.identity import human_actor
from src.repositories.artifact_guests_pg import ArtifactGuestsPgRepository

pytestmark = pytest.mark.pg_only

KEY = b"k" * 48
ARTIFACT = {"id": "pub_guest_1", "share_id": "shareGuest1", "status": "draft", "data_mode": "none"}
EMAIL = "ada@example.org"
ON = {"features": {"artifact_guests": True, "artifact_guests_enabled": True}}
KILLED = {"features": {"artifact_guests": True, "artifact_guests_enabled": False}}


@pytest.fixture
def world(pg_engine_at_head, monkeypatch):
    from app import switches

    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO users (id, email, name, created_at) VALUES ('owner-g', 'owner-g@example.com', 'Owner', now())"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, owner_user_id, title, created_at, updated_at) "
                "VALUES (:a, :s, 'owner-g', 'Report', now(), now())"
            ),
            {"a": ARTIFACT["id"], "s": ARTIFACT["share_id"]},
        )
    repo = ArtifactGuestsPgRepository(pg_engine_at_head)
    state = {"on": True, "audit": []}
    real = switches.switch_value
    monkeypatch.setattr("src.repositories.artifact_guests_repo", lambda: repo)
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name: state["on"] if name in (guests.ROLLOUT_SWITCH, guests.KILL_SWITCH) else real(name),
    )
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"enabled": True, "external_access": "allow"})
    monkeypatch.setattr("src.audit_helpers.log_safe", lambda **row: state["audit"].append(row))
    state["repo"] = repo
    state["engine"] = pg_engine_at_head
    return state


def _invite(email: str = EMAIL, level: str = "read") -> dict:
    return guests.invite_guest(
        ARTIFACT,
        email=email,
        display_name="Ada",
        level=level,
        expires_at=datetime.now(UTC) + timedelta(days=30),
        actor_user_id="owner-g",
    )


def _issue(email: str = EMAIL):
    return guests.issue_challenge(ARTIFACT, email, KEY, guests.admit())


def _code(code: str, email: str = EMAIL):
    return guests.spend_code(ARTIFACT, email, code, KEY, guests.admit())


def _sign_in(email: str = EMAIL) -> dict:
    guest = _code(_issue(email).code, email)
    assert guest is not None
    return guest


def _wrong(code: str) -> str:
    return f"{(int(code) + 1) % 1_000_000:06d}"


def _sql(world, statement: str, **params):
    with world["engine"].begin() as conn:
        result = conn.execute(sa.text(statement), params)
        return [dict(r) for r in result.mappings()] if result.returns_rows else []


def _attempts(world, challenge_id: str) -> int:
    return int(
        _sql(world, "SELECT attempts FROM artifact_guest_challenges WHERE id = :c", c=challenge_id)[0]["attempts"]
    )


def _together(*calls):
    barrier = threading.Barrier(len(calls))
    results: list = [None] * len(calls)

    def run(index, call):
        barrier.wait()
        results[index] = call()

    threads = [threading.Thread(target=run, args=(i, call)) for i, call in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    return results


def _principal(guest: dict):
    return guests.live_principal(
        ARTIFACT,
        guest_id=str(guest["id"]),
        artifact_id=ARTIFACT["id"],
        generation=int(guest["generation"]),
        epoch=int(guest["epoch"]),
        session_id="s1",
    )


def test_one_challenge_signs_in_once_when_its_code_and_link_are_spent_together(world):
    _invite()
    issued = _issue()
    epoch = guests.admit()
    results = _together(
        lambda: guests.spend_code(ARTIFACT, EMAIL, issued.code, KEY, epoch),
        lambda: guests.spend_link(ARTIFACT, issued.challenge_id, issued.link_token, KEY, epoch),
        lambda: guests.spend_code(ARTIFACT, EMAIL, issued.code, KEY, epoch),
    )
    assert sum(result is not None for result in results) == 1
    assert _code(issued.code) is None


def test_five_attempts_are_counted_atomically_and_then_the_right_code_fails(world):
    _invite()
    issued = _issue()
    wrong = _wrong(issued.code)
    epoch = guests.admit()
    results = _together(*[lambda: guests.spend_code(ARTIFACT, EMAIL, wrong, KEY, epoch) for _ in range(8)])
    assert results == [None] * 8
    assert _attempts(world, issued.challenge_id) == guests.MAX_ATTEMPTS
    assert _code(issued.code) is None
    assert guests.spend_link(ARTIFACT, issued.challenge_id, issued.link_token, KEY, epoch) is None


def test_each_code_has_its_own_attempts_and_at_most_five_codes_are_sent_an_hour(world):
    _invite()
    first = _issue()
    for _ in range(3):
        assert _code(_wrong(first.code)) is None
    second = _issue()
    assert _attempts(world, second.challenge_id) == 0
    epoch = guests.admit()
    assert guests.spend_link(ARTIFACT, first.challenge_id, first.link_token, KEY, epoch) is None
    assert guests.link_email(ARTIFACT, first.challenge_id, first.link_token, KEY) is None
    assert _code(_wrong(second.code)) is None
    assert _code(second.code) is not None
    for _ in range(guests.MAX_CODES_PER_HOUR - 2):
        assert _issue() is not None
    assert _issue() is None


def test_an_expired_removed_or_unknown_invitation_gets_no_code_and_cannot_spend_one(world):
    assert _issue("nobody@example.org") is None
    guest = _invite()
    issued = _issue()
    _sql(world, "UPDATE artifact_guests SET expires_at = now() - interval '1 minute' WHERE id = :g", g=guest["id"])
    assert _code(issued.code) is None
    assert _issue() is None
    other = _invite("bob@example.org")
    guests.revoke_guest(str(other["id"]), actor_user_id="owner-g")
    assert _issue("bob@example.org") is None


def test_removing_re_inviting_or_changing_the_role_ends_an_existing_session(world):
    _invite()
    guest = _sign_in()
    principal = _principal(guest)
    assert principal is not None and principal.email == EMAIL
    assert human_actor(principal) == (None, None)
    pending = _issue()

    guests.set_guest_level(str(guest["id"]), "contribute", actor_user_id="owner-g")
    assert _principal(guest) is None
    assert _code(pending.code) is None

    again = _sign_in()
    assert _principal(again) is not None
    _invite()
    assert _principal(again) is None
    current = _sign_in()
    guests.revoke_guest(str(current["id"]), actor_user_id="owner-g")
    assert _principal(current) is None
    assert world["repo"].get(str(current["id"]))["revoked_at"] is not None


def test_shortening_or_reviving_an_invitation_ends_sessions_and_only_a_later_end_keeps_them(world):
    guest = _invite()
    session = _sign_in()
    later = datetime.now(UTC) + timedelta(days=60)
    guests.extend_guest(str(guest["id"]), later, actor_user_id="owner-g")
    assert _principal(session) is not None

    pending = _issue()
    guests.extend_guest(str(guest["id"]), datetime.now(UTC) + timedelta(minutes=1), actor_user_id="owner-g")
    assert _principal(session) is None
    assert _code(pending.code) is None

    revived = _sign_in()
    _sql(world, "UPDATE artifact_guests SET expires_at = now() - interval '1 minute' WHERE id = :g", g=guest["id"])
    guests.extend_guest(str(guest["id"]), later, actor_user_id="owner-g")
    assert _principal(revived) is None


def test_an_admin_save_that_turns_guests_off_ends_everything_and_turning_them_on_restores_nothing(world):
    _invite()
    guest = _sign_in()
    pending = _issue()
    before = world["repo"].current_epoch()
    guests.record_switch_save(ON, ON, actor_user_id="admin-1")
    guests.record_switch_save(KILLED, KILLED, actor_user_id="admin-1")
    assert world["repo"].current_epoch() == before

    guests.record_switch_save(ON, KILLED, actor_user_id="admin-1")
    assert world["repo"].current_epoch() == before + 1
    assert _principal(guest) is None
    assert _code(pending.code) is None
    assert _principal(_sign_in()) is not None
    assert all(pending.code not in repr(row) and pending.link_token not in repr(row) for row in world["audit"])


def test_an_admin_save_fails_when_guest_sessions_cannot_be_ended(world, monkeypatch):
    def broken():
        raise RuntimeError("database down")

    monkeypatch.setattr(world["repo"], "bump_epoch", broken)
    with pytest.raises(RuntimeError):
        guests.record_switch_save(ON, KILLED, actor_user_id="admin-1")


def test_guests_seen_off_by_any_request_end_sessions_for_good(world):
    _invite()
    guest = _sign_in()
    pending = _issue()
    before = world["repo"].current_epoch()

    world["on"] = False
    assert guests.admit() is None
    assert guests.admit() is None
    assert world["repo"].current_epoch() == before + 1
    world["on"] = True

    assert _principal(guest) is None
    assert _code(pending.code) is None
    assert guests.challenge_still_live(pending.challenge_id) is False
    assert _principal(_sign_in()) is not None
    actions = [row["action"] for row in world["audit"]]
    assert actions.count("artifact.guest.sessions_invalidated") == 1


def test_a_request_admitted_before_a_shutdown_cannot_issue_or_spend_a_code(world):
    _invite()
    admitted = guests.admit()
    pending = guests.issue_challenge(ARTIFACT, EMAIL, KEY, admitted)
    guests.invalidate_all_guest_sessions(actor_user_id="admin-1", reason="admin")
    assert guests.issue_challenge(ARTIFACT, EMAIL, KEY, admitted) is None
    assert guests.spend_code(ARTIFACT, EMAIL, pending.code, KEY, admitted) is None
    fresh = guests.admit()
    assert guests.spend_code(ARTIFACT, EMAIL, pending.code, KEY, fresh) is None
    assert _sql(world, "SELECT count(*) AS n FROM artifact_guest_challenges")[0]["n"] == 1


def test_a_queued_code_is_not_sent_once_it_is_no_longer_live(world):
    guest = _invite()
    issued = _issue()
    assert guests.challenge_still_live(issued.challenge_id) is True
    guests.revoke_guest(str(guest["id"]), actor_user_id="owner-g")
    assert guests.challenge_still_live(issued.challenge_id) is False


def test_turning_on_live_data_is_refused_while_the_artifact_has_a_live_guest(world, monkeypatch):
    from app.instance_config import artifacts_limits
    from src.artifacts.errors import ArtifactError
    from src.artifacts.service import ArtifactsService
    from src.repositories.artifacts_pg import ArtifactsPgRepository
    from src.repositories.resource_grants_pg import ResourceGrantsPgRepository
    from src.repositories.user_group_members_pg import UserGroupMembersPgRepository
    from src.repositories.user_groups_pg import UserGroupsPgRepository
    from tests.artifacts.fakes import FakeObjectStore

    engine = world["engine"]
    artifacts = ArtifactsPgRepository(engine)
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: artifacts)
    monkeypatch.setattr("src.repositories.user_groups_repo", lambda: UserGroupsPgRepository(engine))
    monkeypatch.setattr("src.repositories.user_group_members_repo", lambda: UserGroupMembersPgRepository(engine))
    monkeypatch.setattr("src.repositories.resource_grants_repo", lambda: ResourceGrantsPgRepository(engine))
    service = ArtifactsService(
        repo=artifacts, comments_repo=None, store=FakeObjectStore(), limits=artifacts_limits(), config={}
    )
    guest = _invite()
    with pytest.raises(ArtifactError) as refused:
        service.set_data_settings(actor={"id": "owner-g"}, artifact_id=ARTIFACT["id"], data_mode="viewer")
    assert refused.value.code == "artifact_has_guests" and refused.value.status == 409
    assert artifacts.get(ARTIFACT["id"])["data_mode"] == "none"

    guests.revoke_guest(str(guest["id"]), actor_user_id="owner-g")
    try:
        service.set_data_settings(actor={"id": "owner-g"}, artifact_id=ARTIFACT["id"], data_mode="viewer")
    except ArtifactError as other:
        assert other.code != "artifact_has_guests"


def test_live_data_trashed_or_external_access_deny_refuses_a_guest_session(world, monkeypatch):
    _invite()
    guest = _sign_in()
    assert _principal(guest) is not None
    _sql(world, "UPDATE artifacts SET data_mode = 'shared' WHERE id = :a", a=ARTIFACT["id"])
    assert _principal(guest) is None
    _sql(world, "UPDATE artifacts SET data_mode = 'none' WHERE id = :a", a=ARTIFACT["id"])
    assert _principal(guest) is not None
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"enabled": True, "external_access": "deny"})
    assert _principal(guest) is None


def test_values_that_cannot_be_stored_are_refused_before_any_write(world):
    for email in ("", "not-an-email", "ÿ@example.org", "a" * 250 + "@example.org", "a@b"):
        with pytest.raises(guests.GuestError):
            _invite(email)
    for level in ("manage", "", None):
        with pytest.raises(guests.GuestError):
            guests.invite_guest(
                ARTIFACT,
                email=EMAIL,
                display_name="Ada",
                level=level,
                expires_at=datetime.now(UTC) + timedelta(days=1),
                actor_user_id="owner-g",
            )
    with pytest.raises(guests.GuestError):
        guests.invite_guest(
            ARTIFACT, email=EMAIL, display_name="Ada", level="read", expires_at=None, actor_user_id="owner-g"
        )
    assert guests.canonical_email("  Ada@Example.ORG ") == EMAIL
    assert guests.clean_code("12 34 56") == "123456" and guests.clean_code("12345") is None
    assert world["repo"].list_for_artifact(ARTIFACT["id"]) == []


def test_an_admission_that_read_on_before_the_shutdown_holds_nothing_after_re_enable(world, monkeypatch):
    _invite()
    earlier = _sign_in()
    repo = world["repo"]
    real_observe = repo.observe
    raced = {"done": False}

    def observe_racing_a_shutdown(enabled):
        if enabled and not raced["done"]:
            raced["done"] = True
            world["on"] = False
            guests.record_switch_save(ON, KILLED, actor_user_id="admin-1")
        return real_observe(enabled)

    monkeypatch.setattr(repo, "observe", observe_racing_a_shutdown)
    assert guests.admit() is None
    world["on"] = True
    assert _principal(earlier) is None
    assert _principal(_sign_in()) is not None


def _save_features(seeded_app, features: dict):
    return seeded_app["client"].post(
        "/api/admin/server-config",
        json={"sections": {"features": features}},
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )


def _overlay_features() -> dict:
    import os
    from pathlib import Path

    import yaml

    path = Path(os.environ["DATA_DIR"]) / "state" / "instance.yaml"
    return (yaml.safe_load(path.read_text()) or {}).get("features", {}) if path.exists() else {}


def test_a_save_writes_off_before_ending_sessions_and_keeps_off_when_they_cannot_be_ended(
    world, seeded_app, monkeypatch
):
    from app import instance_config

    monkeypatch.setattr(instance_config, "_instance_config", None)
    assert _save_features(seeded_app, {"artifact_guests": True, "artifact_guests_enabled": True}).status_code == 200
    seen: list = []
    real_bump = world["repo"].bump_epoch

    def bump_after_the_write():
        seen.append(_overlay_features().get("artifact_guests_enabled"))
        return real_bump()

    monkeypatch.setattr(world["repo"], "bump_epoch", bump_after_the_write)
    before = world["repo"].current_epoch()
    assert _save_features(seeded_app, {"artifact_guests_enabled": False}).status_code == 200
    assert seen == [False] and world["repo"].current_epoch() == before + 1

    assert _save_features(seeded_app, {"artifact_guests_enabled": True}).status_code == 200

    def broken():
        raise RuntimeError("database down")

    monkeypatch.setattr(world["repo"], "bump_epoch", broken)
    failed = _save_features(seeded_app, {"artifact_guests_enabled": False})
    assert failed.status_code == 503 and failed.json()["detail"]["error"] == "artifact_guests_shutdown_failed"
    assert _overlay_features().get("artifact_guests_enabled") is False


def test_an_invitation_cannot_be_extended_once_the_artifact_has_live_data_or_is_in_the_bin(world):
    guest = _invite()
    _sql(world, "UPDATE artifact_guests SET expires_at = now() - interval '1 minute' WHERE id = :g", g=guest["id"])
    later = datetime.now(UTC) + timedelta(days=10)
    _sql(world, "UPDATE artifacts SET data_mode = 'viewer' WHERE id = :a", a=ARTIFACT["id"])
    with pytest.raises(guests.GuestError) as refused:
        guests.extend_guest(str(guest["id"]), later, actor_user_id="owner-g")
    assert refused.value.code == "guests_not_allowed"
    _sql(world, "UPDATE artifacts SET data_mode = 'none', status = 'trashed' WHERE id = :a", a=ARTIFACT["id"])
    with pytest.raises(guests.GuestError):
        guests.extend_guest(str(guest["id"]), later, actor_user_id="owner-g")
    assert world["repo"].get(str(guest["id"]))["live"] is False


def test_an_exhausted_code_is_not_sent(world):
    _invite()
    issued = _issue()
    for _ in range(guests.MAX_ATTEMPTS):
        assert _code(_wrong(issued.code)) is None
    assert guests.challenge_still_live(issued.challenge_id) is False


class _Vault:
    def __init__(self) -> None:
        self.rows: dict[str, str] = {}

    def get(self, name: str) -> str | None:
        return self.rows.get(name)

    def insert_if_absent(self, name: str, value: str) -> bool:
        if name in self.rows:
            return False
        self.rows[name] = value
        return True

    def upsert(self, name: str, value: str, conn=None) -> None:
        self.rows[name] = value


def test_a_request_that_read_the_old_key_before_a_rotation_cannot_sign_in_after_it(world, monkeypatch):
    vault = _Vault()
    monkeypatch.setattr("src.repositories.system_secrets_repo", lambda: vault)
    _invite()
    earlier = _sign_in()
    admitted = guests.admit()
    old_key = guests.challenge_key()
    pending = guests.issue_challenge(ARTIFACT, EMAIL, old_key, admitted)
    assert pending is not None

    guests.rotate_challenge_key(actor_user_id="admin-1")

    assert guests.spend_code(ARTIFACT, EMAIL, pending.code, old_key, admitted) is None
    assert guests.issue_challenge(ARTIFACT, EMAIL, old_key, admitted) is None
    assert _principal(earlier) is None
    fresh_epoch = guests.admit()
    new_key = guests.challenge_key()
    assert new_key != old_key
    issued = guests.issue_challenge(ARTIFACT, EMAIL, new_key, fresh_epoch)
    assert guests.spend_code(ARTIFACT, EMAIL, issued.code, new_key, guests.admit()) is not None
    actions = [row["action"] for row in world["audit"]]
    assert "artifact.guest.challenge_key_rotate" in actions and "artifact.guest.sessions_invalidated" in actions


def test_a_rotation_that_cannot_end_sessions_reports_it(world, monkeypatch):
    vault = _Vault()
    monkeypatch.setattr("src.repositories.system_secrets_repo", lambda: vault)

    def broken():
        raise RuntimeError("database down")

    monkeypatch.setattr(world["repo"], "bump_epoch", broken)
    with pytest.raises(guests.GuestSessionsNotEnded):
        guests.rotate_challenge_key(actor_user_id="admin-1")
    assert vault.rows[guests.VAULT_KEY_NAME]


def test_a_rotation_on_a_duckdb_instance_is_refused_before_the_key_is_written(world, monkeypatch, seeded_app):
    from src.repositories import RequiresPostgresBackend

    vault = _Vault()
    vault.rows[guests.VAULT_KEY_NAME] = "k" * 64

    def duckdb_only():
        raise RequiresPostgresBackend("artifact_guests")

    monkeypatch.setattr("src.repositories.system_secrets_repo", lambda: vault)
    monkeypatch.setattr("src.repositories.artifact_guests_repo", duckdb_only)
    with pytest.raises(RequiresPostgresBackend):
        guests.rotate_challenge_key(actor_user_id="admin-1")
    refused = seeded_app["client"].post(
        "/api/admin/artifact-guests/challenge-key/rotate",
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )
    assert refused.status_code == 501, refused.text
    assert vault.rows == {guests.VAULT_KEY_NAME: "k" * 64}
    assert not any(row["action"] == "artifact.guest.challenge_key_rotate" for row in world["audit"])

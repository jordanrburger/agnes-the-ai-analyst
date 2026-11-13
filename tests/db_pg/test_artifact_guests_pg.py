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


def _wrong(code: str) -> str:
    return f"{(int(code) + 1) % 1_000_000:06d}"


def _attempts(world, challenge_id: str) -> int:
    with world["engine"].connect() as conn:
        return int(
            conn.execute(
                sa.text("SELECT attempts FROM artifact_guest_challenges WHERE id = :c"), {"c": challenge_id}
            ).scalar_one()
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
    issued = guests.issue_challenge(ARTIFACT, EMAIL, KEY)
    assert issued is not None
    results = _together(
        lambda: guests.spend_code(ARTIFACT, EMAIL, issued.code, KEY),
        lambda: guests.spend_link(ARTIFACT, issued.challenge_id, issued.link_token, KEY),
        lambda: guests.spend_code(ARTIFACT, EMAIL, issued.code, KEY),
    )
    assert sum(result is not None for result in results) == 1
    assert guests.spend_code(ARTIFACT, EMAIL, issued.code, KEY) is None


def test_five_attempts_are_counted_atomically_and_then_the_right_code_fails(world):
    _invite()
    issued = guests.issue_challenge(ARTIFACT, EMAIL, KEY)
    wrong = _wrong(issued.code)
    results = _together(*[lambda: guests.spend_code(ARTIFACT, EMAIL, wrong, KEY) for _ in range(8)])
    assert results == [None] * 8
    assert _attempts(world, issued.challenge_id) == guests.MAX_ATTEMPTS
    assert guests.spend_code(ARTIFACT, EMAIL, issued.code, KEY) is None
    assert guests.spend_link(ARTIFACT, issued.challenge_id, issued.link_token, KEY) is None


def test_a_new_code_ends_the_previous_one_and_keeps_the_attempts_already_used(world):
    _invite()
    first = guests.issue_challenge(ARTIFACT, EMAIL, KEY)
    for _ in range(3):
        assert guests.spend_code(ARTIFACT, EMAIL, _wrong(first.code), KEY) is None
    second = guests.issue_challenge(ARTIFACT, EMAIL, KEY)
    assert guests.spend_link(ARTIFACT, first.challenge_id, first.link_token, KEY) is None
    assert guests.link_email(ARTIFACT, first.challenge_id, first.link_token, KEY) is None
    assert _attempts(world, second.challenge_id) == 3
    for _ in range(2):
        assert guests.spend_code(ARTIFACT, EMAIL, _wrong(second.code), KEY) is None
    assert guests.spend_code(ARTIFACT, EMAIL, second.code, KEY) is None


def test_an_expired_removed_or_unknown_invitation_gets_no_code_and_cannot_spend_one(world):
    assert guests.issue_challenge(ARTIFACT, "nobody@example.org", KEY) is None
    guest = _invite()
    issued = guests.issue_challenge(ARTIFACT, EMAIL, KEY)
    with world["engine"].begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_guests SET expires_at = now() - interval '1 minute' WHERE id = :g"),
            {"g": guest["id"]},
        )
    assert guests.spend_code(ARTIFACT, EMAIL, issued.code, KEY) is None
    assert guests.issue_challenge(ARTIFACT, EMAIL, KEY) is None
    other = _invite("bob@example.org")
    guests.revoke_guest(str(other["id"]), actor_user_id="owner-g")
    assert guests.issue_challenge(ARTIFACT, "bob@example.org", KEY) is None


def test_removing_re_inviting_or_changing_the_role_ends_an_existing_session(world):
    _invite()
    issued = guests.issue_challenge(ARTIFACT, EMAIL, KEY)
    guest = guests.spend_code(ARTIFACT, EMAIL, issued.code, KEY)
    principal = _principal(guest)
    assert principal is not None and principal.email == EMAIL
    assert human_actor(principal) == (None, None)
    pending = guests.issue_challenge(ARTIFACT, EMAIL, KEY)

    guests.set_guest_level(str(guest["id"]), "contribute", actor_user_id="owner-g")
    assert _principal(guest) is None
    assert guests.spend_code(ARTIFACT, EMAIL, pending.code, KEY) is None

    again = guests.spend_code(ARTIFACT, EMAIL, guests.issue_challenge(ARTIFACT, EMAIL, KEY).code, KEY)
    assert _principal(again) is not None
    _invite()
    assert _principal(again) is None
    current = guests.spend_code(ARTIFACT, EMAIL, guests.issue_challenge(ARTIFACT, EMAIL, KEY).code, KEY)
    guests.revoke_guest(str(current["id"]), actor_user_id="owner-g")
    assert _principal(current) is None
    assert world["repo"].get(str(current["id"]))["revoked_at"] is not None


def test_turning_guests_off_ends_sessions_and_codes_and_turning_them_on_does_not_bring_them_back(world):
    _invite()
    guest = guests.spend_code(ARTIFACT, EMAIL, guests.issue_challenge(ARTIFACT, EMAIL, KEY).code, KEY)
    pending = guests.issue_challenge(ARTIFACT, EMAIL, KEY)
    assert _principal(guest) is not None

    world["on"] = False
    assert _principal(guest) is None
    guests.note_switch_change(True, False, actor_user_id="admin-1")
    world["on"] = True

    assert _principal(guest) is None
    assert guests.spend_code(ARTIFACT, EMAIL, pending.code, KEY) is None
    fresh = guests.spend_code(ARTIFACT, EMAIL, guests.issue_challenge(ARTIFACT, EMAIL, KEY).code, KEY)
    assert _principal(fresh) is not None
    actions = [row["action"] for row in world["audit"]]
    assert "artifact.guest.sessions_invalidated" in actions
    assert all(pending.code not in repr(row) and pending.link_token not in repr(row) for row in world["audit"])


def test_live_data_trashed_or_external_access_deny_refuses_a_guest_session(world, monkeypatch):
    _invite()
    guest = guests.spend_code(ARTIFACT, EMAIL, guests.issue_challenge(ARTIFACT, EMAIL, KEY).code, KEY)
    assert _principal(guest) is not None
    with world["engine"].begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET data_mode = 'shared' WHERE id = :a"), {"a": ARTIFACT["id"]})
    assert _principal(guest) is None
    with world["engine"].begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET data_mode = 'none' WHERE id = :a"), {"a": ARTIFACT["id"]})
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

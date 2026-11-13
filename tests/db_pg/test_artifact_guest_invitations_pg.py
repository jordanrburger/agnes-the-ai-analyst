from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.artifacts import guests

pytestmark = pytest.mark.pg_only

HOST = "hub.agnes.example.com"
ARTIFACT_ID = "pub_guest_inv1"
SHARE = "shareGuestInv1"
KEY = b"i" * 48
PATH = f"/api/artifacts/{ARTIFACT_ID}/guests"


@pytest.fixture
def world(seeded_app, pg_engine_at_head, monkeypatch):
    from app import switches
    from src.repositories.artifact_guests_pg import ArtifactGuestsPgRepository
    from src.repositories.artifacts_pg import ArtifactsPgRepository

    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO users (id, email, name, created_at) VALUES ('owner-i', 'owner-i@example.com', 'Olga', now())"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, owner_user_id, title, created_at, updated_at) "
                "VALUES (:a, :s, 'owner-i', 'Pricing plan', now(), now())"
            ),
            {"a": ARTIFACT_ID, "s": SHARE},
        )
        conn.execute(
            sa.text(
                "INSERT INTO artifact_user_grants (artifact_id, user_id, level, assigned_by, assigned_at) VALUES "
                "(:a, 'analyst1', 'manage', 'owner-i', now()), (:a, 'viewer1', 'read', 'owner-i', now())"
            ),
            {"a": ARTIFACT_ID},
        )
    state = {"rollout": True, "kill": True, "smtp": True, "mail": [], "audit": []}
    config = {"enabled": True, "host": HOST, "external_access": "allow", "default_visibility": "instance"}
    artifacts = ArtifactsPgRepository(pg_engine_at_head)
    guest_repo = ArtifactGuestsPgRepository(pg_engine_at_head)
    real = switches.switch_value

    def switch(name):
        if name == guests.ROLLOUT_SWITCH:
            return state["rollout"]
        if name == guests.KILL_SWITCH:
            return state["kill"]
        return real(name)

    monkeypatch.setattr(switches, "switch_value", switch)
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: config)
    monkeypatch.setenv("PUBLIC_URL", "https://agnes.example.com")
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: artifacts)
    monkeypatch.setattr("src.repositories.artifact_guests_repo", lambda: guest_repo)
    monkeypatch.setattr("src.artifacts.guests.challenge_key", lambda: KEY)
    monkeypatch.setattr("app.auth._common.smtp_configured", lambda: state["smtp"])
    monkeypatch.setattr(
        "app.auth._common.send_smtp_email",
        lambda to, subject, body, html=None: state["mail"].append((to, subject, body, html or "")),
    )
    monkeypatch.setattr("src.audit_helpers.log_safe", lambda **row: state["audit"].append(row))
    state.update(config=config, engine=pg_engine_at_head, repo=guest_repo, client=seeded_app["client"])
    state["editor"] = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    state["reader"] = {"Authorization": f"Bearer {seeded_app['viewer_token']}"}
    state["outsider"] = {"Authorization": f"Bearer {seeded_app['km_admin_token']}"}
    state["admin"] = {"Authorization": f"Bearer {seeded_app['admin_token']}"}
    return state


def _sql(world, statement: str, **params) -> None:
    with world["engine"].begin() as conn:
        conn.execute(sa.text(statement), {"a": ARTIFACT_ID, **params})


def _invite(world, email: str = "ada@example.org", *, as_: str = "editor", **extra):
    body = {"email": email, "name": "Ada", "role": "read", **extra}
    return world["client"].post(PATH, json=body, headers=world[as_])


def test_an_editor_invites_lists_changes_extends_and_removes_a_guest(world):
    invited = _invite(world)
    assert invited.status_code == 201, invited.text
    guest = invited.json()
    assert guest["status"] == "live" and guest["role"] == "read"
    assert guest["invited_by"]["id"] == "analyst1"
    expires = datetime.fromisoformat(guest["expires_at"])
    assert timedelta(days=29) < expires - datetime.now(UTC) <= timedelta(days=30)

    listed = world["client"].get(PATH, headers=world["editor"])
    assert listed.status_code == 200, listed.text
    assert [row["email"] for row in listed.json()["guests"]] == ["ada@example.org"]
    assert listed.json()["invite_unavailable"] is None

    url = f"{PATH}/{guest['id']}"
    role = world["client"].patch(url, json={"role": "contribute"}, headers=world["editor"])
    assert role.status_code == 200 and role.json()["role"] == "contribute"
    later = (datetime.now(UTC) + timedelta(days=90)).isoformat()
    extended = world["client"].patch(url, json={"expires_at": later}, headers=world["editor"])
    assert extended.status_code == 200
    assert datetime.fromisoformat(extended.json()["expires_at"]) > expires
    too_far = (datetime.now(UTC) + timedelta(days=guests.MAX_INVITATION_DAYS + 2)).isoformat()
    assert world["client"].patch(url, json={"expires_at": too_far}, headers=world["editor"]).status_code == 422

    removed = world["client"].delete(url, headers=world["editor"])
    assert removed.status_code == 204
    after = world["client"].get(PATH, headers=world["editor"]).json()["guests"][0]
    assert after["status"] == "removed"
    actions = [row["action"] for row in world["audit"]]
    for action in ("artifact.guest.invite", "artifact.guest.update", "artifact.guest.revoke"):
        assert action in actions


def test_a_reader_member_gets_403_and_someone_without_access_gets_404(world):
    assert world["client"].get(PATH, headers=world["reader"]).status_code == 403
    assert _invite(world).status_code == 201
    refused = world["client"].post(PATH, json={"email": "x@example.org", "name": "X"}, headers=world["reader"])
    assert refused.status_code == 403
    guest_id = world["client"].get(PATH, headers=world["editor"]).json()["guests"][0]["id"]
    assert world["client"].delete(f"{PATH}/{guest_id}", headers=world["reader"]).status_code == 403
    assert world["client"].get(PATH, headers=world["outsider"]).status_code == 404


def test_every_guest_route_answers_404_while_the_rollout_switch_is_off(world):
    world["rollout"] = False
    assert world["client"].get(PATH, headers=world["editor"]).status_code == 404
    assert _invite(world).status_code == 404
    assert world["client"].delete(f"{PATH}/agu_x", headers=world["editor"]).status_code == 404


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ("smtp", "smtp_not_configured"),
        ("kill", "artifact_guests_disabled"),
        ("deny", "external_access_denied"),
        ("live_data", "artifact_live_data"),
        ("trashed", "artifact_trashed"),
    ],
)
def test_an_invitation_is_refused_with_its_reason(world, change, code):
    if change == "smtp":
        world["smtp"] = False
    elif change == "kill":
        world["kill"] = False
    elif change == "deny":
        world["config"]["external_access"] = "deny"
    elif change == "live_data":
        _sql(world, "UPDATE artifacts SET data_mode = 'shared' WHERE id = :a")
    else:
        _sql(world, "UPDATE artifacts SET status = 'trashed' WHERE id = :a")
    who = "admin" if change == "trashed" else "editor"
    refused = _invite(world, as_=who)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["error"] == code
    listed = world["client"].get(PATH, headers=world[who])
    assert listed.json()["invite_unavailable"]["code"] == code
    assert world["mail"] == []
    assert world["repo"].list_for_artifact(ARTIFACT_ID) == []


def test_one_inviter_can_send_only_so_many_invitations(world, monkeypatch):
    from app.api import artifact_guests
    from app.auth.rate_limit import limiter

    monkeypatch.setattr(artifact_guests, "INVITE_LIMIT_PER_INVITER", "2/day")
    limiter.reset()
    monkeypatch.setattr(limiter, "enabled", True)
    assert _invite(world, "a1@example.org").status_code == 201
    assert _invite(world, "a2@example.org").status_code == 201
    limited = _invite(world, "a3@example.org")
    assert limited.status_code == 429
    assert limited.json()["detail"]["error"] == "guest_invite_rate_limited"
    assert len(world["repo"].list_for_artifact(ARTIFACT_ID)) == 2


def test_the_invitation_email_names_the_inviter_and_links_the_configured_sign_in_page_without_a_secret(world):
    assert _invite(world, role="contribute").status_code == 201
    to, subject, body, html = world["mail"][-1]
    assert to == "ada@example.org"
    assert "Pricing plan" in subject and "Analyst" in subject
    link = f"https://{HOST}/p/{SHARE}/guest"
    assert link in body and link in html
    assert "records that you read it" in body
    assert "read and comment on" in body
    assert not re.search(r"\b\d{6}\b", body)
    assert "agc_" not in body and "?c=" not in body and "&t=" not in body
    assert "agnes.example.com/p/" not in body.replace(HOST, "")


def test_a_queued_invitation_is_not_sent_once_the_guest_was_removed(world):
    from app.api.artifact_guests import send_invitation

    guest = _invite(world).json()
    world["mail"].clear()
    row = world["repo"].get(guest["id"])
    assert world["client"].delete(f"{PATH}/{guest['id']}", headers=world["editor"]).status_code == 204
    send_invitation(guest["id"], int(row["generation"]), "Analyst")
    assert world["mail"] == []


def test_removing_a_guest_ends_their_signed_in_session_at_once(world):
    guest = _invite(world).json()
    artifact = {"id": ARTIFACT_ID, "share_id": SHARE, "status": "draft", "data_mode": "none"}
    issued = guests.issue_challenge(artifact, "ada@example.org", KEY, guests.admit())
    signed = guests.spend_code(artifact, "ada@example.org", issued.code, KEY, guests.admit())
    assert signed is not None

    def principal():
        return guests.live_principal(
            artifact,
            guest_id=str(signed["id"]),
            artifact_id=ARTIFACT_ID,
            generation=int(signed["generation"]),
            epoch=int(signed["epoch"]),
            session_id="s1",
        )

    assert principal() is not None
    assert world["client"].delete(f"{PATH}/{guest['id']}", headers=world["editor"]).status_code == 204
    assert principal() is None

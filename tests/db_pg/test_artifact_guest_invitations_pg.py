from __future__ import annotations

import html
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
def world(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("Artifact guests are Postgres-only (A3 ratchet)")
    from app import switches
    from app.auth.jwt import create_access_token
    from src.db_pg import get_engine
    from src.repositories import artifact_guests_repo, users_repo

    users = users_repo()
    users.create(id="owner-i", email="owner-i@example.com", name="Olga")
    users.create(id="viewer1", email="viewer@test.com", name="Viewer")
    users.create(id="outsider1", email="outsider@test.com", name="Outsider")
    engine = get_engine()
    with engine.begin() as conn:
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
    monkeypatch.setattr("src.artifacts.guests.challenge_key", lambda: KEY)
    monkeypatch.setattr("app.auth._common.smtp_configured", lambda: state["smtp"])
    monkeypatch.setattr(
        "app.auth._common.send_smtp_email",
        lambda to, subject, body, html=None: state["mail"].append((to, subject, body, html or "")),
    )
    monkeypatch.setattr("src.audit_helpers.log_safe", lambda **row: state["audit"].append(row))
    state.update(config=config, engine=engine, repo=artifact_guests_repo(), client=seeded_app_both["client"])
    state["editor"] = {"Authorization": f"Bearer {seeded_app_both['analyst_token']}"}
    state["admin"] = {"Authorization": f"Bearer {seeded_app_both['admin_token']}"}
    state["reader"] = {"Authorization": f"Bearer {create_access_token('viewer1', 'viewer@test.com')}"}
    state["outsider"] = {"Authorization": f"Bearer {create_access_token('outsider1', 'outsider@test.com')}"}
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
    assert [row["email"] for row in listed.json()["data"]] == ["ada@example.org"]
    assert listed.json()["invite_unavailable"] is None

    url = f"{PATH}/{guest['id']}"
    role = world["client"].patch(url, json={"role": "contribute"}, headers=world["editor"])
    assert role.status_code == 200 and role.json()["role"] == "contribute"
    extended = world["client"].patch(url, json={"days": 90}, headers=world["editor"])
    assert extended.status_code == 200
    assert datetime.fromisoformat(extended.json()["expires_at"]) > expires
    longest = world["client"].patch(url, json={"days": guests.MAX_INVITATION_DAYS}, headers=world["editor"])
    assert longest.status_code == 200, longest.text
    too_far = guests.MAX_INVITATION_DAYS + 1
    assert world["client"].patch(url, json={"days": too_far}, headers=world["editor"]).status_code == 422

    removed = world["client"].delete(url, headers=world["editor"])
    assert removed.status_code == 204
    after = world["client"].get(PATH, headers=world["editor"]).json()["data"][0]
    assert after["status"] == "removed"
    actions = [row["action"] for row in world["audit"]]
    for action in ("artifact.guest.invite", "artifact.guest.update", "artifact.guest.revoke"):
        assert action in actions


def test_a_reader_member_gets_403_and_someone_without_access_gets_404(world):
    assert world["client"].get(PATH, headers=world["reader"]).status_code == 403
    assert _invite(world).status_code == 201
    refused = world["client"].post(PATH, json={"email": "x@example.org", "name": "X"}, headers=world["reader"])
    assert refused.status_code == 403
    guest_id = world["client"].get(PATH, headers=world["editor"]).json()["data"][0]["id"]
    assert world["client"].delete(f"{PATH}/{guest_id}", headers=world["reader"]).status_code == 403
    assert world["client"].get(PATH, headers=world["outsider"]).status_code == 404


def test_every_guest_route_answers_404_to_every_caller_while_the_rollout_switch_is_off(world):
    world["rollout"] = False
    for who in ("editor", "reader", "outsider"):
        headers = world[who]
        assert world["client"].get(PATH, headers=headers).status_code == 404
        assert _invite(world, as_=who).status_code == 404
        assert world["client"].post(PATH, json={"email": 7}, headers=headers).status_code == 404
        assert world["client"].patch(f"{PATH}/agu_x", json={"role": "owner"}, headers=headers).status_code == 404
        assert world["client"].delete(f"{PATH}/agu_x", headers=headers).status_code == 404


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ("smtp", "smtp_not_configured"),
        ("kill", "artifact_guests_disabled"),
        ("deny", "external_access_denied"),
        ("live_data", "artifact_live_data"),
        ("trashed", "artifact_trashed"),
        ("no_reader_host", "reader_host_not_configured"),
    ],
)
def test_an_invitation_is_refused_with_its_reason(world, change, code):
    if change == "smtp":
        world["smtp"] = False
    elif change == "kill":
        world["kill"] = False
    elif change == "deny":
        world["config"]["external_access"] = "deny"
    elif change == "no_reader_host":
        world["config"]["host"] = ""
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
    only_invites = change in ("smtp", "no_reader_host")
    assert (listed.json()["update_unavailable"] is None) is only_invites
    assert world["mail"] == []
    assert world["repo"].list_for_artifact(ARTIFACT_ID) == []


def test_one_inviter_can_send_only_so_many_invitations(world, monkeypatch):
    from app.api import artifact_guests

    monkeypatch.setattr(artifact_guests, "INVITES_PER_INVITER_PER_DAY", 2)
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
    for value in ("Pricing plan", "Analyst"):
        assert value in subject and value in body and value in html
    link = f"https://{HOST}/p/{SHARE}/guest"
    assert re.findall(r"https?://\S+", body) == [link]
    assert set(re.findall(r'href="([^"]+)"', html)) == {link}
    for text in (body, html):
        assert not re.search(r"(?<![#\w])\d{6}\b", text)
        assert "agc_" not in text and "?c=" not in text and "&t=" not in text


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


def test_an_mcp_connector_token_cannot_invite_or_widen_a_guest(world):
    from tests.helpers.auth import mint_mcp_oauth_token

    guest = _invite(world).json()
    connector = {"Authorization": f"Bearer {mint_mcp_oauth_token('analyst1', 'analyst@test.com')}"}
    refused = world["client"].post(PATH, json={"email": "eve@example.org", "name": "Eve"}, headers=connector)
    assert refused.status_code == 403, refused.text
    patched = world["client"].patch(f"{PATH}/{guest['id']}", json={"role": "contribute"}, headers=connector)
    assert patched.status_code == 403, patched.text
    assert [row["email_canonical"] for row in world["repo"].list_for_artifact(ARTIFACT_ID)] == ["ada@example.org"]
    assert world["repo"].get(guest["id"])["level"] == "read"


def test_a_role_and_end_date_change_lands_together_or_not_at_all(world):
    guest = _invite(world, role="contribute").json()
    _sql(world, "UPDATE artifact_guests SET expires_at = now() - interval '1 day' WHERE id = :g", g=guest["id"])
    before = world["repo"].get(guest["id"])
    later = datetime.now(UTC) + timedelta(days=10)

    with pytest.raises(sa.exc.IntegrityError):
        world["repo"].update(guest["id"], level="manage", expires_at=later)
    unchanged = world["repo"].get(guest["id"])
    assert (unchanged["level"], unchanged["live"], unchanged["generation"]) == (
        "contribute",
        False,
        before["generation"],
    )

    world["audit"].clear()
    both = world["client"].patch(f"{PATH}/{guest['id']}", json={"role": "read", "days": 10}, headers=world["editor"])
    assert both.status_code == 200, both.text
    after = world["repo"].get(guest["id"])
    assert (after["level"], after["live"]) == ("read", True)
    assert after["generation"] == before["generation"] + 1
    updates = [row for row in world["audit"] if row["action"] == "artifact.guest.update"]
    assert len(updates) == 1 and {"level", "expires_at"} <= set(updates[0]["params"])


def test_changes_to_existing_guests_follow_their_own_availability(world):
    guest = _invite(world).json()
    world["smtp"] = False
    listed = world["client"].get(PATH, headers=world["editor"]).json()
    assert listed["invite_unavailable"]["code"] == "smtp_not_configured"
    assert listed["update_unavailable"] is None
    assert (
        world["client"].patch(f"{PATH}/{guest['id']}", json={"role": "contribute"}, headers=world["editor"]).status_code
        == 200
    )
    _sql(world, "UPDATE artifacts SET data_mode = 'shared' WHERE id = :a")
    listed = world["client"].get(PATH, headers=world["editor"]).json()
    assert listed["update_unavailable"]["code"] == "artifact_live_data"
    refused = world["client"].patch(f"{PATH}/{guest['id']}", json={"role": "read"}, headers=world["editor"])
    assert refused.status_code == 409 and refused.json()["detail"]["error"] == "artifact_live_data"
    assert world["client"].delete(f"{PATH}/{guest['id']}", headers=world["editor"]).status_code == 204


def test_one_address_gets_only_so_many_invitations_and_a_refused_request_uses_no_quota(world, monkeypatch):
    from app.api import artifact_guests

    monkeypatch.setattr(artifact_guests, "INVITES_PER_RECIPIENT_PER_DAY", 2)
    assert _invite(world, "not an address").status_code == 422
    assert _invite(world, "bob@example.org").status_code == 201
    assert _invite(world, "BOB@example.org").status_code == 201
    limited = _invite(world, "bob@example.org")
    assert limited.status_code == 429
    assert len(world["mail"]) == 2
    assert _invite(world, "carol@example.org").status_code == 201


def test_an_artifact_page_still_loads_when_guest_availability_cannot_be_read(monkeypatch):
    from app.artifacts.page_context import _guest_context

    monkeypatch.setattr("app.switches.switch_value", lambda name: True)

    def broken():
        raise RuntimeError("database down")

    monkeypatch.setattr("src.repositories.artifact_guests_repo", broken)
    assert _guest_context({"id": "pub_x"}) == {"guests_enabled": False}


def test_member_composers_learn_what_live_guests_can_read(world):
    artifact = {"id": ARTIFACT_ID, "comments_visible": True}
    assert guests.guest_visibility(artifact) is None
    guest = _invite(world).json()
    assert guests.guest_visibility(artifact) == "all"
    assert guests.guest_visibility({**artifact, "comments_visible": False}) == "own"
    world["client"].delete(f"{PATH}/{guest['id']}", headers=world["editor"])
    assert guests.guest_visibility(artifact) is None


def test_the_review_page_tells_members_what_live_guests_can_read_and_never_guests_or_anonymous(world):
    from types import SimpleNamespace

    from app.api.artifacts_reader import _member_guest_note, _member_guest_visibility
    from app.artifacts import pages

    artifact = {"id": ARTIFACT_ID, "comments_visible": True}
    member = SimpleNamespace(artifact=artifact, actor={"id": "analyst1"}, guest=None)
    anonymous = SimpleNamespace(artifact=artifact, actor=None, guest=None)
    assert _member_guest_note(member) is None
    _invite(world)
    guest = SimpleNamespace(artifact=artifact, actor=None, guest=object())
    assert _member_guest_visibility(member) == "all"
    assert _member_guest_visibility(guest) is None and _member_guest_visibility(anonymous) is None
    note = _member_guest_note(member)
    assert note == guests.guest_discussion_note("all")
    shown = pages.review_page(SHARE, "Pricing plan", version=1, comments_open=True, signed_in=True, guest_note=note)
    assert shown.count("data-guest-note") == 1 and html.escape(note) in shown
    hidden = pages.review_page(SHARE, "Pricing plan", version=1, comments_open=True, signed_in=True)
    assert "data-guest-note" not in hidden


def test_two_invitations_racing_for_the_last_slot_cannot_both_get_it(world):
    import threading
    from datetime import UTC as _UTC

    from src.repositories.artifact_guests_pg import GuestInviteLimitReached

    with world["engine"].begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, owner_user_id, title, created_at, updated_at) "
                "VALUES ('pub_guest_inv2', 'shareGuestInv2', 'owner-i', 'Other', now(), now())"
            )
        )
    later = datetime.now(_UTC) + timedelta(days=5)
    barrier = threading.Barrier(2)
    results: list[str] = []

    def invite(artifact_id: str, email: str):
        barrier.wait()
        try:
            world["repo"].invite(
                guest_id=f"agu_race_{artifact_id}",
                artifact_id=artifact_id,
                email=email,
                display_name="Racer",
                level="read",
                expires_at=later,
                invited_by="analyst1",
                daily_limits=(1, 100, 100),
            )
            results.append("granted")
        except GuestInviteLimitReached:
            results.append("refused")

    threads = [
        threading.Thread(target=invite, args=(ARTIFACT_ID, "r1@example.org")),
        threading.Thread(target=invite, args=("pub_guest_inv2", "r2@example.org")),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert sorted(results) == ["granted", "refused"]
    with world["engine"].connect() as conn:
        logged = conn.execute(
            sa.text("SELECT count(*) FROM artifact_guest_invites WHERE invited_by = 'analyst1'")
        ).scalar()
        guests_made = conn.execute(
            sa.text("SELECT count(*) FROM artifact_guests WHERE display_name = 'Racer'")
        ).scalar()
    assert (logged, guests_made) == (1, 1)


def test_an_inviter_at_their_limit_drains_no_one_elses_quota(world, monkeypatch):
    from app.api import artifact_guests

    monkeypatch.setattr(artifact_guests, "INVITES_PER_INVITER_PER_DAY", 2)
    monkeypatch.setattr(artifact_guests, "INVITES_PER_ARTIFACT_PER_DAY", 3)
    assert _invite(world, "g1@example.org").status_code == 201
    assert _invite(world, "g2@example.org").status_code == 201
    for index in range(150):
        assert _invite(world, f"x{index}@example.org").status_code == 429
    assert _invite(world, "g3@example.org", as_="admin").status_code == 201
    assert _invite(world, "g4@example.org", as_="admin").status_code == 429


def test_a_refused_invitation_takes_nothing_and_re_invitations_count(world, monkeypatch):
    from app.api import artifact_guests

    monkeypatch.setattr(artifact_guests, "INVITES_PER_INVITER_PER_DAY", 3)
    monkeypatch.setattr(artifact_guests, "INVITES_PER_RECIPIENT_PER_DAY", 1)
    assert _invite(world, "bob@example.org").status_code == 201
    for _ in range(5):
        assert _invite(world, "bob@example.org").status_code == 429
    assert _invite(world, "carol@example.org").status_code == 201
    assert _invite(world, "dave@example.org").status_code == 201
    assert _invite(world, "erin@example.org").status_code == 429
    with world["engine"].connect() as conn:
        logged = conn.execute(sa.text("SELECT count(*) FROM artifact_guest_invites")).scalar()
    assert logged == 3
    assert {row["email_canonical"] for row in world["repo"].list_for_artifact(ARTIFACT_ID)} == {
        "bob@example.org",
        "carol@example.org",
        "dave@example.org",
    }


def test_purging_an_artifact_does_not_give_its_inviter_their_invitations_back(world, monkeypatch):
    from app.api import artifact_guests

    monkeypatch.setattr(artifact_guests, "INVITES_PER_INVITER_PER_DAY", 2)
    assert _invite(world, "p1@example.org").status_code == 201
    assert _invite(world, "p2@example.org").status_code == 201
    with world["engine"].begin() as conn:
        conn.execute(sa.text("DELETE FROM artifacts WHERE id = :a"), {"a": ARTIFACT_ID})
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, owner_user_id, title, created_at, updated_at) "
                "VALUES ('pub_guest_inv3', 'shareGuestInv3', 'owner-i', 'Next', now(), now())"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO artifact_user_grants (artifact_id, user_id, level, assigned_by, assigned_at) "
                "VALUES ('pub_guest_inv3', 'analyst1', 'manage', 'owner-i', now())"
            )
        )
    refused = world["client"].post(
        "/api/artifacts/pub_guest_inv3/guests",
        json={"email": "p3@example.org", "name": "P"},
        headers=world["editor"],
    )
    assert refused.status_code == 429, refused.text
    assert world["repo"].list_for_artifact("pub_guest_inv3") == []


def test_extending_adds_days_to_the_stored_end_and_stops_at_the_limit(world):
    guest = _invite(world).json()
    url = f"{PATH}/{guest['id']}"
    _sql(
        world, "UPDATE artifact_guests SET expires_at = now() + interval '10 days 1 hour' WHERE id = :g", g=guest["id"]
    )
    before = world["repo"].get(guest["id"])
    extended = world["client"].patch(url, json={"extend_days": 30}, headers=world["editor"])
    assert extended.status_code == 200, extended.text
    after = world["repo"].get(guest["id"])
    assert after["expires_at"] - before["expires_at"] == timedelta(days=30)
    assert after["generation"] == before["generation"]

    _sql(world, "UPDATE artifact_guests SET expires_at = now() + interval '350 days' WHERE id = :g", g=guest["id"])
    capped = world["client"].patch(url, json={"extend_days": 30}, headers=world["editor"])
    assert capped.status_code == 200, capped.text
    end = datetime.fromisoformat(capped.json()["expires_at"])
    assert end <= datetime.now(UTC) + timedelta(days=guests.MAX_INVITATION_DAYS)
    assert end > datetime.now(UTC) + timedelta(days=guests.MAX_INVITATION_DAYS - 1)

    _sql(world, "UPDATE artifact_guests SET expires_at = now() - interval '3 days' WHERE id = :g", g=guest["id"])
    ended = world["repo"].get(guest["id"])
    revived = world["client"].patch(url, json={"extend_days": 30}, headers=world["editor"])
    assert revived.status_code == 200, revived.text
    again = world["repo"].get(guest["id"])
    assert again["live"] and again["generation"] == ended["generation"] + 1
    assert timedelta(days=29) < again["expires_at"] - datetime.now(UTC) <= timedelta(days=30)

    both = world["client"].patch(url, json={"days": 5, "extend_days": 5}, headers=world["editor"])
    assert both.status_code == 422


def test_any_invitation_prunes_old_invitation_rows_of_every_inviter(world):
    _sql(
        world,
        "INSERT INTO artifact_guest_invites (artifact_id, invited_by, email_canonical, created_at) "
        "VALUES ('pub_gone', 'someone-else', 'old@example.org', now() - interval '3 days'), "
        "('pub_gone', 'someone-else', 'recent@example.org', now() - interval '1 day')",
    )
    assert _invite(world).status_code == 201
    with world["engine"].connect() as conn:
        left = conn.execute(
            sa.text("SELECT email_canonical FROM artifact_guest_invites WHERE invited_by = 'someone-else'")
        ).scalars()
        assert sorted(left) == ["recent@example.org"]

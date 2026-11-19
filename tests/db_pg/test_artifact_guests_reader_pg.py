from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from html import unescape

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from src.artifacts import guests
from src.artifacts.guests import challenge_key as REAL_CHALLENGE_KEY

pytestmark = pytest.mark.pg_only

HOST = "hub.agnes.example.com"
BASE_URL = f"https://{HOST}"
ORIGIN = {"origin": BASE_URL}
SHARE = "shareGuestR1"
ARTIFACT_ID = "pub_guest_r1"
KEY = b"r" * 48
GUEST_COOKIE = "__Host-pub_guest"


@pytest.fixture
def world(pg_engine_at_head, monkeypatch):
    from app import switches
    from src.repositories.artifact_guests_pg import ArtifactGuestsPgRepository
    from src.repositories.artifacts_pg import ArtifactsPgRepository

    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO users (id, email, name, created_at) VALUES ('owner-r', 'owner-r@example.com', 'Owner', now())"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, owner_user_id, title, created_at, updated_at) "
                "VALUES (:a, :s, 'owner-r', 'Report', now(), now())"
            ),
            {"a": ARTIFACT_ID, "s": SHARE},
        )
    state = {"on": True, "smtp": True, "mail": [], "audit": []}
    artifacts = ArtifactsPgRepository(pg_engine_at_head)
    guest_repo = ArtifactGuestsPgRepository(pg_engine_at_head)
    config = {"enabled": True, "host": HOST, "external_access": "allow", "default_visibility": "instance"}
    real = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name: state["on"] if name in (guests.ROLLOUT_SWITCH, guests.KILL_SWITCH) else real(name),
    )
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: config)
    monkeypatch.setenv("PUBLIC_URL", "https://agnes.example.com")
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: artifacts)
    monkeypatch.setattr("src.repositories.artifact_guests_repo", lambda: guest_repo)
    monkeypatch.setattr("src.artifacts.guests.challenge_key", lambda: KEY)
    monkeypatch.setattr("app.auth._common.smtp_configured", lambda: state["smtp"])
    monkeypatch.setattr(
        "app.auth._common.send_smtp_email", lambda to, subject, body, html=None: state["mail"].append((to, body))
    )
    monkeypatch.setattr("app.api.artifacts_guest.log_safe", lambda **row: state["audit"].append(row))
    monkeypatch.setattr("src.audit_helpers.log_safe", lambda **row: state["audit"].append(row))
    monkeypatch.setattr("app.api.artifacts_guest.UNIFORM_RESPONSE_SECONDS", 0)
    monkeypatch.setattr("app.api.artifacts_guest._under_limits", lambda *args: True)
    state["artifact"] = artifacts.get(ARTIFACT_ID)
    state["engine"] = pg_engine_at_head
    state["config"] = config
    state["guest_repo"] = guest_repo
    state["artifacts_repo"] = artifacts
    return state


@pytest.fixture
def client(shared_app, world, tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return TestClient(shared_app, base_url=BASE_URL)


def _invite(email: str, *, artifact_id: str = ARTIFACT_ID, level: str = "read", name: str = "Ada") -> dict:
    return guests.invite_guest(
        {"id": artifact_id, "status": "draft", "data_mode": "none"},
        email=email,
        display_name=name,
        level=level,
        expires_at=datetime.now(UTC) + timedelta(days=30),
        actor_user_id="owner-r",
    )


def _csrf(page) -> str:
    found = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
    assert found, page.status_code
    return unescape(found.group(1))


def _state(page) -> str | None:
    found = re.search(r'data-guest-state="([^"]+)"', page.text)
    return found.group(1) if found else None


def _field(page, name: str) -> str | None:
    found = re.search(rf'name="{name}" value="([^"]*)"', page.text)
    return unescape(found.group(1)) if found else None


def _request_code(client, email: str, share: str = SHARE):
    csrf = _csrf(client.get(f"/p/{share}/guest"))
    return client.post(f"/p/{share}/guest/code", data={"email": email, "csrf_token": csrf}, headers=ORIGIN)


def _sent(world, email: str) -> tuple[str, str, str]:
    to, body = world["mail"][-1]
    assert to == email
    code = re.search(r"is (\d{6})", body).group(1)
    link = re.search(r"https://\S+/guest/link\?c=(agc_[0-9a-f]+)&t=([A-Za-z0-9_-]+)", body)
    return code, link.group(1), link.group(2)


def _sign_in(client, world, email: str = "ada@example.org") -> str:
    _request_code(client, email)
    code, _cid, _token = _sent(world, email)
    csrf = _csrf(client.get(f"/p/{SHARE}/guest"))
    signed = client.post(
        f"/p/{SHARE}/guest/verify",
        data={"email": email, "code": code, "csrf_token": csrf},
        headers=ORIGIN,
        follow_redirects=False,
    )
    assert signed.status_code == 303
    return csrf


def _without_csrf(text: str) -> str:
    return re.sub(r'name="csrf_token" value="[^"]+"', "", text)


def _admin(seeded_app) -> dict:
    return {"Authorization": f"Bearer {seeded_app['admin_token']}"}


def test_every_guest_route_answers_404_while_the_switch_is_off(client, world):
    world["on"] = False
    assert client.get(f"/p/{SHARE}/guest").status_code == 404
    assert client.get(f"/p/{SHARE}/guest/link", params={"c": "x", "t": "y"}).status_code == 404
    for tail in ("code", "verify", "link", "signout"):
        assert client.post(f"/p/{SHARE}/guest/{tail}", data={}, headers=ORIGIN).status_code == 404
    assert world["mail"] == []


def test_the_answer_is_the_same_for_an_invited_an_unknown_and_a_removed_address(client, world):
    _invite("invited@example.org")
    removed = _invite("removed@example.org")
    guests.revoke_guest(str(removed["id"]), actor_user_id="owner-r")
    answers = {email: _request_code(client, email) for email in ("invited@example.org", "unknown@example.org")}
    answers["removed@example.org"] = _request_code(client, "removed@example.org")
    shapes = {
        (r.status_code, _without_csrf(r.text).replace(email, "EMAIL"), r.headers.get("cache-control"))
        for email, r in answers.items()
    }
    assert len(shapes) == 1 and next(iter(shapes))[0] == 200
    assert all(_state(r) == "code" for r in answers.values())
    assert [to for to, _ in world["mail"]] == ["invited@example.org"]
    csrf = _csrf(client.get(f"/p/{SHARE}/guest"))
    world["smtp"] = False
    refused = {
        client.post(f"/p/{SHARE}/guest/code", data={"email": email, "csrf_token": csrf}, headers=ORIGIN).status_code
        for email in ("invited@example.org", "unknown@example.org")
    }
    assert refused == {503}
    assert len(world["mail"]) == 1
    code, _challenge_id, token = _sent(world, "invited@example.org")
    assert all(code not in repr(row) and token not in repr(row) for row in world["audit"])


def test_opening_the_link_does_not_sign_in_and_the_confirm_button_does(client, world):
    _invite("ada@example.org")
    _request_code(client, "ada@example.org")
    _code, challenge_id, token = _sent(world, "ada@example.org")
    for _ in range(2):
        page = client.get(f"/p/{SHARE}/guest/link", params={"c": challenge_id, "t": token})
        assert page.status_code == 200 and _state(page) == "confirm-link"
        assert _field(page, "c") == challenge_id and _field(page, "t") == token
        assert GUEST_COOKIE not in page.headers.get("set-cookie", "")
        assert page.headers["cache-control"] == "no-store"
        assert page.headers["referrer-policy"] == "no-referrer"
    assert client.head(f"/p/{SHARE}/guest/link", params={"c": challenge_id, "t": token}).status_code in (200, 405)
    assert client.cookies.get(GUEST_COOKIE) is None
    forged = client.post(
        f"/p/{SHARE}/guest/link", data={"c": challenge_id, "t": token, "csrf_token": "x"}, headers=ORIGIN
    )
    assert forged.status_code == 403
    unbound = client.post(
        f"/p/{SHARE}/guest/link",
        data={"c": challenge_id, "t": token, "csrf_token": client.cookies.get("__Host-pub_csrf")},
        headers={"origin": "null"},
    )
    assert unbound.status_code == 403
    elsewhere = client.post(
        f"/p/{SHARE}/guest/link",
        data={"c": challenge_id, "t": token, "csrf_token": _csrf(page)},
        headers={"origin": "https://evil.example.com"},
    )
    assert elsewhere.status_code == 403
    signed = client.post(
        f"/p/{SHARE}/guest/link",
        data={"c": challenge_id, "t": token, "csrf_token": _csrf(page)},
        headers={"origin": "null"},
        follow_redirects=False,
    )
    assert signed.status_code == 303 and signed.headers["location"] == f"/p/{SHARE}"
    assert client.cookies.get(GUEST_COOKIE)
    status = client.get(f"/p/{SHARE}/guest")
    assert _state(status) == "guest" and f'action="/p/{SHARE}/guest/signout"' in status.text
    again = client.get(f"/p/{SHARE}/guest/link", params={"c": challenge_id, "t": token})
    assert _state(again) == "dead-link" and _field(again, "c") is None


def test_a_guest_cookie_never_reads_as_a_member_and_sign_out_clears_only_it(client, world):
    from app.auth.pat_resolver import GENERAL_AUTH_TOKEN_TYPES
    from src.artifacts.secrets import GUEST_TOKEN_TYPE, read_viewer_claims

    _invite("ada@example.org")
    _request_code(client, "ada@example.org")
    code, _cid, _token = _sent(world, "ada@example.org")
    csrf = _csrf(client.get(f"/p/{SHARE}/guest"))
    wrong = client.post(
        f"/p/{SHARE}/guest/verify",
        data={"email": "ada@example.org", "code": f"{(int(code) + 1) % 1_000_000:06d}", "csrf_token": csrf},
        headers=ORIGIN,
    )
    assert wrong.status_code == 400 and client.cookies.get(GUEST_COOKIE) is None
    ok = client.post(
        f"/p/{SHARE}/guest/verify",
        data={"email": "ada@example.org", "code": code, "csrf_token": csrf},
        headers=ORIGIN,
        follow_redirects=False,
    )
    assert ok.status_code == 303
    token = client.cookies.get(GUEST_COOKIE)
    assert GUEST_TOKEN_TYPE not in GENERAL_AUTH_TOKEN_TYPES
    assert read_viewer_claims(token, HOST) is None
    meta = client.get(f"/p/{SHARE}/meta", headers={"accept": "application/json"})
    assert meta.status_code == 200 and meta.json()["your_level"] == "read"

    client.cookies.set("__Host-pub_session", "member-session", domain=HOST)
    out = client.post(f"/p/{SHARE}/guest/signout", data={"csrf_token": csrf}, headers=ORIGIN)
    assert out.status_code == 200 and _state(out) == "signed-out"
    assert client.cookies.get(GUEST_COOKIE) is None
    assert client.cookies.get("__Host-pub_session") == "member-session"
    client.cookies.delete("__Host-pub_session", domain=HOST)
    client.cookies.set(GUEST_COOKIE, token, domain=HOST)
    assert _state(client.get(f"/p/{SHARE}/guest")) == "email"


def test_a_member_session_wins_over_a_guest_cookie(client, world, monkeypatch):
    from app.artifacts import guest_auth

    _invite("ada@example.org")
    _sign_in(client, world)
    assert _state(client.get(f"/p/{SHARE}/guest")) == "guest"
    monkeypatch.setattr(
        guest_auth,
        "_viewer_user",
        lambda request, host: {"id": "member-1"} if request.cookies.get("__Host-pub_session") else None,
    )
    client.cookies.set("__Host-pub_session", "member-session", domain=HOST)
    assert _state(client.get(f"/p/{SHARE}/guest")) == "member"


def test_an_accepted_request_is_padded_to_the_floor_and_a_refused_one_is_not(client, world, monkeypatch):
    from app.api import artifacts_guest

    pads: list[float] = []

    async def record_pad(seconds: float) -> None:
        pads.append(seconds)

    _invite("ada@example.org")
    csrf = _csrf(client.get(f"/p/{SHARE}/guest"))
    monkeypatch.setattr(artifacts_guest, "_pad", record_pad)
    monkeypatch.setattr(artifacts_guest, "_held_until", lambda started: 0.75)
    held = client.post(f"/p/{SHARE}/guest/code", data={"email": "ada@example.org", "csrf_token": csrf}, headers=ORIGIN)
    assert held.status_code == 200 and pads == [0.75]
    forged = client.post(f"/p/{SHARE}/guest/code", data={"email": "ada@example.org", "csrf_token": "x"}, headers=ORIGIN)
    assert forged.status_code == 403 and pads == [0.75]
    monkeypatch.setattr(artifacts_guest, "_under_limits", lambda *args: False)
    limited = client.post(
        f"/p/{SHARE}/guest/code", data={"email": "ada@example.org", "csrf_token": csrf}, headers=ORIGIN
    )
    assert limited.status_code == 429 and pads == [0.75]


def test_the_floor_pads_to_the_next_whole_step(monkeypatch):
    import types

    from app.api import artifacts_guest

    monkeypatch.setattr(artifacts_guest, "UNIFORM_RESPONSE_SECONDS", 1.0)
    monkeypatch.setattr(artifacts_guest, "time", types.SimpleNamespace(monotonic=lambda: 101.25))
    assert artifacts_guest._held_until(101.25) == pytest.approx(1.0)
    assert artifacts_guest._held_until(101.0) == pytest.approx(0.75)
    assert artifacts_guest._held_until(100.0) == pytest.approx(0.75)


def test_a_queued_sign_in_email_is_not_sent_after_the_guest_was_removed(client, world):
    from app.api import artifacts_guest

    guest = _invite("ada@example.org")
    _request_code(client, "ada@example.org")
    code, challenge_id, _token = _sent(world, "ada@example.org")
    guests.revoke_guest(str(guest["id"]), actor_user_id="owner-r")
    artifacts_guest._send_code("ada@example.org", "Report", code, "https://link", challenge_id)
    assert len(world["mail"]) == 1


def test_an_admin_ends_every_guest_session_from_the_main_origin(client, world, seeded_app):
    _invite("ada@example.org")
    _sign_in(client, world)
    assert _state(client.get(f"/p/{SHARE}/guest")) == "guest"
    main = seeded_app["client"]
    path = "/api/admin/artifact-guests/end-sessions"
    assert main.post(path, headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"}).status_code == 403
    ended = main.post(path, headers=_admin(seeded_app))
    assert ended.status_code == 200, ended.text
    assert _state(client.get(f"/p/{SHARE}/guest")) == "email"
    assert any(row["action"] == "artifact.guest.sessions_invalidated" for row in world["audit"])


def test_an_admin_can_end_every_guest_session_while_guests_are_switched_off(client, world, seeded_app):
    _invite("ada@example.org")
    _sign_in(client, world)
    world["on"] = False
    before = world["guest_repo"].current_epoch()
    ended = seeded_app["client"].post("/api/admin/artifact-guests/end-sessions", headers=_admin(seeded_app))
    assert ended.status_code == 200, ended.text
    assert ended.json()["epoch"] == world["guest_repo"].current_epoch() > before
    world["on"] = True
    assert _state(client.get(f"/p/{SHARE}/guest")) == "email"


def test_a_sign_out_that_cannot_be_recorded_keeps_the_cookie_and_does_not_claim_success(client, world, monkeypatch):
    _invite("ada@example.org")
    csrf = _sign_in(client, world)
    token = client.cookies.get(GUEST_COOKIE)

    def broken(guest_id, generation):
        raise RuntimeError("database down")

    monkeypatch.setattr(world["guest_repo"], "end_session", broken)
    failed = client.post(f"/p/{SHARE}/guest/signout", data={"csrf_token": csrf}, headers=ORIGIN)
    assert failed.status_code == 503 and _state(failed) != "signed-out"
    assert client.cookies.get(GUEST_COOKIE) == token
    assert not any(row["action"] == "artifact.guest.sign_out" for row in world["audit"])


def test_a_sign_out_form_of_another_document_leaves_the_current_guest_session_alone(client, world):
    other_share, other_id = "shareGuestR2", "pub_guest_r2"
    with world["engine"].begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, owner_user_id, title, created_at, updated_at) "
                "VALUES (:a, :s, 'owner-r', 'Other', now(), now())"
            ),
            {"a": other_id, "s": other_share},
        )
    _invite("ada@example.org")
    guests.invite_guest(
        {"id": other_id, "share_id": other_share, "status": "draft", "data_mode": "none"},
        email="ada@example.org",
        display_name="Ada",
        level="read",
        expires_at=datetime.now(UTC) + timedelta(days=30),
        actor_user_id="owner-r",
    )
    csrf = _sign_in(client, world)
    page = client.get(f"/p/{other_share}/guest")
    client.post(
        f"/p/{other_share}/guest/code", data={"email": "ada@example.org", "csrf_token": _csrf(page)}, headers=ORIGIN
    )
    code, _cid, _token = _sent(world, "ada@example.org")
    signed = client.post(
        f"/p/{other_share}/guest/verify",
        data={"email": "ada@example.org", "code": code, "csrf_token": _csrf(page)},
        headers=ORIGIN,
        follow_redirects=False,
    )
    assert signed.status_code == 303
    other_token = client.cookies.get(GUEST_COOKIE)

    stale = client.post(f"/p/{SHARE}/guest/signout", data={"csrf_token": csrf}, headers=ORIGIN)
    assert stale.status_code == 200 and _state(stale) == "signed-out"
    assert client.cookies.get(GUEST_COOKIE) == other_token
    assert _state(client.get(f"/p/{other_share}/guest")) == "guest"
    assert not any(row["action"] == "artifact.guest.sign_out" for row in world["audit"])


def test_signing_out_ends_the_session_for_a_copied_cookie_too(client, world):
    _invite("ada@example.org")
    csrf = _sign_in(client, world)
    token = client.cookies.get(GUEST_COOKIE)
    out = client.post(f"/p/{SHARE}/guest/signout", data={"csrf_token": csrf}, headers=ORIGIN)
    assert out.status_code == 200 and _state(out) == "signed-out"
    client.cookies.set(GUEST_COOKIE, token, domain=HOST)
    assert _state(client.get(f"/p/{SHARE}/guest")) == "email"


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


def test_rotating_the_sign_in_key_ends_unused_codes_and_never_returns_the_key(client, world, seeded_app, monkeypatch):
    vault = _Vault()
    monkeypatch.setattr("src.repositories.system_secrets_repo", lambda: vault)
    monkeypatch.setattr("src.artifacts.guests.challenge_key", REAL_CHALLENGE_KEY)
    _invite("ada@example.org")
    _request_code(client, "ada@example.org")
    old_code, _cid, _token = _sent(world, "ada@example.org")
    old_key = vault.rows[guests.VAULT_KEY_NAME]

    rotated = seeded_app["client"].post("/api/admin/artifact-guests/challenge-key/rotate", headers=_admin(seeded_app))
    assert rotated.status_code == 200 and rotated.json() == {"rotated": True}
    new_key = vault.rows[guests.VAULT_KEY_NAME]
    assert new_key != old_key and new_key not in rotated.text and old_key not in rotated.text
    assert all(new_key not in repr(row) and old_key not in repr(row) for row in world["audit"])
    assert any(row["action"] == "artifact.guest.challenge_key_rotate" for row in world["audit"])

    csrf = _csrf(client.get(f"/p/{SHARE}/guest"))
    stale = client.post(
        f"/p/{SHARE}/guest/verify",
        data={"email": "ada@example.org", "code": old_code, "csrf_token": csrf},
        headers=ORIGIN,
    )
    assert stale.status_code == 400 and client.cookies.get(GUEST_COOKIE) is None
    _sign_in(client, world)
    assert client.cookies.get(GUEST_COOKIE)


def test_every_variant_of_a_sign_in_link_is_redacted_in_access_logs():
    from app.logging_config import redact_secret_path

    for path in (
        "/p/s/guest/link?c=agc_1&t=SECRET",
        "/p/s/guest/link/?c=agc_1&t=SECRET",
        "/p/s/guest%2Flink?t=SECRET",
        "/p/s/GUEST/link/extra?t=SECRET",
        "/p/s/guest//link?t=SECRET",
        "/p/s/gu%65st/link?t=SECRET",
        "/p/s/gu%2565st/LINK?t=SECRET",
        "/p/s/guest/link%3Ft=SECRET",
    ):
        assert "SECRET" not in redact_secret_path(path), path


@pytest.fixture
def doc(world, pg_engine_at_head, monkeypatch):
    from app.instance_config import artifacts_limits
    from src.artifacts.service import ArtifactsService
    from src.repositories.artifact_comments_pg import ArtifactCommentsPgRepository
    from tests.artifacts.fakes import FakeObjectStore

    comments = ArtifactCommentsPgRepository(pg_engine_at_head)
    svc = ArtifactsService(
        repo=world["artifacts_repo"],
        comments_repo=comments,
        store=FakeObjectStore(),
        limits=artifacts_limits(),
        config={"enabled": True, "host": HOST, "external_access": "allow"},
    )
    created = svc.create(
        actor={"id": "owner-r"},
        title=None,
        content={"markdown": "# Plan\n\nThe plan for next year.\n"},
        visibility="instance",
        instance_audience="shared",
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )
    owner = {"id": "owner-r", "level": "owner"}
    svc.update_settings(actor=owner, artifact_id=created["id"], comments_open=True, form_responses=True)
    monkeypatch.setattr("src.repositories.artifact_comments_repo", lambda: comments)
    monkeypatch.setattr("src.artifacts.service.service", lambda: svc)
    monkeypatch.setattr("app.api.artifacts_reader.log_safe", lambda **row: world["audit"].append(row))
    world.update(svc=svc, doc=svc.repo.get(created["id"]), owner=owner)
    return world


def _signed_in_guest(client, world, email: str, *, level: str, name: str = "Ada") -> dict:
    artifact = world["doc"]
    guest = _invite(email, artifact_id=str(artifact["id"]), level=level, name=name)
    share = str(artifact["share_id"])
    _request_code(client, email, share)
    code, _cid, _token = _sent(world, email)
    csrf = _csrf(client.get(f"/p/{share}/guest"))
    signed = client.post(
        f"/p/{share}/guest/verify",
        data={"email": email, "code": code, "csrf_token": csrf},
        headers=ORIGIN,
        follow_redirects=False,
    )
    assert signed.status_code == 303, signed.text
    return guest


def _comment(client, world, body: str, **extra):
    share = world["doc"]["share_id"]
    return client.post(f"/p/{share}/comments", json={"body": body, **extra}, headers=ORIGIN)


def _principal(guest: dict):
    epoch = guests.admit()
    row = guests._repo().get(str(guest["id"]))
    return guests.principal_for(row, session_id="s-test", epoch=int(epoch or 0))


def test_a_guest_reader_cannot_comment_or_answer_a_form_even_with_comments_open(client, doc):
    from src.artifacts.errors import ArtifactError

    guest = _signed_in_guest(client, doc, "reader@example.org", level="read")
    share = doc["doc"]["share_id"]
    assert doc["doc"]["comments_open"] is True
    refused = _comment(client, doc, "hello")
    assert refused.status_code == 403, refused.text
    answer = client.post(f"/p/{share}/responses", json={"body": "my answer"}, headers=ORIGIN)
    assert answer.status_code == 403, answer.text
    listed = client.get(f"/p/{share}/comments").json()
    assert listed["may_comment"] is False and listed["threads"] == []
    with pytest.raises(ArtifactError) as service_refusal:
        doc["svc"].create_comment(
            actor=guests.guest_actor(_principal(guest)), artifact_id=doc["doc"]["id"], body="direct"
        )
    assert service_refusal.value.status == 403


def test_a_guest_commenter_comment_is_named_as_a_guest_and_never_anyone_elses_own(client, doc):
    from src.artifacts.errors import ArtifactError

    _signed_in_guest(client, doc, "ada@example.org", level="contribute")
    share = doc["doc"]["share_id"]
    created = _comment(client, doc, "a guest note")
    assert created.status_code == 201, created.text
    member_thread = doc["svc"].create_comment(actor=doc["owner"], artifact_id=doc["doc"]["id"], body="owner note")
    answer = client.post(f"/p/{share}/responses", json={"body": "my answer"}, headers=ORIGIN)
    assert answer.status_code == 201, answer.text
    threads = {t["id"]: t for t in client.get(f"/p/{share}/comments").json()["threads"]}
    mine = threads[created.json()["id"]]
    assert mine["author_name"] == "Ada (guest)" and mine["mine"] is True
    assert threads[member_thread["id"]]["mine"] is False
    stored = doc["svc"].comments.get_thread(created.json()["id"])
    assert stored["author_user_id"] is None and stored["author_guest_id"]
    member = {"id": "member-x", "level": "contribute"}
    doc["svc"].update_settings(actor=doc["owner"], artifact_id=doc["doc"]["id"], comments_visible=False)
    seen_by_member = doc["svc"].list_comments(actor=member, artifact_id=doc["doc"]["id"])
    assert seen_by_member["scope"] == "own" and seen_by_member["data"] == []
    with pytest.raises(ArtifactError):
        doc["svc"].delete_thread(actor=member, artifact_id=doc["doc"]["id"], thread_id=created.json()["id"])
    audited = [row for row in doc["audit"] if row.get("action") == "artifact.comment.create"]
    assert audited and all(row["user_id"] is None and row["params"]["guest_id"] for row in audited)
    assert any(row["params"].get("origin") == "form" for row in audited)


def test_with_comments_hidden_a_guest_sees_only_their_own_threads(client, doc):
    other = _invite("bo@example.org", artifact_id=doc["doc"]["id"], level="contribute", name="Bo")
    doc["svc"].create_comment(actor=guests.guest_actor(_principal(other)), artifact_id=doc["doc"]["id"], body="bo")
    doc["svc"].create_comment(actor=doc["owner"], artifact_id=doc["doc"]["id"], body="owner")
    doc["svc"].update_settings(actor=doc["owner"], artifact_id=doc["doc"]["id"], comments_visible=False)
    _signed_in_guest(client, doc, "ada@example.org", level="contribute")
    own = _comment(client, doc, "mine")
    listed = client.get(f"/p/{doc['doc']['share_id']}/comments").json()
    assert listed["scope"] == "own"
    assert [t["id"] for t in listed["threads"]] == [own.json()["id"]]
    assert listed["counts"]["open"] == 1


def test_a_guest_cannot_mention_people_or_search_for_them(client, doc):
    _signed_in_guest(client, doc, "ada@example.org", level="contribute")
    share = doc["doc"]["share_id"]
    assert _comment(client, doc, "hi @Owner", mentions=["owner-r"]).status_code == 403
    assert client.get(f"/p/{share}/comments/mentionable", params={"q": "own"}).status_code == 403
    assert _comment(client, doc, "plain", mentions=[]).status_code == 201


def test_guest_comments_create_no_follow_and_send_no_email_to_the_guest(client, doc, monkeypatch):
    from app.worker import kinds_artifact_replies
    from src.artifacts import service as service_module

    follows: list[dict] = []
    jobs: list[tuple[str, list[str]]] = []
    monkeypatch.setattr(service_module, "follow_participants", lambda conn, **kw: follows.append(kw))
    monkeypatch.setattr(kinds_artifact_replies, "emails_enabled", lambda: True)
    monkeypatch.setattr(
        kinds_artifact_replies, "enqueue_reply_jobs", lambda reply_id, ids: jobs.append((reply_id, ids))
    )
    _signed_in_guest(client, doc, "ada@example.org", level="contribute")
    share = doc["doc"]["share_id"]
    guest_thread = _comment(client, doc, "guest thread").json()["id"]
    member_thread = doc["svc"].create_comment(actor=doc["owner"], artifact_id=doc["doc"]["id"], body="owner")
    assert follows, "a member comment follows its author"
    follows.clear()
    reply = client.post(f"/p/{share}/comments/{member_thread['id']}/replies", json={"body": "re"}, headers=ORIGIN)
    assert reply.status_code == 201, reply.text
    assert follows == []
    assert jobs[-1][1] == ["owner-r"]
    doc["svc"].reply(actor=doc["owner"], artifact_id=doc["doc"]["id"], thread_id=guest_thread, body="thanks")
    assert jobs[-1][1] == []
    assert kinds_artifact_replies._sender_name(doc["svc"].comments.get_reply(reply.json()["id"])) == "Ada (guest)"


def test_a_guest_removed_after_authorisation_cannot_commit_a_comment_or_reply(doc):
    from src.artifacts.errors import ArtifactError

    guest = _invite("ada@example.org", artifact_id=doc["doc"]["id"], level="contribute")
    actor = guests.guest_actor(_principal(guest))
    thread = doc["svc"].create_comment(actor=actor, artifact_id=doc["doc"]["id"], body="before")
    guests.revoke_guest(str(guest["id"]), actor_user_id="owner-r")
    with pytest.raises(ArtifactError) as created:
        doc["svc"].create_comment(actor=actor, artifact_id=doc["doc"]["id"], body="after")
    with pytest.raises(ArtifactError) as replied:
        doc["svc"].reply(actor=actor, artifact_id=doc["doc"]["id"], thread_id=thread["id"], body="after")
    assert created.value.status == replied.value.status == 403
    rows = doc["svc"].comments.list_threads(doc["doc"]["id"])
    assert [t["body"] for t in rows] == ["before"] and rows[0]["replies"] == []


def test_a_guest_page_carries_no_live_data_token_presence_engagement_or_chat(client, doc, monkeypatch):
    from app.api import artifacts_reader

    def _no_token(*args, **kwargs):
        raise AssertionError("a guest must not get a data token")

    monkeypatch.setattr(artifacts_reader, "mint_data_token", _no_token)
    monkeypatch.setattr(artifacts_reader, "_agent_may_read", lambda ctx: True)
    monkeypatch.setattr(artifacts_reader, "_reader_may_chat", lambda ctx, request: True)
    monkeypatch.setattr("app.artifacts.presence.script_tag", lambda *a, **k: '<script src="/_static/presence.js">')
    monkeypatch.setattr(artifacts_reader.engagement, "link_open", lambda artifact: True)
    monkeypatch.setattr(
        artifacts_reader.engagement,
        "mint_visit",
        lambda *a, **k: ("tok", {"report_seconds": 5, "idle_seconds": 5}),
    )
    _signed_in_guest(client, doc, "ada@example.org", level="contribute")
    share = doc["doc"]["share_id"]
    for path in (f"/p/{share}", f"/p/{share}/guest/frame"):
        page = client.get(path)
        assert page.status_code == 200, (path, page.text[:300])
        for marker in ("presence.js", "engagement.js", "/chat?artifact"):
            assert marker not in page.text, (path, marker)
    chrome = client.get(f"/p/{share}", headers={"accept": "text/html", "sec-fetch-dest": "document"})
    assert _state(chrome) == "guest"


def test_a_member_session_wins_over_a_guest_cookie_when_commenting(client, doc, monkeypatch):
    from app.artifacts import guest_auth, reader_auth

    _signed_in_guest(client, doc, "ada@example.org", level="contribute")

    def _member(request, host):
        return {"id": "owner-r", "name": "Owner"} if request.headers.get("x-member") else None

    monkeypatch.setattr(reader_auth, "_viewer_user", _member)
    monkeypatch.setattr(guest_auth, "_viewer_user", _member)
    monkeypatch.setattr(reader_auth, "reader_level", lambda user, artifact: "owner")
    share = doc["doc"]["share_id"]
    created = client.post(f"/p/{share}/comments", json={"body": "as member"}, headers={**ORIGIN, "x-member": "1"})
    assert created.status_code == 201, created.text
    stored = doc["svc"].comments.get_thread(created.json()["id"])
    assert stored["author_user_id"] == "owner-r" and stored["author_guest_id"] is None


def test_a_guest_downgraded_to_reader_cannot_withdraw_or_delete_their_own_thread(client, doc):
    _signed_in_guest(client, doc, "ada@example.org", level="contribute")
    share = doc["doc"]["share_id"]
    thread_id = _comment(client, doc, "mine").json()["id"]
    _signed_in_guest(client, doc, "ada@example.org", level="read")
    withdrawn = client.post(f"/p/{share}/comments/{thread_id}/status", json={"status": "dismissed"}, headers=ORIGIN)
    assert withdrawn.status_code == 403, withdrawn.text
    assert client.delete(f"/p/{share}/comments/{thread_id}", headers=ORIGIN).status_code == 403
    stored = doc["svc"].comments.get_thread(thread_id)
    assert stored is not None and stored["status"] == "open"


def test_a_guest_write_rechecks_external_access_and_waits_for_a_kill_switch(doc, monkeypatch):
    import threading
    import time

    from app.instance_config import artifacts_config
    from src.artifacts.errors import ArtifactError

    guest = _invite("ada@example.org", artifact_id=doc["doc"]["id"], level="contribute")
    actor = guests.guest_actor(_principal(guest))
    artifacts_config()["external_access"] = "deny"
    with pytest.raises(ArtifactError) as denied:
        doc["svc"].create_comment(actor=actor, artifact_id=doc["doc"]["id"], body="after deny")
    assert denied.value.status == 403
    artifacts_config()["external_access"] = "allow"

    principal = _principal(guest)
    bumped = threading.Event()

    def _bump() -> None:
        guests.invalidate_all_guest_sessions(actor_user_id=None, reason="test")
        bumped.set()

    with doc["engine"].begin() as conn:
        guests.require_live_in(conn, principal, need_comment=True)
        holder = conn.execute(sa.text("SELECT pg_backend_pid()")).scalar_one()
        worker = threading.Thread(target=_bump)
        worker.start()
        deadline = time.monotonic() + 15
        blocked = 0
        while not blocked and time.monotonic() < deadline and not bumped.is_set():
            with doc["engine"].connect() as watcher:
                blocked = watcher.execute(
                    sa.text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE wait_event_type = 'Lock' AND :holder = ANY(pg_blocking_pids(pid))"
                    ),
                    {"holder": holder},
                ).scalar_one()
        assert blocked, "the epoch bump must wait on the lock held by the in-flight guest write"
        assert not bumped.is_set()
    worker.join(10)
    assert bumped.is_set()
    with pytest.raises(ArtifactError) as stale:
        doc["svc"].create_comment(actor=guests.guest_actor(principal), artifact_id=doc["doc"]["id"], body="late")
    assert stale.value.status == 403
    assert doc["svc"].comments.list_threads(doc["doc"]["id"]) == []


def test_guest_reads_count_as_readers_and_never_as_anonymous(doc):
    from src.repositories.artifact_reads_pg import ArtifactReadsPgRepository

    reads = ArtifactReadsPgRepository(doc["engine"])
    artifact_id = doc["doc"]["id"]
    ada = _invite("ada@example.org", artifact_id=artifact_id)
    bo = _invite("bo@example.org", artifact_id=artifact_id, name="Bo")
    for guest in (ada, bo, ada):
        reads.record(artifact_id=artifact_id, version_number=1, guest_id=str(guest["id"]))
    reads.record(artifact_id=artifact_id, version_number=1, user_id="owner-r")
    summary = reads.summary(artifact_id)
    assert (summary["readers"], summary["anonymous"], summary["total"]) == (3, 0, 3)
    assert {row["guest_id"] for row in reads.list(artifact_id)} == {str(ada["id"]), str(bo["id"]), None}


def test_guest_activity_is_its_own_product_event_kind_live_and_in_backfill(client, doc, monkeypatch):
    from datetime import datetime as _dt

    from src.product_events import backfill, emit
    from src.product_events.schema import ACTOR_KINDS
    from src.repositories.artifact_reads_pg import ArtifactReadsPgRepository

    recorded: list[dict] = []
    monkeypatch.setattr(emit, "record", lambda event, **kw: recorded.append({"event": event, **kw}))
    guest = _signed_in_guest(client, doc, "ada@example.org", level="contribute")
    assert "guest" in ACTOR_KINDS
    assert _comment(client, doc, "hello").status_code == 201
    assert client.get(f"/p/{doc['doc']['share_id']}").status_code == 200
    by_event = {row["event"]: row for row in recorded}
    for name in ("artifact.commented", "artifact.opened"):
        assert by_event[name]["actor"] is None and by_event[name]["actor_kind"] == "guest", name
    live_key = by_event["artifact.opened"]["source_ref"][1]
    assert f":guest-{guest['id']}:" in live_key

    ArtifactReadsPgRepository(doc["engine"]).record(
        artifact_id=doc["doc"]["id"], version_number=1, guest_id=str(guest["id"])
    )
    start, end = _dt(2000, 1, 1, tzinfo=UTC), datetime.now(UTC) + timedelta(minutes=1)
    with doc["engine"].connect() as conn:
        opened = list(backfill.artifact_reads_builder(conn, start, end))
        commented = list(backfill.artifact_comments_builder(conn, start, end))
    assert [e["actor_kind"] for e in opened] == ["guest"]
    assert opened[0]["source_ref"][1].split(":")[1] == f"guest-{guest['id']}"
    assert [e["actor_kind"] for e in commented] == ["guest"]


def test_a_guest_never_gets_the_space_map(client, doc, monkeypatch):
    from app.artifacts import space_map_reader
    from app.artifacts.reader_auth import ReaderContext

    guest = _signed_in_guest(client, doc, "ada@example.org", level="contribute")
    monkeypatch.setattr("src.artifacts.space_map.map_enabled", lambda: True)
    monkeypatch.setattr("src.artifacts.space_map.require_map_enabled", lambda: None)
    assert client.get(f"/p/{doc['doc']['share_id']}/map").status_code == 404

    def _untouched():
        raise AssertionError("a guest's map must not read any artifact")

    monkeypatch.setattr("src.repositories.artifacts_repo", _untouched)
    ctx = ReaderContext(artifact=doc["doc"], level="contribute", guest=_principal(guest))
    assert space_map_reader.project(None, ctx, native=True) is None
    assert space_map_reader.script(None, ctx) == b""


def test_a_feed_event_of_a_guest_comment_names_the_guest(doc):
    from src.artifacts import feed

    guest = _invite("ada@example.org", artifact_id=doc["doc"]["id"], level="contribute")
    event = {
        "event_id": "e1",
        "position": 1,
        "kind": "comment",
        "audience": "followers",
        "actor_user_id": None,
        "actor_agent_id": None,
        "thread_id": "t1",
        "comment_id": "t1",
        "detail": {"comment_action": "created", "author_guest_id": str(guest["id"])},
        "created_at": datetime.now(UTC),
    }
    shaped = feed._shape(event, doc["doc"])
    assert shaped["actor_user_id"] is None
    assert shaped["detail"]["author_guest_name"] == "Ada (guest)"


def test_the_guest_sign_out_buttons_sign_out_directly(client, doc):
    share = doc["doc"]["share_id"]
    for path in (f"/p/{share}", f"/p/{share}/review"):
        _signed_in_guest(client, doc, "ada@example.org", level="contribute")
        page = client.get(path, headers={"accept": "text/html", "sec-fetch-dest": "document"})
        assert page.status_code == 200, (path, page.text[:300])
        assert page.headers["referrer-policy"] == "same-origin"
        action = _marked(page, "data-guest-signout", "action")
        out = client.post(action, data={"csrf_token": _csrf(page)}, headers=ORIGIN)
        assert out.status_code == 200 and _state(out) == "signed-out", (path, out.text[:300])
        assert client.cookies.get(GUEST_COOKIE) is None


def _data_answer(client, share: str, page) -> int:
    found = re.search(r'data-token="([^"]+)"', page.text)
    bearer = found.group(1) if found else "no-token"
    return client.get(f"/p/{share}/data", headers={"authorization": f"Bearer {bearer}"}).status_code


def test_only_a_guest_commenter_frame_carries_the_form_helper_and_never_a_data_token(client, doc):
    share = doc["doc"]["share_id"]
    _signed_in_guest(client, doc, "ada@example.org", level="contribute")
    frame = client.get(f"/p/{share}/guest/frame")
    assert frame.status_code == 200, frame.text[:300]
    assert 'data-form-responses="1"' in frame.text
    assert _data_answer(client, share, frame) == 403
    _signed_in_guest(client, doc, "ada@example.org", level="read")
    frame = client.get(f"/p/{share}/guest/frame")
    assert frame.status_code == 200, frame.text[:300]
    assert 'data-form-responses="1"' not in frame.text
    assert _data_answer(client, share, frame) == 403


def test_an_export_names_guest_authors_without_their_address_or_id(doc):
    import os
    import zipfile

    from src.artifacts import transfer_export

    guest = _invite("ada@example.org", artifact_id=doc["doc"]["id"], level="contribute")
    actor = guests.guest_actor(_principal(guest))
    thread = doc["svc"].create_comment(actor=actor, artifact_id=doc["doc"]["id"], body="guest thread")
    doc["svc"].reply(actor=actor, artifact_id=doc["doc"]["id"], thread_id=thread["id"], body="guest reply")
    result = transfer_export.build_export(
        repo=doc["svc"].repo,
        store=doc["svc"].store,
        artifact_id=doc["doc"]["id"],
        base_url="https://agnes.example.com",
        agnes_version="test",
        readable=lambda _row: True,
    )
    try:
        with zipfile.ZipFile(result.path) as archive:
            text = "\n".join(
                archive.read(name).decode("utf-8", "replace")
                for name in archive.namelist()
                if name.endswith((".json", ".md"))
            )
    finally:
        transfer_export.remove_export(result.path, result.lock)
        assert not os.path.exists(result.path)
    assert text.count("Ada (guest)") >= 2
    assert "ada@example.org" not in text and str(guest["id"]) not in text


NAVIGATE = {"accept": "text/html", "sec-fetch-dest": "document"}


def _marked(page, marker: str, attribute: str) -> str:
    found = re.search(rf"<[^>]*{re.escape(marker)}[^>]*>", page.text)
    assert found, (marker, page.text[:400])
    value = re.search(rf'{attribute}="([^"]+)"', found.group(0))
    assert value, found.group(0)
    return unescape(value.group(1))


def _followed_review(client, page):
    review = client.get(_marked(page, "data-guest-comments", "href"))
    assert review.status_code == 200, review.text[:300]
    frame = client.get(_marked(review, 'id="rv-frame"', "src"))
    assert frame.status_code == 200, frame.text[:300]
    return review, frame


def test_the_guest_chrome_points_comments_at_the_page_or_version_being_read(state_backend, client, doc, monkeypatch):
    from app import switches
    from src.artifacts.pages import ArtifactPagesService

    if state_backend != "pg":
        pytest.skip("Artifact pages are Postgres-only (A3 ratchet)")

    current = switches.switch_value
    spaces = {"artifact_knowledge_spaces", "artifact_space_reader"}
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name in spaces else current(name))
    svc, owner, artifact_id = doc["svc"], doc["owner"], doc["doc"]["id"]
    svc.submit_version(
        actor=owner,
        artifact_id=artifact_id,
        content={"markdown": "# Plan\n\nThe second home version.\n"},
        note=None,
        base_version=1,
        title=None,
        design_system_ref=None,
    )
    pages_svc = ArtifactPagesService(svc)
    page_id = pages_svc.create(actor=owner, artifact_id=artifact_id, title="Notes", markdown="Notes first revision")[
        "id"
    ]
    pages_svc.publish(
        actor=owner, artifact_id=artifact_id, page_id=page_id, markdown="Notes second revision", base_version=1
    )
    _signed_in_guest(client, doc, "ada@example.org", level="contribute")
    share = doc["doc"]["share_id"]

    review, frame = _followed_review(client, client.get(f"/p/{share}/pages/{page_id}/v/1", headers=NAVIGATE))
    assert (_marked(review, "data-page", "data-page"), _marked(review, "data-page", "data-revision")) == (page_id, "1")
    assert "Notes first revision" in frame.text

    review, frame = _followed_review(client, client.get(f"/p/{share}/pages/{page_id}", headers=NAVIGATE))
    assert (_marked(review, "data-page", "data-page"), _marked(review, "data-page", "data-revision")) == (page_id, "2")
    assert "Notes second revision" in frame.text

    _review, frame = _followed_review(client, client.get(f"/p/{share}/v/1", headers=NAVIGATE))
    assert "The plan for next year." in frame.text and "second home version" not in frame.text


def test_a_guest_choosing_the_reader_keeps_that_choice_for_the_page(client, doc):
    _signed_in_guest(client, doc, "ada@example.org", level="read")
    share = str(doc["doc"]["share_id"])
    chose = client.get(f"/p/{share}?reader=1&utm_source=mail", headers=NAVIGATE, follow_redirects=False)
    assert chose.status_code == 302, chose.text[:300]
    assert chose.headers["location"] == f"/p/{share}?utm_source=mail"
    cookie = chose.headers.get("set-cookie", "")
    assert f"pub_stay_{share}=" in cookie
    assert "max-age=1800" in cookie.lower()
    assert chose.headers.get("cache-control") == "no-store"


def test_only_a_guest_commenter_chrome_keeps_drafts_and_only_with_form_responses_and_guests_on(client, doc):
    share = str(doc["doc"]["share_id"])
    artifact_id = str(doc["doc"]["id"])
    guest = _signed_in_guest(client, doc, "ada@example.org", level="contribute")
    page = client.get(f"/p/{share}", headers=NAVIGATE)
    assert page.status_code == 200, page.text[:300]
    reader = f'data-draft-reader="g:{guest["id"]}"'
    assert page.text.count(reader) == 2
    assert 'data-draft-page=""' in page.text
    assert 'id="gr-draft"' in page.text
    assert "/_static/guest-drafts.js" in page.text
    version = re.search(r'data-draft-version="(\d+)"', page.text).group(1)
    frame_src = unescape(_marked(page, 'id="gr-frame"', "src"))
    assert f"v={version}&" in frame_src and "latest=1" in frame_src
    frame = client.get(frame_src)
    assert f'data-version="{version}"' in frame.text and f'data-share="{share}"' in frame.text
    load = re.search(r'data-draft-load="([0-9a-f]{32})"', page.text).group(1)
    assert f"dl={load}" in frame_src
    assert f'data-draft-load="{load}"' in frame.text
    for bad in ("", "&dl=NOTHEX", "&dl=" + "a" * 31):
        other = client.get(f"/p/{share}/guest/frame?v={version}{bad}").text
        assert 'data-form-responses="1"' in other and "data-draft-load" not in other

    guest = _signed_in_guest(client, doc, "ada@example.org", level="read")
    page = client.get(f"/p/{share}", headers=NAVIGATE)
    assert page.text.count(f'data-draft-reader="g:{guest["id"]}"') == 1
    assert 'id="gr-draft"' not in page.text
    assert "/_static/guest-drafts.js" in page.text

    guest = _signed_in_guest(client, doc, "ada@example.org", level="contribute")
    doc["svc"].update_settings(actor=doc["owner"], artifact_id=artifact_id, form_responses=False)
    off = client.get(f"/p/{share}", headers=NAVIGATE).text
    assert off.count(f'data-draft-reader="g:{guest["id"]}"') == 1
    assert "data-draft-version" not in off and 'id="gr-draft"' not in off
    assert "/_static/guest-drafts.js" in off
    review = client.get(f"/p/{share}/review", headers=NAVIGATE).text
    assert f'data-draft-reader="g:{guest["id"]}"' in review and "/_static/guest-drafts.js" in review
    assert 'data-form-responses="1"' not in client.get(f"/p/{share}/guest/frame").text

    doc["svc"].update_settings(actor=doc["owner"], artifact_id=artifact_id, form_responses=True)
    doc["on"] = False
    assert "data-draft-reader" not in client.get(f"/p/{share}", headers=NAVIGATE).text


_WATCH = re.compile(r'<script src="/_static/version-watch\.js"[^>]*>')


def _guest_watch(client, share: str, query: str = "") -> tuple[str, str]:
    page = client.get(f"/p/{share}{query}", headers=NAVIGATE)
    assert page.status_code == 200, page.text[:300]
    tag = _WATCH.search(page.text)
    assert tag is not None, page.text[-600:]
    token = re.search(r' data-watch-token="([^"]*)"', tag.group(0))
    assert token is not None
    return tag.group(0), unescape(token.group(1))


def _watched(client, share: str, token: str):
    return client.get(f"/p/{share}/head", headers={"authorization": f"Bearer {token}", "origin": "null"})


def _revoke(case: dict) -> None:
    guests.revoke_guest(str(case["guest"]["id"]), actor_user_id="owner-r")


def _move_generation(case: dict) -> None:
    guests.end_guest_session(str(case["guest"]["id"]), int(case["guest"]["generation"]))


def _end_reader_session(case: dict) -> None:
    from app.artifacts.reader_auth import end_reader_session
    from src.artifacts.secrets import read_guest_claims

    claims = read_guest_claims(case["client"].cookies.get(GUEST_COOKIE), HOST)
    assert claims is not None
    assert end_reader_session(claims.session_id, claims.expires_s)


def _switch_guests_off(case: dict) -> None:
    case["world"]["on"] = False


def _deny_external_access(case: dict) -> None:
    case["world"]["config"]["external_access"] = "deny"


def _trash(case: dict) -> None:
    world = case["world"]
    with world["engine"].begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET status = 'trashed' WHERE id = :a"), {"a": world["doc"]["id"]})


@pytest.mark.parametrize(
    "end",
    [_revoke, _move_generation, _end_reader_session, _switch_guests_off, _deny_external_access, _trash],
    ids=["revoked", "generation_moved", "session_ended", "guests_off", "external_access_denied", "trashed"],
)
def test_a_guest_watch_follows_new_versions_while_live_and_stops_when_access_ends(client, doc, end):
    svc, owner, artifact_id = doc["svc"], doc["owner"], doc["doc"]["id"]
    share = str(doc["doc"]["share_id"])
    guest = _signed_in_guest(client, doc, "ada@example.org", level="read")
    tag, token = _guest_watch(client, share, "?refresh=auto")
    assert 'data-guest="1"' in tag and "data-screen" not in tag
    assert _watched(client, share, token).json() == {"head_version": 1}

    svc.submit_version(
        actor=owner,
        artifact_id=artifact_id,
        content={"markdown": "# Plan\n\nThe second version.\n"},
        note=None,
        base_version=1,
        title=None,
        design_system_ref=None,
    )
    moved = _watched(client, share, token)
    assert (moved.status_code, moved.json()) == (200, {"head_version": 2})

    end({"client": client, "world": doc, "guest": guest})
    refused = _watched(client, share, token)
    assert refused.status_code in (403, 404)
    assert "head_version" not in refused.text


def test_a_guest_watch_stops_when_only_the_kill_switch_is_off(client, doc, monkeypatch):
    from app import switches

    share = str(doc["doc"]["share_id"])
    _signed_in_guest(client, doc, "ada@example.org", level="contribute")
    _tag, token = _guest_watch(client, share)
    assert _watched(client, share, token).status_code == 200

    current = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: False if name == guests.KILL_SWITCH else current(name))
    assert _watched(client, share, token).status_code == 403


def test_a_guest_watch_token_names_the_guest_session_and_ends_with_it(client, doc):
    from src.artifacts.secrets import read_guest_claims, read_watch_token

    share = str(doc["doc"]["share_id"])
    _signed_in_guest(client, doc, "ada@example.org", level="read")
    _tag, token = _guest_watch(client, share)
    session = read_guest_claims(client.cookies.get(GUEST_COOKIE), HOST)
    claims = read_watch_token(token)
    assert session is not None and claims is not None
    assert claims["knd"] == "g" and not claims.get("sub")
    assert (claims["gst"]["gsid"], claims["gst"]["gen"]) == (session.session_id, session.generation)
    assert int(claims["exp"]) <= session.expires_s


@pytest.fixture
def drafts(doc, pg_engine_at_head, monkeypatch):
    from src.repositories.artifact_reader_drafts_pg import ArtifactReaderDraftsPgRepository
    from src.repositories.artifact_response_receipts_pg import ArtifactResponseReceiptsPgRepository

    repo = ArtifactReaderDraftsPgRepository(pg_engine_at_head)
    receipts = ArtifactResponseReceiptsPgRepository(pg_engine_at_head)
    monkeypatch.setattr("src.repositories.artifact_reader_drafts_repo", lambda: repo)
    monkeypatch.setattr("src.repositories.artifact_response_receipts_repo", lambda: receipts)
    doc["drafts"] = repo
    doc["receipts"] = receipts
    return doc


def _field_entry(value: str, rev: int, *, at: int = 1000, deleted: bool = False) -> dict:
    return {"v": value, "rev": rev, "at": at, "deleted": deleted}


def _drafts_guest(client, world, email: str, **kwargs) -> dict:
    guest = _signed_in_guest(client, world, email, **kwargs)
    client.headers["X-Agnes-Draft-Reader"] = f"g:{guest['id']}"
    return guest


def _put(client, share: str, fields: dict, version: int = 1, **query):
    path = f"/p/{share}/drafts/{version}"
    return client.put(path, params=query or None, json={"fields": fields}, headers=ORIGIN)


def _draft_rows(world) -> list[dict]:
    with world["engine"].connect() as conn:
        return [
            dict(row)
            for row in conn.execute(
                sa.text(
                    "SELECT version_number, page_key, reader_kind, reader_id, fields, updated_at "
                    "FROM artifact_reader_drafts"
                )
            ).mappings()
        ]


def test_a_guest_commenter_keeps_answers_for_their_account_and_a_resent_put_is_idempotent(client, drafts):
    share = str(drafts["doc"]["share_id"])
    guest = _drafts_guest(client, drafts, "ada@example.org", level="contribute")
    fields = {"f:i:notes": _field_entry("my plan", 1), "f:i:empty": _field_entry("", 1)}
    first = _put(client, share, fields)
    assert first.status_code == 200, first.text
    assert first.json() == {"acked": {"f:i:notes": 1, "f:i:empty": 1}}
    written = _draft_rows(drafts)
    again = _put(client, share, fields)
    assert again.json() == first.json()
    assert _draft_rows(drafts) == written
    stored = client.get(f"/p/{share}/drafts/1").json()
    assert stored["fields"]["f:i:notes"] == {"v": "my plan", "rev": 1, "at": 1000, "deleted": False}
    assert stored["fields"]["f:i:empty"]["v"] == ""
    listed = client.get(f"/p/{share}/drafts").json()
    assert listed == {
        "data": [{"version": 1, "page": "", "fields": 1, "updated_at": listed["data"][0]["updated_at"]}],
        "has_more": False,
        "next_cursor": None,
    }
    saves = [row for row in drafts["audit"] if row.get("action") == "artifact.reader_draft.save"]
    assert any(row["params"].get("guest_id") == guest["id"] and row["params"].get("kept") == 2 for row in saves)
    assert "my plan" not in repr(drafts["audit"])


def test_the_latest_edit_wins_per_field_and_fields_not_sent_are_left_alone(client, drafts):
    share = str(drafts["doc"]["share_id"])
    _drafts_guest(client, drafts, "ada@example.org", level="contribute")
    laptop = _put(client, share, {"q": _field_entry("laptop", 5), "kept": _field_entry("laptop only", 1)})
    assert laptop.json() == {"acked": {"q": 5, "kept": 1}}
    phone = _put(client, share, {"q": _field_entry("phone", 1, at=2000), "other": _field_entry("phone only", 1)})
    assert phone.json() == {"acked": {"q": 1, "other": 1}}
    cleared = _put(client, share, {"other": _field_entry("", 2, at=3000)})
    assert cleared.json() == {"acked": {"other": 2}}
    fields = client.get(f"/p/{share}/drafts/1").json()["fields"]
    assert fields["q"] == {"v": "phone", "rev": 1, "at": 2000, "deleted": False}
    assert fields["kept"]["v"] == "laptop only"
    assert fields["other"] == {"v": "", "rev": 2, "at": 3000, "deleted": False}


def test_an_older_autosave_arriving_after_a_newer_one_is_acked_but_keeps_the_newer_answer(client, drafts):
    share = str(drafts["doc"]["share_id"])
    _drafts_guest(client, drafts, "ada@example.org", level="contribute")
    newer = _put(client, share, {"q": _field_entry("typed before leaving", 3, at=3000)})
    assert newer.json() == {"acked": {"q": 3}}
    older = _put(client, share, {"q": _field_entry("autosaved earlier", 2, at=2000)})
    assert older.json() == {"acked": {"q": 2}}
    stored = client.get(f"/p/{share}/drafts/1").json()["fields"]["q"]
    assert stored == {"v": "typed before leaving", "rev": 3, "at": 3000, "deleted": False}


def test_an_offline_edit_older_than_the_kept_one_does_not_overwrite_it(client, drafts):
    share = str(drafts["doc"]["share_id"])
    _drafts_guest(client, drafts, "ada@example.org", level="contribute")
    assert _put(client, share, {"q": _field_entry("newer elsewhere", 1, at=5000)}).status_code == 200
    offline = _put(client, share, {"q": _field_entry("typed offline earlier", 9, at=1000)})
    assert offline.json() == {"acked": {"q": 9}}
    assert client.get(f"/p/{share}/drafts/1").json()["fields"]["q"]["v"] == "newer elsewhere"
    later = _put(client, share, {"q": _field_entry("typed offline later", 10, at=6000)})
    assert later.json() == {"acked": {"q": 10}}
    assert client.get(f"/p/{share}/drafts/1").json()["fields"]["q"]["v"] == "typed offline later"


def test_discarding_removes_the_kept_row(client, drafts):
    share = str(drafts["doc"]["share_id"])
    _drafts_guest(client, drafts, "ada@example.org", level="contribute")
    assert _put(client, share, {"q": _field_entry("draft", 1)}).json()["acked"] == {"q": 1}
    gone = client.delete(f"/p/{share}/drafts/1", headers=ORIGIN)
    assert gone.status_code == 204
    assert _draft_rows(drafts) == []
    assert client.get(f"/p/{share}/drafts/1").json()["fields"] == {}
    assert client.get(f"/p/{share}/drafts").json()["data"] == []
    assert client.delete(f"/p/{share}/drafts/1", headers=ORIGIN).status_code == 204
    removed = [
        row["params"].get("removed") for row in drafts["audit"] if row.get("action") == "artifact.reader_draft.discard"
    ]
    assert True in removed and False in removed


def test_concurrent_puts_on_one_row_lose_no_field(client, drafts):
    import threading

    from src.artifacts import reader_drafts

    guest = _drafts_guest(client, drafts, "ada@example.org", level="contribute")
    artifact_id = str(drafts["doc"]["id"])
    reader = reader_drafts.Reader(kind="g", id=str(guest["id"]))
    principal = _principal(guest)
    repo = drafts["drafts"]
    results: list = []
    with drafts["engine"].begin() as held:
        repo.lock_in(held, artifact_id, 1, "", "g", reader.id)
        other = threading.Thread(
            target=lambda: results.append(
                reader_drafts.save(
                    artifact_id,
                    1,
                    "",
                    reader,
                    {"b": reader_drafts.Entry(v="second", rev=1, at=1.0, deleted=False)},
                    guest=principal,
                )
            )
        )
        other.start()
        other.join(0.5)
        assert other.is_alive()
        repo.write_in(
            held, artifact_id, 1, "", "g", reader.id, {"a": {"v": "first", "rev": 1, "at": 1, "deleted": False}}
        )
    other.join(10)
    assert results and results[0]["acked"] == {"b": 1}
    stored = repo.get(artifact_id, 1, "", "g", reader.id)["fields"]
    assert {key: entry["v"] for key, entry in stored.items()} == {"a": "first", "b": "second"}


def test_a_guest_revoked_mid_request_writes_nothing_and_revocation_removes_their_drafts(client, drafts, monkeypatch):
    from src.artifacts import reader_drafts

    share = str(drafts["doc"]["share_id"])
    guest = _drafts_guest(client, drafts, "ada@example.org", level="contribute")
    assert _put(client, share, {"kept": _field_entry("kept", 1)}).status_code == 200
    real = reader_drafts._require_live

    def revoke_first(conn, *args, **kwargs):
        with drafts["engine"].begin() as other:
            other.execute(
                sa.text("UPDATE artifact_guests SET revoked_at = now(), generation = generation + 1 WHERE id = :g"),
                {"g": guest["id"]},
            )
        return real(conn, *args, **kwargs)

    monkeypatch.setattr(reader_drafts, "_require_live", revoke_first)
    refused = _put(client, share, {"late": _field_entry("late", 1)})
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"] == "access_ended"
    assert [set(row["fields"]) for row in _draft_rows(drafts)] == [{"kept"}]
    monkeypatch.setattr(reader_drafts, "_require_live", real)
    guests.revoke_guest(str(guest["id"]), actor_user_id="owner-r")
    assert _draft_rows(drafts) == []


def test_drafts_are_refused_with_guests_off_form_responses_off_or_for_a_guest_reader(client, drafts):
    share = str(drafts["doc"]["share_id"])
    artifact_id = str(drafts["doc"]["id"])
    _drafts_guest(client, drafts, "reader@example.org", level="read")
    assert _put(client, share, {"q": _field_entry("x", 1)}).status_code == 403
    _drafts_guest(client, drafts, "ada@example.org", level="contribute")
    drafts["svc"].update_settings(actor=drafts["owner"], artifact_id=artifact_id, form_responses=False)
    off = _put(client, share, {"q": _field_entry("x", 1)})
    assert off.status_code == 409 and off.json()["error"] == "form_responses_disabled"
    assert client.get(f"/p/{share}/drafts").status_code == 409
    drafts["svc"].update_settings(actor=drafts["owner"], artifact_id=artifact_id, form_responses=True)
    drafts["on"] = False
    assert _put(client, share, {"q": _field_entry("x", 1)}).status_code in (401, 403, 404)
    assert client.get(f"/p/{share}/drafts/1").status_code in (401, 403, 404)
    drafts["on"] = True
    assert _draft_rows(drafts) == []


def test_the_reader_is_only_the_signed_in_one_and_never_sees_another_readers_answers(client, drafts):
    share = str(drafts["doc"]["share_id"])
    ada = _drafts_guest(client, drafts, "ada@example.org", level="contribute")
    written = client.put(
        f"/p/{share}/drafts/1",
        params={"reader": "u:owner-r", "reader_id": "someone"},
        json={"fields": {"q": _field_entry("ada's", 1)}, "reader": "g:other", "reader_kind": "u"},
        headers=ORIGIN,
    )
    assert written.status_code == 200, written.text
    assert [(row["reader_kind"], row["reader_id"]) for row in _draft_rows(drafts)] == [("g", str(ada["id"]))]
    _drafts_guest(client, drafts, "bob@example.org", level="contribute", name="Bob")
    assert client.get(f"/p/{share}/drafts/1").json()["fields"] == {}
    assert client.get(f"/p/{share}/drafts").json()["data"] == []
    assert client.get(f"/p/{share}/drafts/1", params={"reader": f"g:{ada['id']}"}).json()["fields"] == {}


def test_oversized_or_too_many_fields_and_unavailable_versions_are_refused_before_saving(client, drafts):
    share = str(drafts["doc"]["share_id"])
    _drafts_guest(client, drafts, "ada@example.org", level="contribute")
    big = _put(client, share, {"q": _field_entry("€" * 11000, 1)})
    assert big.status_code == 413 and big.json()["error"] == "draft_too_large"
    many = _put(client, share, {f"k{i}": _field_entry("v", 1) for i in range(201)})
    assert many.status_code == 413
    total = _put(client, share, {f"k{i}": _field_entry("x" * 30000, 1) for i in range(9)})
    assert total.status_code == 413
    assert _put(client, share, {"q": {"v": 3, "rev": 1}}).status_code == 422
    assert _put(client, share, {"q": _field_entry("a\x00b", 1)}).status_code == 422
    assert _put(client, share, {"q": _field_entry("x", 1)}, version=99).json()["error"] == "version_unavailable"
    assert _draft_rows(drafts) == []


def test_old_drafts_are_removed_after_the_retention_days(client, drafts, monkeypatch):
    from src.artifacts import reader_drafts

    share = str(drafts["doc"]["share_id"])
    _drafts_guest(client, drafts, "ada@example.org", level="contribute")
    assert _put(client, share, {"q": _field_entry("old", 1)}).status_code == 200
    with drafts["engine"].begin() as conn:
        conn.execute(sa.text("UPDATE artifact_reader_drafts SET updated_at = now() - interval '31 days'"))
    _drafts_guest(client, drafts, "bob@example.org", level="contribute", name="Bob")
    assert _put(client, share, {"q": _field_entry("fresh", 1)}).status_code == 200
    monkeypatch.setattr("app.instance_config.artifacts_limits", lambda: {"draft_retention_days": 40})
    assert reader_drafts.prune() == {"reader_drafts_pruned": 0}
    assert reader_drafts.prune(30) == {"reader_drafts_pruned": 1}
    assert [row["fields"]["q"]["v"] for row in _draft_rows(drafts)] == ["fresh"]


def test_opening_the_artifact_returns_to_the_older_version_with_unsent_answers(client, drafts, monkeypatch):
    from src.artifacts import reader_drafts

    share = str(drafts["doc"]["share_id"])
    _drafts_guest(client, drafts, "ada@example.org", level="contribute")
    assert _put(client, share, {"q": _field_entry("on version one", 1)}).status_code == 200
    drafts["svc"].submit_version(
        actor=drafts["owner"],
        artifact_id=str(drafts["doc"]["id"]),
        content={"markdown": "# Plan\n\nRevised.\n"},
        note=None,
        base_version=1,
        title=None,
        design_system_ref=None,
    )
    monkeypatch.setattr(reader_drafts, "available", lambda: True)
    page = client.get(f"/p/{share}", headers=NAVIGATE)
    assert page.status_code == 200, page.text[:300]
    assert 'data-draft-version="1"' in page.text
    assert f'href="/p/{share}?latest=1"' in page.text
    latest = client.get(f"/p/{share}?latest=1", headers=NAVIGATE)
    assert 'data-draft-version="2"' in latest.text and 'id="gr-elsewhere"' in latest.text
    older = client.get(f"/p/{share}/v/1", headers=NAVIGATE)
    assert f'href="/p/{share}?latest=1"' in older.text


def test_a_save_that_waits_on_a_row_deleted_meanwhile_still_stores_what_it_acks(client, drafts):
    import threading

    from src.artifacts import reader_drafts

    guest = _drafts_guest(client, drafts, "ada@example.org", level="contribute")
    artifact_id = str(drafts["doc"]["id"])
    reader = reader_drafts.Reader(kind="g", id=str(guest["id"]))
    principal = _principal(guest)
    repo = drafts["drafts"]
    results: list = []
    with drafts["engine"].begin() as held:
        repo.lock_in(held, artifact_id, 1, "", "g", reader.id)
        other = threading.Thread(
            target=lambda: results.append(
                reader_drafts.save(
                    artifact_id,
                    1,
                    "",
                    reader,
                    {"b": reader_drafts.Entry(v="kept", rev=1, at=1.0, deleted=False)},
                    guest=principal,
                )
            )
        )
        other.start()
        other.join(0.5)
        held.execute(sa.text("DELETE FROM artifact_reader_drafts WHERE reader_id = :r"), {"r": reader.id})
    other.join(10)
    assert results and results[0]["acked"] == {"b": 1}
    stored = repo.get(artifact_id, 1, "", "g", reader.id)
    assert stored is not None and stored["fields"]["b"]["v"] == "kept"


def test_a_write_that_finds_no_locked_row_is_refused_as_busy_and_not_acked(drafts):
    from src.artifacts.errors import ArtifactError

    with pytest.raises(ArtifactError) as refused:
        with drafts["engine"].begin() as conn:
            drafts["drafts"].write_in(
                conn,
                str(drafts["doc"]["id"]),
                1,
                "",
                "g",
                "nobody",
                {"a": {"v": "x", "rev": 1, "at": 1, "deleted": False}},
            )
    assert (refused.value.code, refused.value.status) == ("draft_busy", 409)


def test_a_drafts_request_from_a_page_rendered_for_another_reader_is_refused(client, drafts):
    share = str(drafts["doc"]["share_id"])
    ada = _drafts_guest(client, drafts, "ada@example.org", level="contribute")
    assert _put(client, share, {"q": _field_entry("ada's", 1)}).status_code == 200
    _signed_in_guest(client, drafts, "bob@example.org", level="contribute", name="Bob")
    for response in (
        _put(client, share, {"q": _field_entry("ada's, sent with bob's cookie", 2)}),
        client.get(f"/p/{share}/drafts/1"),
        client.get(f"/p/{share}/drafts"),
        client.delete(f"/p/{share}/drafts/1", headers=ORIGIN),
    ):
        assert response.status_code == 409, response.text
        assert response.json()["error"] == "reader_mismatch"
    del client.headers["X-Agnes-Draft-Reader"]
    missing = _put(client, share, {"q": _field_entry("no reader", 1)})
    assert missing.status_code == 409 and missing.json()["error"] == "reader_mismatch"
    rows = _draft_rows(drafts)
    assert [(row["reader_id"], row["fields"]["q"]["v"]) for row in rows] == [(str(ada["id"]), "ada's")]


@pytest.mark.parametrize("name", ["rev", "at"])
def test_a_huge_number_in_a_field_is_refused_as_invalid_not_a_server_error(client, drafts, name):
    share = str(drafts["doc"]["share_id"])
    _drafts_guest(client, drafts, "ada@example.org", level="contribute")
    entry = {"v": "x", "rev": 1, "at": 1, "deleted": False}
    text = json.dumps({"fields": {"q": {**entry, name: 7}}}).replace(f'"{name}": 7', f'"{name}": 1{"0" * 400}')
    response = client.put(f"/p/{share}/drafts/1", content=text, headers={**ORIGIN, "content-type": "application/json"})
    assert response.status_code == 422, response.text
    assert response.json()["error"] == "invalid_draft"
    assert _draft_rows(drafts) == []


def test_deleting_a_user_while_a_save_holds_their_account_leaves_no_kept_answers(drafts):
    import threading

    from src.repositories.users_pg import UsersPgRepository

    with drafts["engine"].begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO users (id, email, name, created_at) VALUES ('leaver-y', 'leaver-y@example.com', 'L', now())"
            )
        )
    repo = drafts["drafts"]
    artifact_id = str(drafts["doc"]["id"])
    failures: list = []

    def remove() -> None:
        try:
            UsersPgRepository(drafts["engine"]).delete("leaver-y")
        except Exception as exc:
            failures.append(exc)

    with drafts["engine"].begin() as held:
        held.execute(sa.text("SELECT active FROM users WHERE id = 'leaver-y' FOR SHARE"))
        deleting = threading.Thread(target=remove)
        deleting.start()
        deleting.join(0.5)
        assert deleting.is_alive()
        repo.lock_in(held, artifact_id, 1, "", "u", "leaver-y")
        repo.write_in(held, artifact_id, 1, "", "u", "leaver-y", {"q": {"v": "x", "rev": 1, "at": 1, "deleted": False}})
    deleting.join(10)
    assert failures == []
    assert _draft_rows(drafts) == []


def test_deleting_a_user_removes_their_kept_answers(drafts):
    from src.repositories.users_pg import UsersPgRepository

    with drafts["engine"].begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO users (id, email, name, created_at) VALUES ('leaver-x', 'leaver@example.com', 'L', now())"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO artifact_reader_drafts (artifact_id, version_number, page_key, reader_kind, reader_id, fields) "
                "VALUES (:a, 1, '', 'u', 'leaver-x', CAST(:f AS jsonb))"
            ),
            {"a": str(drafts["doc"]["id"]), "f": '{"q": {"v": "x", "rev": 1, "at": 1, "deleted": false}}'},
        )
    UsersPgRepository(drafts["engine"]).delete("leaver-x")
    assert _draft_rows(drafts) == []


def test_a_duckdb_instance_never_looks_up_a_version_to_resume(monkeypatch):
    from app.api import artifacts_reader
    from src.artifacts import reader_drafts

    def fail(*_args, **_kwargs):
        raise AssertionError("resume_version reached on DuckDB")

    monkeypatch.setattr("src.repositories.use_pg", lambda: False)
    monkeypatch.setattr(reader_drafts, "resume_version", fail)
    ctx = type("Ctx", (), {"artifact_id": "a1"})()
    assert artifacts_reader._resume_draft_version(ctx, "u:someone", 3) is None


@pytest.fixture
def receipts(drafts):
    return drafts


REF_A = "a" * 32
REF_B = "b" * 32


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:32]


def _answer(client, share: str, *, body: str = "My answer", version=1, **extra):
    return client.post(f"/p/{share}/responses", json={"body": body, "version": version, **extra}, headers=ORIGIN)


def _counts(world) -> dict:
    artifact_id = str(world["doc"]["id"])
    with world["engine"].connect() as conn:
        threads = conn.execute(
            sa.text("SELECT id, version_number FROM artifact_comment_threads WHERE artifact_id = :a ORDER BY id"),
            {"a": artifact_id},
        ).all()
        rows = conn.execute(
            sa.text(
                "SELECT ref, reader_kind, reader_id, version_number, page_key, thread_id, fields "
                "FROM artifact_response_receipts WHERE artifact_id = :a ORDER BY ref"
            ),
            {"a": artifact_id},
        ).mappings()
        found = [dict(row) for row in rows]
        events = conn.execute(
            sa.text("SELECT count(*) FROM artifact_events WHERE artifact_id = :a"), {"a": artifact_id}
        ).scalar()
    return {"threads": [tuple(row) for row in threads], "receipts": found, "events": int(events or 0)}


def _publish_next_version(world, base: int) -> None:
    world["svc"].submit_version(
        actor=world["owner"],
        artifact_id=str(world["doc"]["id"]),
        content={"markdown": f"# Plan\n\nRevision {base + 1}.\n"},
        note=None,
        base_version=base,
        title=None,
        design_system_ref=None,
    )


def test_an_answer_retried_with_its_ref_is_saved_once_and_answers_the_same_thread(client, receipts):
    share = str(receipts["doc"]["share_id"])
    guest = _drafts_guest(client, receipts, "ada@example.org", level="contribute")
    fields = {"f:i:notes": _hash("my plan")}
    first = _answer(client, share, ref=REF_A, fields=fields)
    assert first.status_code == 201, first.text
    saved = _counts(receipts)
    again = _answer(client, share, ref=REF_A, fields=fields)
    assert again.status_code == 200, again.text
    assert again.json()["id"] == first.json()["id"]
    assert _counts(receipts) == saved
    assert [(row["ref"], row["reader_kind"], row["reader_id"], row["thread_id"]) for row in saved["receipts"]] == [
        (REF_A, "g", str(guest["id"]), first.json()["id"])
    ]
    actions = [row.get("action") for row in receipts["audit"]]
    assert "artifact.comment.create" in actions and "artifact.form_response.replay" in actions
    assert "My answer" not in repr(receipts["audit"])


@pytest.mark.parametrize(
    "change",
    [{"body": "Another answer"}, {"fields": {"f:i:notes": _hash("other")}}, {"fields": {}}, {"title": "T"}],
    ids=["body", "fields", "explicit_empty_fields", "title"],
)
def test_one_ref_with_other_content_is_refused_and_creates_nothing(client, receipts, change):
    share = str(receipts["doc"]["share_id"])
    _drafts_guest(client, receipts, "ada@example.org", level="contribute")
    assert _answer(client, share, ref=REF_A).status_code == 201
    saved = _counts(receipts)
    conflict = _answer(client, share, ref=REF_A, **change)
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["error"] == "ref_conflict"
    assert _counts(receipts) == saved


def test_the_second_of_two_requests_with_one_ref_rolls_back_its_thread_and_answers_the_first(
    client, receipts, monkeypatch
):
    from src.artifacts import response_receipts

    share = str(receipts["doc"]["share_id"])
    _drafts_guest(client, receipts, "ada@example.org", level="contribute")
    first = _answer(client, share, ref=REF_A)
    assert first.status_code == 201
    saved = _counts(receipts)
    real = response_receipts._existing
    looked: list = []

    def missed_once(*args):
        looked.append(1)
        return None if len(looked) == 1 else real(*args)

    monkeypatch.setattr(response_receipts, "_existing", missed_once)
    second = _answer(client, share, ref=REF_A)
    assert second.status_code == 200, second.text
    assert second.json()["id"] == first.json()["id"]
    assert len(looked) == 2
    assert _counts(receipts) == saved


def test_concurrent_answers_with_one_ref_make_one_thread(client, receipts):
    import threading

    share = str(receipts["doc"]["share_id"])
    _drafts_guest(client, receipts, "ada@example.org", level="contribute")
    answers: list = []

    def send() -> None:
        answers.append(_answer(client, share, ref=REF_A))

    with receipts["engine"].begin() as held:
        held.execute(sa.text("SELECT 1 FROM artifacts WHERE id = :a FOR UPDATE"), {"a": str(receipts["doc"]["id"])})
        senders = [threading.Thread(target=send) for _ in range(2)]
        for sender in senders:
            sender.start()
        for sender in senders:
            sender.join(0.5)
    for sender in senders:
        sender.join(20)
    assert sorted(answer.status_code for answer in answers) == [200, 201], [a.text for a in answers]
    assert answers[0].json()["id"] == answers[1].json()["id"]
    counted = _counts(receipts)
    assert len(counted["threads"]) == 1 and len(counted["receipts"]) == 1


def test_an_answer_for_a_version_no_longer_live_creates_nothing_but_a_saved_one_still_replays(
    client, receipts, monkeypatch
):
    from src.artifacts import reader_drafts

    share = str(receipts["doc"]["share_id"])
    artifact_id = str(receipts["doc"]["id"])
    _drafts_guest(client, receipts, "ada@example.org", level="contribute")
    _publish_next_version(receipts, 1)
    _publish_next_version(receipts, 2)

    def withdraw(number: int) -> None:
        with receipts["engine"].begin() as conn:
            conn.execute(
                sa.text("UPDATE artifact_versions SET state = 'reserved' WHERE artifact_id = :a AND number = :n"),
                {"a": artifact_id, "n": number},
            )

    saved = _answer(client, share, ref=REF_A, version=1)
    assert saved.status_code == 201, saved.text
    withdraw(1)
    before = _counts(receipts)
    for version in (1, 99):
        gone = _answer(client, share, ref=REF_B, version=version)
        assert gone.status_code == 409, gone.text
        assert gone.json()["error"] == "version_unavailable"
    real = reader_drafts._version_live

    def withdrawn_right_after_the_check(*args):
        real(*args)
        withdraw(2)

    monkeypatch.setattr(reader_drafts, "_version_live", withdrawn_right_after_the_check)
    raced = _answer(client, share, ref=REF_B, version=2)
    monkeypatch.setattr(reader_drafts, "_version_live", real)
    assert raced.status_code == 409, raced.text
    assert raced.json()["error"] == "version_unavailable"
    assert _counts(receipts) == before
    replay = _answer(client, share, ref=REF_A, version=1)
    assert replay.status_code == 200, replay.text
    assert replay.json()["id"] == saved.json()["id"]


def test_an_answer_on_an_older_live_version_stays_on_that_version(client, receipts):
    share = str(receipts["doc"]["share_id"])
    _drafts_guest(client, receipts, "ada@example.org", level="contribute")
    _publish_next_version(receipts, 1)
    older = _answer(client, share, ref=REF_A, version=1)
    assert older.status_code == 201, older.text
    assert older.json()["version_number"] == 1
    counted = _counts(receipts)
    assert [version for _id, version in counted["threads"]] == [1]
    assert [row["version_number"] for row in counted["receipts"]] == [1]
    assert _answer(client, share, version=99).json()["version_number"] == 2


def test_a_kept_field_counts_as_sent_while_it_holds_the_saved_value(client, receipts):
    share = str(receipts["doc"]["share_id"])
    _drafts_guest(client, receipts, "ada@example.org", level="contribute")
    kept = {"a": _field_entry("one", 1), "b": _field_entry("two", 1), "c": _field_entry("", 1)}
    assert _put(client, share, kept).status_code == 200
    assert client.get(f"/p/{share}/drafts").json()["data"][0]["fields"] == 2
    fields = {"a": _hash("one"), "b": _hash("two")}
    assert _answer(client, share, ref=REF_A, fields=fields).status_code == 201
    assert client.get(f"/p/{share}/drafts").json()["data"] == []
    first = client.get(f"/p/{share}/drafts/1").json()
    assert first["sent"] == fields
    assert _put(client, share, {"a": _field_entry("one, edited", 2, at=2000)}).status_code == 200
    assert client.get(f"/p/{share}/drafts").json()["data"][0]["fields"] == 1
    assert _answer(client, share, ref=REF_B, fields={"d": _hash("other form")}).status_code == 201
    assert client.get(f"/p/{share}/drafts").json()["data"][0]["fields"] == 1
    assert _put(client, share, {"a": _field_entry("one", 3, at=3000)}).status_code == 200
    assert client.get(f"/p/{share}/drafts").json()["data"] == []
    later = client.get(f"/p/{share}/drafts/1").json()
    assert later["sent"] == {**fields, "d": _hash("other form")}
    assert later["sent_rev"] > first["sent_rev"]


def test_answers_sent_before_the_tab_closed_read_as_sent_on_another_device(shared_app, client, receipts):
    share = str(receipts["doc"]["share_id"])
    guest = _drafts_guest(client, receipts, "ada@example.org", level="contribute")
    assert _put(client, share, {"a": _field_entry("one", 1)}).status_code == 200
    assert _answer(client, share, ref=REF_A, fields={"a": _hash("one")}).status_code == 201
    other = TestClient(shared_app, base_url=BASE_URL)
    _request_code(other, "ada@example.org", share)
    code, _cid, _token = _sent(receipts, "ada@example.org")
    csrf = _csrf(other.get(f"/p/{share}/guest"))
    signed = other.post(
        f"/p/{share}/guest/verify",
        data={"email": "ada@example.org", "code": code, "csrf_token": csrf},
        headers=ORIGIN,
        follow_redirects=False,
    )
    assert signed.status_code == 303, signed.text
    other.headers["X-Agnes-Draft-Reader"] = f"g:{guest['id']}"
    assert other.get(f"/p/{share}/drafts").json()["data"] == []
    loaded = other.get(f"/p/{share}/drafts/1").json()
    assert loaded["fields"]["a"]["v"] == "one" and loaded["sent"] == {"a": _hash("one")}
    assert other.get(f"/p/{share}/receipts/{REF_A}").status_code == 200


def test_a_receipt_answers_only_its_own_reader_and_unknown_or_foreign_refs_look_the_same(client, receipts):
    share = str(receipts["doc"]["share_id"])
    ada = _drafts_guest(client, receipts, "ada@example.org", level="contribute")
    assert _answer(client, share, ref=REF_A).status_code == 201
    own = client.get(f"/p/{share}/receipts/{REF_A}")
    assert own.status_code == 200, own.text
    assert own.headers["cache-control"] == "private, no-store"
    assert {key: own.json()[key] for key in ("ref", "version", "page")} == {"ref": REF_A, "version": 1, "page": ""}
    _drafts_guest(client, receipts, "bob@example.org", level="contribute", name="Bob")
    foreign = client.get(f"/p/{share}/receipts/{REF_A}")
    unknown = client.get(f"/p/{share}/receipts/{REF_B}")
    assert foreign.status_code == unknown.status_code == 404
    assert foreign.json() == unknown.json()
    assert foreign.headers["cache-control"] == unknown.headers["cache-control"] == "private, no-store"
    for bad in ("A" * 32, "a" * 31, "g" * 32):
        assert client.get(f"/p/{share}/receipts/{bad}").status_code == 422
        assert _answer(client, share, ref=bad).json()["error"] == "invalid_ref"
    assert _answer(client, share, ref="").json()["error"] == "invalid_ref"
    claimed = client.get(f"/p/{share}/receipts/{REF_A}", headers={"X-Agnes-Draft-Reader": f"g:{ada['id']}"})
    assert claimed.status_code == 409 and claimed.json()["error"] == "reader_mismatch"


def test_sending_answers_does_not_spend_the_receipt_lookup_budget(client, receipts, monkeypatch):
    used: dict[str, int] = {}

    def two_receipt_lookups(_limit, scope, *_ids):
        used[scope] = used.get(scope, 0) + 1
        return scope != "artifact-response-receipts" or used[scope] <= 2

    share = str(receipts["doc"]["share_id"])
    _drafts_guest(client, receipts, "ada@example.org", level="contribute")
    monkeypatch.setattr("app.api.artifacts_reader._under_limit", two_receipt_lookups)
    for ref, body in ((REF_A, "one"), (REF_B, "two"), ("c" * 32, "three")):
        assert _answer(client, share, ref=ref, body=body).status_code == 201
    assert client.get(f"/p/{share}/receipts/{REF_A}").status_code == 200
    assert client.get(f"/p/{share}/receipts/{REF_B}").status_code == 200
    assert client.get(f"/p/{share}/receipts/{REF_A}").status_code == 429


def test_an_answer_with_a_ref_needs_the_reader_the_window_was_opened_for(client, receipts):
    share = str(receipts["doc"]["share_id"])
    ada = _drafts_guest(client, receipts, "ada@example.org", level="contribute")
    _signed_in_guest(client, receipts, "bob@example.org", level="contribute", name="Bob")
    assert client.headers["X-Agnes-Draft-Reader"] == f"g:{ada['id']}"
    switched = _answer(client, share, ref=REF_A)
    assert switched.status_code == 409 and switched.json()["error"] == "reader_mismatch"
    del client.headers["X-Agnes-Draft-Reader"]
    missing = _answer(client, share, ref=REF_A)
    assert missing.status_code == 409 and missing.json()["error"] == "reader_mismatch"
    assert _counts(receipts)["threads"] == []
    assert _answer(client, share).status_code == 201


@pytest.mark.parametrize(
    "payload",
    [
        {"body": "a\x00b"},
        {"title": "t\x00"},
        {"fields": {"a\x00": "c" * 32}},
        {"fields": {"a": "short"}},
        {"fields": {f"k{i}": "c" * 32 for i in range(201)}},
        {"fields": None},
        {"fields": []},
        {"version": None},
        {"version": True},
        {"page": "../x"},
    ],
    ids=[
        "nul_body",
        "nul_title",
        "nul_key",
        "bad_hash",
        "too_many",
        "null_fields",
        "list_fields",
        "no_version",
        "bool_version",
        "bad_page",
    ],
)
def test_an_answer_with_a_ref_that_cannot_be_stored_is_refused_before_anything_is_saved(client, receipts, payload):
    share = str(receipts["doc"]["share_id"])
    _drafts_guest(client, receipts, "ada@example.org", level="contribute")
    refused = _answer(client, share, ref=REF_A, **payload)
    assert refused.status_code in (400, 422), refused.text
    assert _counts(receipts)["threads"] == []


def test_an_answer_with_invalid_unicode_is_refused_with_or_without_a_ref(client, receipts):
    share = str(receipts["doc"]["share_id"])
    _drafts_guest(client, receipts, "ada@example.org", level="contribute")
    for extra in ('"ref": "' + REF_A + '", ', ""):
        text = "{" + extra + '"body": "x\\ud800", "version": 1}'
        refused = client.post(
            f"/p/{share}/responses", content=text, headers={**ORIGIN, "content-type": "application/json"}
        )
        assert refused.status_code == 422, refused.text
        assert refused.json()["error"] == "invalid_response"
    assert _counts(receipts)["threads"] == []


def test_a_failure_after_the_thread_is_written_leaves_neither_thread_nor_receipt(client, receipts, monkeypatch):
    from src.artifacts.errors import ArtifactError

    share = str(receipts["doc"]["share_id"])
    _drafts_guest(client, receipts, "ada@example.org", level="contribute")
    before = _counts(receipts)

    def fail(*_args, **_kwargs):
        raise ArtifactError("store_unavailable", 503, "the receipt could not be written")

    monkeypatch.setattr(receipts["receipts"], "insert_in", fail)
    failed = _answer(client, share, ref=REF_A)
    assert failed.status_code == 503, failed.text
    assert _counts(receipts) == before


def test_a_guest_revoked_while_answering_saves_nothing(client, receipts, monkeypatch):
    from src.artifacts import reader_drafts

    share = str(receipts["doc"]["share_id"])
    guest = _drafts_guest(client, receipts, "ada@example.org", level="contribute")
    real = reader_drafts._version_live

    def revoked_right_after_the_check(*args):
        real(*args)
        with receipts["engine"].begin() as other:
            other.execute(
                sa.text("UPDATE artifact_guests SET revoked_at = now(), generation = generation + 1 WHERE id = :g"),
                {"g": guest["id"]},
            )

    monkeypatch.setattr(reader_drafts, "_version_live", revoked_right_after_the_check)
    refused = _answer(client, share, ref=REF_A)
    assert refused.status_code == 403, refused.text
    counted = _counts(receipts)
    assert counted["threads"] == [] and counted["receipts"] == []


def test_revoking_a_guest_while_an_answer_holds_their_invitation_leaves_no_receipt(client, receipts):
    import threading

    guest = _drafts_guest(client, receipts, "ada@example.org", level="contribute")
    failures: list = []

    def revoke() -> None:
        try:
            guests.revoke_guest(str(guest["id"]), actor_user_id="owner-r")
        except Exception as exc:
            failures.append(exc)

    with receipts["engine"].begin() as held:
        held.execute(sa.text("SELECT 1 FROM artifact_guests WHERE id = :g FOR SHARE"), {"g": guest["id"]})
        revoking = threading.Thread(target=revoke)
        revoking.start()
        revoking.join(0.5)
        assert revoking.is_alive()
        receipts["receipts"].insert_in(
            held,
            artifact_id=str(receipts["doc"]["id"]),
            kind="g",
            reader_id=str(guest["id"]),
            ref=REF_A,
            version=1,
            page="",
            thread_id="pct_held",
            fields={},
            fingerprint="f",
        )
    revoking.join(10)
    assert failures == []
    assert _counts(receipts)["receipts"] == []


def test_deleting_a_user_removes_their_receipts(receipts):
    from src.repositories.users_pg import UsersPgRepository

    artifact_id = str(receipts["doc"]["id"])
    with receipts["engine"].begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO users (id, email, name, created_at) VALUES ('leaver-r', 'leaver-r@example.com', 'L', now())"
            )
        )
        receipts["receipts"].insert_in(
            conn,
            artifact_id=artifact_id,
            kind="u",
            reader_id="leaver-r",
            ref=REF_A,
            version=1,
            page="",
            thread_id="pct_gone",
            fields={},
            fingerprint="f",
        )
    UsersPgRepository(receipts["engine"]).delete("leaver-r")
    assert _counts(receipts)["receipts"] == []


def test_receipts_refuse_like_the_drafts_routes_and_an_answer_without_a_ref_is_unchanged(client, receipts, monkeypatch):
    from src.repository_errors import RequiresPostgresBackend

    share = str(receipts["doc"]["share_id"])
    artifact_id = str(receipts["doc"]["id"])
    _drafts_guest(client, receipts, "ada@example.org", level="contribute")
    plain = _answer(client, share, version=99)
    assert plain.status_code == 201 and plain.json()["version_number"] == 1
    assert _counts(receipts)["receipts"] == []
    receipts["svc"].update_settings(actor=receipts["owner"], artifact_id=artifact_id, form_responses=False)
    off = client.get(f"/p/{share}/receipts/{REF_A}")
    assert off.status_code == 409 and off.json()["error"] == "form_responses_disabled"
    assert _answer(client, share, ref=REF_A).json()["error"] == "form_responses_disabled"
    receipts["svc"].update_settings(actor=receipts["owner"], artifact_id=artifact_id, form_responses=True)

    def duckdb():
        raise RequiresPostgresBackend("artifact_response_receipts")

    monkeypatch.setattr("src.repositories.artifact_response_receipts_repo", duckdb)
    assert client.get(f"/p/{share}/receipts/{REF_A}").status_code == 501
    assert _answer(client, share, ref=REF_A).status_code == 501
    assert _answer(client, share).status_code == 201
    assert _counts(receipts)["receipts"] == []
    receipts["on"] = False
    assert client.get(f"/p/{share}/receipts/{REF_A}").status_code in (401, 403, 404)
    assert _answer(client, share, ref=REF_A).status_code in (401, 403, 404)
    receipts["on"] = True


def test_a_guest_reader_cannot_send_an_answer_with_a_ref_either(client, receipts):
    share = str(receipts["doc"]["share_id"])
    _drafts_guest(client, receipts, "reader@example.org", level="read")
    refused = _answer(client, share, ref=REF_A)
    assert refused.status_code == 403, refused.text
    assert _counts(receipts)["threads"] == []


def test_old_receipts_are_removed_after_the_configured_days(client, receipts, monkeypatch):
    from src.artifacts import response_receipts

    share = str(receipts["doc"]["share_id"])
    _drafts_guest(client, receipts, "ada@example.org", level="contribute")
    assert _answer(client, share, ref=REF_A).status_code == 201
    assert _answer(client, share, ref=REF_B, body="Later").status_code == 201
    with receipts["engine"].begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_response_receipts SET created_at = now() - interval '91 days' WHERE ref = :r"),
            {"r": REF_A},
        )
    assert response_receipts.prune() == {"response_receipts_pruned": 1}
    assert [row["ref"] for row in _counts(receipts)["receipts"]] == [REF_B]
    with receipts["engine"].begin() as conn:
        conn.execute(sa.text("UPDATE artifact_response_receipts SET created_at = now() - interval '31 days'"))
    assert response_receipts.prune() == {"response_receipts_pruned": 0}
    monkeypatch.setattr("app.instance_config.artifacts_limits", lambda: {"response_receipt_retention_days": 30})
    assert response_receipts.prune() == {"response_receipts_pruned": 1}
    assert _counts(receipts)["receipts"] == []
    assert _answer(client, share, ref="c" * 32, body="Much later").status_code == 201
    with receipts["engine"].begin() as conn:
        conn.execute(sa.text("UPDATE artifact_response_receipts SET created_at = now() - interval '3651 days'"))
    monkeypatch.setattr("app.instance_config.artifacts_limits", lambda: {"response_receipt_retention_days": 99999})
    assert response_receipts.prune() == {"response_receipts_pruned": 1}

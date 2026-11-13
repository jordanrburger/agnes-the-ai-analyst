from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from html import unescape

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from src.artifacts import guests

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
    return state


@pytest.fixture
def client(shared_app, world, tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return TestClient(shared_app, base_url=BASE_URL)


def _invite(email: str) -> dict:
    return guests.invite_guest(
        {"id": ARTIFACT_ID, "share_id": SHARE, "status": "draft", "data_mode": "none"},
        email=email,
        display_name="Ada",
        level="read",
        expires_at=datetime.now(UTC) + timedelta(days=30),
        actor_user_id="owner-r",
    )


def _csrf(page) -> str:
    found = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
    assert found, page.text
    return unescape(found.group(1))


def _request_code(client, email: str):
    csrf = _csrf(client.get(f"/p/{SHARE}/guest"))
    return client.post(f"/p/{SHARE}/guest/code", data={"email": email, "csrf_token": csrf}, headers=ORIGIN)


def _sent(world, email: str) -> tuple[str, str, str]:
    to, body = world["mail"][-1]
    assert to == email
    code = re.search(r"is (\d{6})", body).group(1)
    link = re.search(r"https://\S+/guest/link\?c=(agc_[0-9a-f]+)&t=([A-Za-z0-9_-]+)", body)
    return code, link.group(1), link.group(2)


def _without_csrf(text: str) -> str:
    return re.sub(r'name="csrf_token" value="[^"]+"', "", text)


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
    assert [to for to, _ in world["mail"]] == ["invited@example.org"]
    csrf = _csrf(client.get(f"/p/{SHARE}/guest"))
    world["smtp"] = False
    refused = {
        client.post(f"/p/{SHARE}/guest/code", data={"email": email, "csrf_token": csrf}, headers=ORIGIN).status_code
        for email in ("invited@example.org", "unknown@example.org")
    }
    assert refused == {503}
    assert len(world["mail"]) == 1
    code, challenge_id, token = _sent(world, "invited@example.org")
    assert all(code not in repr(row) and token not in repr(row) for row in world["audit"])


def test_opening_the_link_does_not_sign_in_and_the_confirm_button_does(client, world):
    _invite("ada@example.org")
    _request_code(client, "ada@example.org")
    _code, challenge_id, token = _sent(world, "ada@example.org")
    for _ in range(2):
        page = client.get(f"/p/{SHARE}/guest/link", params={"c": challenge_id, "t": token})
        assert page.status_code == 200 and "Sign in as ada@example.org" in page.text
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
    assert "You are signed in as a guest" in status.text and "ada@example.org" in status.text
    again = client.get(f"/p/{SHARE}/guest/link", params={"c": challenge_id, "t": token})
    assert "no longer works" in again.text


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
    assert meta.status_code == 401 and meta.json()["error"] == "authentication_required"

    client.cookies.set("__Host-pub_session", "member-session", domain=HOST)
    out = client.post(f"/p/{SHARE}/guest/signout", data={"csrf_token": csrf}, headers=ORIGIN)
    assert out.status_code == 200
    assert client.cookies.get(GUEST_COOKIE) is None
    assert client.cookies.get("__Host-pub_session") == "member-session"
    client.cookies.delete("__Host-pub_session", domain=HOST)
    client.cookies.set(GUEST_COOKIE, token, domain=HOST)
    assert "You are signed in as a guest" not in client.get(f"/p/{SHARE}/guest").text


def test_a_member_session_wins_over_a_guest_cookie(client, world, monkeypatch):
    from app.artifacts import guest_auth

    _invite("ada@example.org")
    _request_code(client, "ada@example.org")
    code, _cid, _token = _sent(world, "ada@example.org")
    csrf = _csrf(client.get(f"/p/{SHARE}/guest"))
    client.post(
        f"/p/{SHARE}/guest/verify", data={"email": "ada@example.org", "code": code, "csrf_token": csrf}, headers=ORIGIN
    )
    assert "You are signed in as a guest" in client.get(f"/p/{SHARE}/guest").text
    monkeypatch.setattr(
        guest_auth,
        "_viewer_user",
        lambda request, host: {"id": "member-1"} if request.cookies.get("__Host-pub_session") else None,
    )
    client.cookies.set("__Host-pub_session", "member-session", domain=HOST)
    page = client.get(f"/p/{SHARE}/guest")
    assert "signed in with an Agnes account" in page.text and "signed in as a guest" not in page.text


def test_a_refused_request_is_answered_at_once_and_an_accepted_one_is_held_to_the_floor(client, world, monkeypatch):
    import time

    from app.api import artifacts_guest

    _invite("ada@example.org")
    csrf = _csrf(client.get(f"/p/{SHARE}/guest"))
    monkeypatch.setattr(artifacts_guest, "UNIFORM_RESPONSE_SECONDS", 0.5)
    started = time.monotonic()
    held = client.post(f"/p/{SHARE}/guest/code", data={"email": "ada@example.org", "csrf_token": csrf}, headers=ORIGIN)
    assert held.status_code == 200 and time.monotonic() - started >= 0.5
    monkeypatch.setattr(artifacts_guest, "UNIFORM_RESPONSE_SECONDS", 30)
    monkeypatch.setattr(artifacts_guest, "_under_limits", lambda *args: False)
    started = time.monotonic()
    limited = client.post(
        f"/p/{SHARE}/guest/code", data={"email": "ada@example.org", "csrf_token": csrf}, headers=ORIGIN
    )
    assert limited.status_code == 429 and time.monotonic() - started < 10


def test_a_queued_sign_in_email_is_not_sent_after_the_guest_was_removed(client, world):
    from app.api import artifacts_guest

    guest = _invite("ada@example.org")
    _request_code(client, "ada@example.org")
    code, challenge_id, token = _sent(world, "ada@example.org")
    guests.revoke_guest(str(guest["id"]), actor_user_id="owner-r")
    artifacts_guest._send_code("ada@example.org", "Report", code, "https://link", challenge_id)
    assert len(world["mail"]) == 1


def test_an_admin_ends_every_guest_session_from_the_main_origin(client, world, seeded_app):
    _invite("ada@example.org")
    _request_code(client, "ada@example.org")
    code, _cid, _token = _sent(world, "ada@example.org")
    csrf = _csrf(client.get(f"/p/{SHARE}/guest"))
    client.post(
        f"/p/{SHARE}/guest/verify", data={"email": "ada@example.org", "code": code, "csrf_token": csrf}, headers=ORIGIN
    )
    assert "You are signed in as a guest" in client.get(f"/p/{SHARE}/guest").text
    main = seeded_app["client"]
    path = "/api/admin/artifact-guests/end-sessions"
    assert main.post(path, headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"}).status_code == 403
    ended = main.post(path, headers={"Authorization": f"Bearer {seeded_app['admin_token']}"})
    assert ended.status_code == 200, ended.text
    assert "You are signed in as a guest" not in client.get(f"/p/{SHARE}/guest").text
    assert any(row["action"] == "artifact.guest.sessions_invalidated" for row in world["audit"])
    world["on"] = False
    assert main.post(path, headers={"Authorization": f"Bearer {seeded_app['admin_token']}"}).status_code == 404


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

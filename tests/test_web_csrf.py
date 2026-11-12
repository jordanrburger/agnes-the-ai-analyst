"""F2 double-submit CSRF coverage for state-changing HTML form POSTs.

The web session cookie is accepted as an auth fallback, so state-changing
form POSTs cannot rely on ``SameSite=Lax`` alone. Each must require the
double-submit pair: a ``web_csrf`` cookie matching the ``csrf_token`` hidden
form field (or ``X-CSRF-Token`` header for JS calls). The refetch-groups header
coverage lives in tests/test_me_debug.py.
"""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime

import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient

from app.auth.token_hash import hash_token
from src.repositories import users_repo

# Stateless double-submit: any matching cookie/field pair passes, so tests
# supply the pair directly instead of scraping it from a prior GET.
_CSRF = "test-csrf-token-0123456789abcdef"


def _admin_cookies(seeded_app, **extra: str) -> dict[str, str]:
    return {"access_token": seeded_app["admin_token"], **extra}


# ---------------------------------------------------------------------------
# Token issuance — the pages that host the forms set the cookie + embed the token
# ---------------------------------------------------------------------------


def test_logout_page_issues_cookie_and_embeds_matching_token(seeded_app):
    c = seeded_app["client"]
    r = c.get("/auth/logout", cookies=_admin_cookies(seeded_app))
    assert r.status_code == 200
    token = r.cookies.get("web_csrf")
    assert token, "GET /auth/logout must set the web_csrf cookie"
    out = c.post(
        "/auth/logout",
        data={"csrf_token": token},
        cookies=_admin_cookies(seeded_app, web_csrf=token),
        follow_redirects=False,
    )
    assert out.status_code in (302, 303)


def test_logout_page_reuses_existing_cookie_token(seeded_app):
    c = seeded_app["client"]
    r = c.get("/auth/logout", cookies=_admin_cookies(seeded_app, web_csrf=_CSRF))
    assert r.status_code == 200
    assert r.cookies.get("web_csrf") in (None, _CSRF)


def test_profile_page_issues_cookie(seeded_app):
    c = seeded_app["client"]
    r = c.get("/settings/profile", cookies=_admin_cookies(seeded_app))
    assert r.status_code == 200
    assert r.cookies.get("web_csrf"), "GET /settings/profile must set the web_csrf cookie"


def test_non_ascii_form_token_is_rejected_cleanly(seeded_app):
    c = seeded_app["client"]
    r = c.post(
        "/auth/logout",
        data={"csrf_token": "é-not-ascii"},
        cookies=_admin_cookies(seeded_app, web_csrf=_CSRF),
        follow_redirects=False,
    )
    assert r.status_code == 403


def _password_door(seeded_app) -> tuple[TestClient, dict[str, str]]:
    email = f"pw-{uuid.uuid4().hex[:8]}@test.com"
    password = "login-csrf-pass-123"
    users_repo().create(id=email, email=email, name=email, password_hash=PasswordHasher().hash(password))
    return TestClient(seeded_app["client"].app, follow_redirects=False), {"email": email, "password": password}


@pytest.mark.parametrize(
    ("cookie", "field"),
    [(None, None), (None, _CSRF), (_CSRF, None), ("aaa", "bbb")],
    ids=["no-pair", "no-cookie", "no-field", "mismatch"],
)
def test_password_login_refuses_without_a_matching_pair(seeded_app, cookie, field):
    client, form = _password_door(seeded_app)
    if cookie:
        client.cookies.set("web_csrf", cookie)
    r = client.post("/auth/password/login/web", data={**form, **({"csrf_token": field} if field else {})})
    assert r.status_code == 403
    assert "access_token" not in r.headers.get("set-cookie", "")


def test_password_login_sends_a_browser_with_a_stale_page_back_to_sign_in(seeded_app):
    client, form = _password_door(seeded_app)
    r = client.post(
        "/auth/password/login/web",
        data={**form, "csrf_token": "stale", "next": "/catalog"},
        headers={"Accept": "text/html"},
    )
    assert r.status_code == 302
    assert r.headers["location"] == "/login/password?error=session_expired&next=%2Fcatalog"
    assert "access_token" not in r.headers.get("set-cookie", "")


def test_password_login_first_visit_signs_in_with_the_issued_token(seeded_app):
    client, form = _password_door(seeded_app)
    page = client.get("/login/password")
    assert page.status_code == 200
    token = page.cookies.get("web_csrf")
    assert token, "GET /login/password must set the web_csrf cookie"
    r = client.post("/auth/password/login/web", data={**form, "csrf_token": token})
    assert r.status_code == 302, r.text
    assert "access_token" in r.headers.get("set-cookie", "")


_LINK_PAGES = {
    "reset": ("/auth/password/reset", "/auth/password/reset/confirm", "reset_token", "reset_token_created"),
    "setup": ("/auth/password/setup", "/auth/password/setup/confirm", "setup_token", "setup_token_created"),
}


def _link_door(seeded_app, kind: str) -> tuple[TestClient, str, dict[str, str]]:
    _, confirm, token_column, created_column = _LINK_PAGES[kind]
    email = f"link-{uuid.uuid4().hex[:8]}@test.com"
    token = secrets.token_urlsafe(32)
    users_repo().create(id=email, email=email, name=email)
    users_repo().update(id=email, **{token_column: hash_token(token), created_column: datetime.now(UTC)})
    password = "link-csrf-pass-123"
    form = {"email": email, "token": token, "password": password, "confirm_password": password}
    return TestClient(seeded_app["client"].app, follow_redirects=False), confirm, form


@pytest.mark.parametrize("kind", sorted(_LINK_PAGES))
@pytest.mark.parametrize(
    ("cookie", "header"),
    [(None, None), ("aaa", "bbb")],
    ids=["no-pair", "mismatch"],
)
def test_link_page_refuses_without_a_matching_pair_and_keeps_the_token(seeded_app, kind, cookie, header):
    client, confirm, form = _link_door(seeded_app, kind)
    if cookie:
        client.cookies.set("web_csrf", cookie)
    r = client.post(confirm, data=form, headers={"X-CSRF-Token": header} if header else {})
    assert r.status_code == 403
    assert r.json()["reason"] == "csrf_check_failed"
    assert "access_token" not in r.headers.get("set-cookie", "")

    client.cookies.set("web_csrf", _CSRF)
    retried = client.post(confirm, data=form, headers={"X-CSRF-Token": _CSRF})
    assert retried.status_code == 302, retried.text
    assert "access_token" in retried.headers.get("set-cookie", "")


@pytest.mark.parametrize("kind", sorted(_LINK_PAGES))
def test_link_page_first_visit_from_an_email_signs_in_with_the_issued_token(seeded_app, kind):
    client, confirm, form = _link_door(seeded_app, kind)
    page = client.get(_LINK_PAGES[kind][0], params={"email": form["email"], "token": form["token"]})
    assert page.status_code == 200
    issued = page.cookies.get("web_csrf")
    assert issued, "the emailed link's page must set the web_csrf cookie"
    r = client.post(confirm, data=form, headers={"X-CSRF-Token": issued})
    assert r.status_code == 302, r.text
    assert "access_token" in r.headers.get("set-cookie", "")


def _email_link(seeded_app, monkeypatch) -> tuple[TestClient, dict[str, str]]:
    monkeypatch.setenv("AGNES_AUTH_PROVIDERS", "password,email")
    email = f"magic-{uuid.uuid4().hex[:8]}@test.com"
    token = secrets.token_urlsafe(32)
    users_repo().create(id=email, email=email, name=email)
    users_repo().update(id=email, reset_token=hash_token(token), reset_token_created=datetime.now(UTC))
    return TestClient(seeded_app["client"].app, follow_redirects=False), {"email": email, "token": token}


def test_opening_an_email_link_creates_no_session_and_keeps_the_token(seeded_app, monkeypatch):
    client, body = _email_link(seeded_app, monkeypatch)
    for _ in range(2):
        page = client.get("/auth/email/verify", params=body)
        assert page.status_code == 200
        assert "access_token" not in page.headers.get("set-cookie", "")
    assert users_repo().get_by_id(body["email"])["reset_token"] == hash_token(body["token"])

    issued = page.cookies.get("web_csrf")
    assert issued, "the emailed link's page must set the web_csrf cookie"
    r = client.post("/auth/email/verify/confirm", json=body, headers={"X-CSRF-Token": issued})
    assert r.status_code == 200, r.text
    assert "access_token" in r.headers.get("set-cookie", "")

    replay = client.post("/auth/email/verify/confirm", json=body, headers={"X-CSRF-Token": issued})
    assert replay.status_code == 401


@pytest.mark.parametrize(
    ("cookie", "header"),
    [(None, None), (None, _CSRF), (_CSRF, None), ("aaa", "bbb")],
    ids=["no-pair", "no-cookie", "no-header", "mismatch"],
)
def test_email_link_confirm_refuses_without_a_matching_pair_and_keeps_the_token(
    seeded_app, monkeypatch, cookie, header
):
    client, body = _email_link(seeded_app, monkeypatch)
    if cookie:
        client.cookies.set("web_csrf", cookie)
    r = client.post("/auth/email/verify/confirm", json=body, headers={"X-CSRF-Token": header} if header else {})
    assert r.status_code == 403
    assert r.json()["reason"] == "csrf_check_failed"
    assert "access_token" not in r.headers.get("set-cookie", "")

    client.cookies.set("web_csrf", _CSRF)
    retried = client.post("/auth/email/verify/confirm", json=body, headers={"X-CSRF-Token": _CSRF})
    assert retried.status_code == 200, retried.text
    assert "access_token" in retried.headers.get("set-cookie", "")


def test_configured_scripts_do_not_load_while_the_url_holds_a_live_link_token(seeded_app, monkeypatch):
    client, body = _email_link(seeded_app, monkeypatch)
    marker = "operator-script-marker"
    monkeypatch.setattr(
        "app.web.router.get_custom_scripts",
        lambda: [{"placement": "head_end", "html": f"<script>{marker}</script>"}],
    )
    assert marker not in client.get("/auth/email/verify", params=body).text
    assert marker in client.get("/auth/password/reset").text

"""F2 double-submit CSRF coverage for state-changing HTML form POSTs.

The web session cookie is accepted as an auth fallback, so state-changing
form POSTs cannot rely on ``SameSite=Lax`` alone. Each must require the
double-submit pair: a ``web_csrf`` cookie matching the ``csrf_token`` hidden
form field (or ``X-CSRF-Token`` header for JS calls). The refetch-groups header
coverage lives in tests/test_me_debug.py.
"""

from __future__ import annotations

import uuid

import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient

from src.db import get_system_db
from src.repositories.users import UserRepository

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
    conn = get_system_db()
    try:
        UserRepository(conn).create(id=email, email=email, name=email, password_hash=PasswordHasher().hash(password))
    finally:
        conn.close()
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
    assert token and token in page.text, "the page must set the cookie and embed the matching token"
    r = client.post("/auth/password/login/web", data={**form, "csrf_token": token})
    assert r.status_code == 302, r.text
    assert "access_token" in r.headers.get("set-cookie", "")

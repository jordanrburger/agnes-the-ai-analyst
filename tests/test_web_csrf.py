"""F2 double-submit CSRF coverage for state-changing HTML form POSTs.

The web session cookie is accepted as an auth fallback, so state-changing
form POSTs cannot rely on ``SameSite=Lax`` alone. Each must require the
double-submit pair: a ``web_csrf`` cookie matching the ``csrf_token`` hidden
form field (or ``X-CSRF-Token`` header for JS calls). The Slack bind pair has
its own short-lived variant (``slack_bind_csrf``); the refetch-groups header
coverage lives in tests/test_me_debug.py.
"""

from __future__ import annotations

import json
import re

# Stateless double-submit: any matching cookie/field pair passes, so tests
# supply the pair directly instead of scraping it from a prior GET.
_CSRF = "test-csrf-token-0123456789abcdef"


def _bootstrap(html: str) -> dict:
    match = re.search(r'<script id="agnes-bootstrap" type="application/json">(.*?)</script>', html, re.S)
    assert match
    return json.loads(match.group(1))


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
    assert _bootstrap(r.text)["csrf_token"] == token


def test_logout_page_reuses_existing_cookie_token(seeded_app):
    c = seeded_app["client"]
    r = c.get("/auth/logout", cookies=_admin_cookies(seeded_app, web_csrf=_CSRF))
    assert r.status_code == 200
    assert _bootstrap(r.text)["csrf_token"] == _CSRF


def test_profile_page_issues_cookie(seeded_app):
    c = seeded_app["client"]
    r = c.get("/me/profile", cookies=_admin_cookies(seeded_app))
    assert r.status_code == 200
    assert r.cookies.get("web_csrf"), "GET /me/profile must set the web_csrf cookie"


def test_non_ascii_form_token_is_rejected_cleanly(seeded_app):
    c = seeded_app["client"]
    r = c.post(
        "/auth/logout",
        data={"csrf_token": "é-not-ascii"},
        cookies=_admin_cookies(seeded_app, web_csrf=_CSRF),
        follow_redirects=False,
    )
    assert r.status_code == 403


def test_slack_bind_non_ascii_token_is_rejected_cleanly(seeded_app):
    """The Slack-bind double-submit check has the same shape; a non-ASCII
    token must hit the 400 csrf branch, not a TypeError → 500."""
    c = seeded_app["client"]
    r = c.post(
        "/slack/bind",
        data={"code": "ABC123", "csrf_token": "é-not-ascii"},
        cookies={
            "access_token": seeded_app["admin_token"],
            "slack_bind_csrf": "some-cookie-token",
        },
    )
    assert r.status_code == 400

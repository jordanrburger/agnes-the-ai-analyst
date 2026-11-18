"""An artifact opened by an ADMIN cannot make the admin's browser change
anything on the MAIN origin (2026-09-24 audit).

The reader host shares the registrable domain with the main app, and with
hosted data apps on the main session cookie is scoped to the parent domain
(``Domain=.<base>``), so the browser DOES attach the admin's ``access_token``
to requests the document causes towards the main origin; ``SameSite=Lax``
treats the reader host as same-site and strips nothing. What stops a forged
state change is, layer by layer:

1. the document itself: ``sandbox`` without ``allow-forms`` and
   ``form-action 'none'`` (no form submission), ``connect-src`` = the reader
   host only (no ``fetch``/``XHR``/beacon to the main origin). A navigation
   is the one request it can cause, and that is a GET. A tab it opens is an
   ordinary tab (``allow-popups-to-escape-sandbox``, so an Agnes page opened
   from an artifact works) — as capable as a link followed from an e-mail,
   which is why layer 3 must hold on EVERY mutating route;
2. the main app's GETs are side-effect-free by convention (logout is a
   GET-confirm / POST-mutate pair; the MCP OAuth callback checks a signed,
   single-use, user-bound state — see ``app/middleware/csrf_origin.py`` for
   the two known GET writers, neither exploitable this way);
3. every cookie-authenticated POST/PUT/PATCH/DELETE that a browser labels
   ``Sec-Fetch-Site: same-site|cross-site`` (or, from an older browser,
   carries a foreign ``Origin``) is refused by ``CsrfOriginMiddleware``
   before any route runs — the reader host is ``same-site``, a sandboxed
   document is ``cross-site`` with ``Origin: null``. HTML form POSTs
   additionally need the double-submit ``web_csrf`` token.

These tests pin layers 1 and 3 on the real app stack, layer 3 for every
mutating route the app registers.
"""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

READER_ORIGIN = "https://hub.agnes.example.com"
BLOCKED = {"detail": "cross-origin request blocked"}


@pytest.fixture
def admin_cookie_client(seeded_app) -> TestClient:
    client = seeded_app["client"]
    client.cookies.set("access_token", seeded_app["admin_token"])
    return client


@pytest.mark.parametrize(
    "headers",
    [
        # What a browser sends for a request caused from the reader host.
        {"Sec-Fetch-Site": "same-site", "Origin": READER_ORIGIN},
        # From the sandboxed (opaque-origin) document itself.
        {"Sec-Fetch-Site": "cross-site", "Origin": "null"},
        # An opaque origin in a browser without Fetch Metadata.
        {"Origin": "null"},
        # An older browser without Fetch Metadata: the foreign Origin decides.
        {"Origin": READER_ORIGIN},
    ],
)
@pytest.mark.parametrize(
    ("method", "path", "kwargs"),
    [
        # An admin-only JSON mutation (this change's own override route) ...
        (
            "post",
            "/api/admin/artifacts/any/code-review",
            {"json": {"decision": "approve", "reason": "forged"}},
        ),
        # ... a body-less "simple" request, which needs no CORS pre-flight ...
        ("post", "/api/sync/trigger", {}),
        # ... and a form-encoded POST, the shape a navigation-borne form has.
        ("post", "/auth/logout", {"data": {"csrf_token": "forged"}}),
        ("delete", "/api/artifacts/any", {}),
        ("put", "/api/me/artifact-live-cursors", {"json": {"visibility": "visible"}}),
    ],
)
def test_a_state_change_riding_the_admin_cookie_from_the_reader_host_is_refused(
    admin_cookie_client, headers, method, path, kwargs
):
    response = getattr(admin_cookie_client, method)(path, headers=headers, **kwargs)
    assert response.status_code == 403, response.text
    assert response.json() == BLOCKED


def test_the_same_cookie_from_the_main_origin_passes_the_gate(admin_cookie_client):
    """Control: the refusal above is the origin gate, not the route."""
    response = admin_cookie_client.post(
        "/api/admin/artifacts/any/code-review",
        json={"decision": "approve", "reason": "real"},
        headers={"Sec-Fetch-Site": "same-origin"},
    )
    assert response.json() != BLOCKED


def test_logout_by_get_changes_nothing(admin_cookie_client):
    """A navigation (GET) to the logout URL only renders a confirmation."""
    response = admin_cookie_client.get("/auth/logout", follow_redirects=False)
    assert response.status_code == 200
    assert "access_token" not in response.headers.get("set-cookie", "")


def test_the_published_document_cannot_submit_forms_or_connect_to_the_main_origin():
    from app.artifacts.headers import content_csp

    for csp in (content_csp(READER_ORIGIN), content_csp(READER_ORIGIN, frame=True)):
        directives = {part.strip().split(" ")[0]: part.strip() for part in csp.split(";") if part.strip()}
        sandbox = directives["sandbox"].split()
        assert "allow-forms" not in sandbox
        assert "allow-same-origin" not in sandbox
        # A popup escapes the sandbox (it would otherwise run the opened
        # page in an opaque origin, breaking Agnes and every reader-host
        # page in it); the document itself never gains same-origin, forms
        # or top navigation.
        assert "allow-popups-to-escape-sandbox" in sandbox
        assert not any(flag.startswith("allow-top-navigation") for flag in sandbox)
        assert directives["form-action"] == "form-action 'none'"
        assert directives["connect-src"] == f"connect-src {READER_ORIGIN}"


#: The one prefix ``CsrfOriginMiddleware`` deliberately leaves alone: the
#: data-app proxy, whose app authenticates its own writes.
_EXEMPT_PREFIXES = ("/apps/",)


def _mutating_routes(app) -> list[tuple[str, str]]:
    """Every ``(method, concrete path)`` the app registers for a state
    change, path parameters filled with a placeholder. The gate runs before
    routing, so the placeholder never needs to resolve to a real entity."""
    from starlette.routing import Mount, Route

    found: set[tuple[str, str]] = set()

    def walk(routes, prefix: str) -> None:
        for route in routes:
            if isinstance(route, Mount):
                walk(getattr(route, "routes", []) or [], prefix + route.path)
                if not getattr(route, "routes", None):
                    found.add(("POST", prefix + route.path + "/x"))
                continue
            if not isinstance(route, Route):
                continue
            methods = (route.methods or set()) & {"POST", "PUT", "PATCH", "DELETE"}
            path = prefix + route.path
            if path.startswith(_EXEMPT_PREFIXES):
                continue
            concrete = re.sub(r"\{[^}]+\}", "x", path)
            for method in methods:
                found.add((method, concrete))

    walk(app.routes, "")
    return sorted(found)


def test_every_mutating_route_refuses_a_cross_site_cookie_request(seeded_app):
    """Layer 3 as the main defence: no state-changing route — however it was
    registered, mounted sub-apps included — is reachable with the admin's
    cookie from a page an artifact opened, in any of the header shapes a
    browser sends."""
    client = seeded_app["client"]
    client.cookies.set("access_token", seeded_app["admin_token"])
    routes = _mutating_routes(client.app)
    assert len(routes) > 100, routes  # the walk found the real surface
    shapes = (
        {"Sec-Fetch-Site": "same-site", "Origin": READER_ORIGIN},
        {"Sec-Fetch-Site": "cross-site", "Origin": "null"},
        {"Origin": "null"},
    )
    leaks = []
    for method, path in routes:
        for headers in shapes:
            response = client.request(method, path, headers=headers)
            if response.status_code != 403 or response.content != b'{"detail": "cross-origin request blocked"}':
                leaks.append((method, path, headers, response.status_code))
    assert not leaks, leaks

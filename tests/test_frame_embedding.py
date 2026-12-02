from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient

from app.middleware.frame_embedding import (
    EMBEDDABLE_PAGES,
    embed_requested,
    frame_url_for,
    page_for_path,
    pane_patterns,
)
from app.middleware.security_headers import SecurityHeadersMiddleware
from app.web.spa import SPA_ROUTES
from tests._page_refusal import refused_with

REPO = Path(__file__).resolve().parent.parent
REVIEW_DOC = REPO / "docs" / "embedded-pages.md"
REVIEW_FIELDS = ("Route", "Who can open it", "Actions", "Links out", "Reviewed")

DENY_CSP = "frame-ancestors 'none'; object-src 'none'; base-uri 'self'"
SELF_CSP = "frame-ancestors 'self'; object-src 'none'; base-uri 'self'"


def _review_sections() -> dict[str, str]:
    text = REVIEW_DOC.read_text(encoding="utf-8")
    sections: dict[str, str] = {}
    for block in re.split(r"^### ", text, flags=re.MULTILINE)[1:]:
        heading, _, body = block.partition("\n")
        key = re.search(r"`([a-z0-9-]+)`", heading)
        if key:
            sections[key.group(1)] = body.split("\n## ", 1)[0]
    return sections


def _field(body: str, name: str) -> str:
    match = re.search(rf"^- \*\*{re.escape(name)}:\*\* (.+?)(?=^- \*\*|\Z)", body, flags=re.MULTILINE | re.DOTALL)
    return match.group(1).strip() if match else ""


@pytest.mark.parametrize("page", EMBEDDABLE_PAGES, ids=lambda p: p.route)
def test_every_embeddable_page_has_a_complete_review(page):
    sections = _review_sections()
    assert page.review in sections, (
        f"{page.route} is framable but docs/embedded-pages.md has no review section "
        f"naming `{page.review}`. Review the page before adding it to EMBEDDABLE_PAGES."
    )
    body = sections[page.review]
    for name in REVIEW_FIELDS:
        assert _field(body, name), f"review `{page.review}` is missing **{name}:**"
    assert _field(body, "Route") == f"`{page.route}`"


def test_review_keys_are_unique():
    keys = [page.review for page in EMBEDDABLE_PAGES]
    routes = [page.route for page in EMBEDDABLE_PAGES]
    assert len(keys) == len(set(keys))
    assert len(routes) == len(set(routes))


@pytest.mark.parametrize("page", EMBEDDABLE_PAGES, ids=lambda p: p.route)
def test_embeddable_page_is_a_get_html_route_of_the_app(page, shared_app):
    matches = [
        r
        for r in shared_app.routes
        if getattr(r, "path", None) == page.route and "GET" in (getattr(r, "methods", None) or ())
    ]
    listed = any(route.spa and route.path == page.route for route in SPA_ROUTES)
    assert listed or matches, f"{page.route} is not a page of the app"
    assert all(getattr(r, "response_class", None) is HTMLResponse for r in matches)


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("embedded=1", True),
        ("a=b&embedded=1", True),
        (b"embedded=1&x=y", True),
        ("", False),
        ("embedded=0", False),
        ("embedded=true", False),
        ("embedded=", False),
        ("xembedded=1", False),
        ("embedded=11", False),
    ],
)
def test_embed_requested(query, expected):
    assert embed_requested(query) is expected


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("/artifacts/abc", "/artifacts/abc?embedded=1"),
        ("/artifacts/abc#access-requests", "/artifacts/abc?embedded=1#access-requests"),
        ("/admin/store/submissions?status=blocked_llm", None),
        ("/marketplace/flea/e%201", "/marketplace/flea/e%201?embedded=1"),
        ("/admin/store/submissions/s1", None),
        ("/chat?agent=a1", "/chat?agent=a1&embedded=1"),
        ("/admin/users", None),
        ("/agents/schedules?show=attention", None),
        ("/artifacts/abc/ask", None),
        ("/admin/store/submissions/", None),
        ("https://hub.example.com/p/x/review", None),
        ("//evil.example.com/artifacts/abc", None),
        ("/artifacts\\abc", None),
        ("", None),
        (None, None),
    ],
)
def test_frame_url_for(url, expected):
    assert frame_url_for(url) == expected


def test_pane_patterns_stay_within_a_section():
    entry = page_for_path("/marketplace/flea/e1")
    patterns = [re.compile(p) for p in pane_patterns(entry)]
    assert not any(p.match("/admin/store/submissions") for p in patterns)
    assert any(p.match("/marketplace/flea/x") for p in patterns)
    assert not any(p.match("/marketplace/flea/x/skill/y") for p in patterns)
    assert not any(p.match("/admin/users") for p in patterns)
    artifact = page_for_path("/artifacts/abc")
    assert [re.compile(p).match("/artifacts/other") is not None for p in pane_patterns(artifact)] == [True]


def _probe_app() -> FastAPI:
    app = FastAPI()

    @app.get("/artifacts/handoff", response_class=HTMLResponse)
    def handoff():
        return "<p>handoff</p>"

    for page in EMBEDDABLE_PAGES:
        app.add_api_route(page.route, lambda: "<p>page</p>", methods=["GET", "POST"], response_class=HTMLResponse)

    @app.get("/admin/users", response_class=HTMLResponse)
    def users():
        return "<p>users</p>"

    @app.get("/own-csp", response_class=HTMLResponse)
    def own_csp():
        return HTMLResponse("<p>own</p>", headers={"content-security-policy": "frame-ancestors 'none'"})

    @app.get("/app-own-xfo", response_class=HTMLResponse)
    def app_own_xfo():
        return HTMLResponse("<p>own</p>", headers={"x-frame-options": "SAMEORIGIN"})

    app.add_middleware(SecurityHeadersMiddleware)
    return app


_SAMPLE_PATHS = {
    "/artifacts/{artifact_id}": "/artifacts/Jc_2CO2dlr54UHpWclCvVrLu",
    "/marketplace/flea/{entity_id}": "/marketplace/flea/seed-ent-0",
    "/chat": "/chat",
    "/computers/{computer_id}/view/{path:path}": "/computers/c1/view/vnc.html",
}


def test_every_page_has_a_header_probe():
    assert set(_SAMPLE_PATHS) == {page.route for page in EMBEDDABLE_PAGES}


@pytest.fixture(scope="module")
def probe():
    return TestClient(_probe_app())


@pytest.mark.parametrize("route", sorted(_SAMPLE_PATHS))
def test_allowlisted_page_is_frameable_by_self_only_when_embedded(probe, route):
    path = _SAMPLE_PATHS[route]
    embedded = probe.get(path + "?embedded=1")
    assert embedded.status_code == 200
    assert embedded.headers["content-security-policy"] == SELF_CSP
    assert "x-frame-options" not in embedded.headers
    assert "x-agnes-frame-allowlist" not in embedded.headers

    plain = probe.get(path)
    assert plain.headers["content-security-policy"] == DENY_CSP
    assert plain.headers["x-frame-options"] == "DENY"


@pytest.mark.parametrize("route", sorted(_SAMPLE_PATHS))
@pytest.mark.parametrize("query", ["", "?embedded=0", "?embedded=true", "?x=embedded=1"])
def test_allowlisted_page_refuses_framing_without_the_exact_flag(probe, route, query):
    response = probe.get(_SAMPLE_PATHS[route] + query)
    assert response.headers["content-security-policy"] == DENY_CSP
    assert response.headers["x-frame-options"] == "DENY"


@pytest.mark.parametrize("route", sorted(_SAMPLE_PATHS))
def test_allowlisted_page_is_frameable_on_head_too(probe, route):
    response = probe.head(_SAMPLE_PATHS[route] + "?embedded=1")
    assert response.headers["content-security-policy"] == SELF_CSP
    assert "x-frame-options" not in response.headers


@pytest.mark.parametrize("route", sorted(_SAMPLE_PATHS))
def test_allowlisted_page_refuses_framing_on_a_post(probe, route):
    response = probe.post(_SAMPLE_PATHS[route] + "?embedded=1")
    assert response.headers["content-security-policy"] == DENY_CSP
    assert response.headers["x-frame-options"] == "DENY"


@pytest.mark.parametrize(
    "path",
    [
        "/admin/users?embedded=1",
        "/artifacts/handoff?embedded=1",
        "/artifacts/abc/ask?embedded=1",
        "/admin/corporate-memory/extra?embedded=1",
        "/nowhere?embedded=1",
    ],
)
def test_other_paths_never_become_frameable(probe, path):
    response = probe.get(path)
    assert response.headers["content-security-policy"] == DENY_CSP
    assert response.headers["x-frame-options"] == "DENY"


def test_a_route_that_sets_its_own_csp_keeps_it(probe):
    response = probe.get("/own-csp?embedded=1")
    assert response.headers["content-security-policy"] == "frame-ancestors 'none'"
    assert response.headers["x-frame-options"] == "DENY"


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_real_page_outside_the_list_ignores_the_flag(seeded_app):
    client = seeded_app["client"]
    response = client.get("/admin/users?embedded=1", headers=_auth(seeded_app["admin_token"]))
    assert response.headers["x-frame-options"] == "DENY"
    assert "data-embedded" not in response.text
    assert 'class="rail' in response.text


def test_a_missing_page_in_the_pane_is_framed_and_refused(seeded_app):
    client, auth = seeded_app["client"], _auth(seeded_app["admin_token"])
    response = client.get("/marketplace/flea/does-not-exist?embedded=1", headers={**auth, "Accept": "text/html"})
    assert response.status_code == 200
    assert response.headers["content-security-policy"] == SELF_CSP
    assert 'data-embedded="pane"' in response.text
    assert refused_with(client, "/marketplace/flea/does-not-exist", headers=auth) == 404


@pytest.fixture
def subdomain_probe(monkeypatch):
    monkeypatch.setattr(
        "app.instance_config.get_data_apps_config",
        lambda: {"enabled": True, "subdomain_base": "apps.agnes.example.com"},
    )
    monkeypatch.setattr("app.instance_config.get_public_url", lambda: "https://agnes.example.com/")
    return TestClient(_probe_app())


APP_HOST = {"host": "demo.apps.agnes.example.com"}


def test_app_subdomain_host_is_frameable_by_the_main_origin_only(subdomain_probe):
    response = subdomain_probe.get("/admin/users", headers=APP_HOST)
    assert response.headers["content-security-policy"] == (
        "frame-ancestors https://agnes.example.com; object-src 'none'; base-uri 'self'"
    )
    assert "x-frame-options" not in response.headers


def test_app_subdomain_host_keeps_the_apps_own_framing_headers(subdomain_probe):
    own_csp = subdomain_probe.get("/own-csp", headers=APP_HOST)
    assert own_csp.headers["content-security-policy"] == "frame-ancestors 'none'"
    assert "x-frame-options" not in own_csp.headers
    own_xfo = subdomain_probe.get("/app-own-xfo", headers=APP_HOST)
    assert own_xfo.headers["x-frame-options"] == "SAMEORIGIN"
    assert "content-security-policy" not in own_xfo.headers


def test_app_subdomain_host_denies_framing_when_the_public_url_is_unknown(subdomain_probe, monkeypatch):
    monkeypatch.setattr("app.instance_config.get_public_url", lambda: "")
    response = subdomain_probe.get("/admin/users", headers=APP_HOST)
    assert response.headers["content-security-policy"] == DENY_CSP
    assert response.headers["x-frame-options"] == "DENY"


def test_main_origin_request_keeps_the_denying_headers(subdomain_probe):
    response = subdomain_probe.get("/admin/users", headers={"host": "agnes.example.com"})
    assert response.headers["content-security-policy"] == DENY_CSP
    assert response.headers["x-frame-options"] == "DENY"

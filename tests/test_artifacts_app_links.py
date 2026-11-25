from __future__ import annotations

import re
from urllib.parse import urlencode

import pytest

from app.artifacts import app_links
from app.artifacts.host_middleware import INTERNAL_PREFIX
from src.push.config import ApnsConfig
from tests.artifacts import reader_fixtures as _fx

artifact = _fx.artifact
artifacts_on = _fx.artifacts_on
reader_state = _fx.reader_state
reader_client = _fx.reader_client
main_client = _fx.main_client

DOCUMENT_ROUTES = {
    "/p/{share_id}",
    "/p/{share_id}/review",
    "/p/{share_id}/v/{number}",
    "/p/{share_id}/pages/{page_id}",
    "/p/{share_id}/pages/{page_id}/review",
    "/p/{share_id}/pages/{page_id}/v/{number}",
    "/p/{share_id}/pages/{page_id}/v/{number}/review",
}


@pytest.fixture
def apns(monkeypatch):
    def configure(team_id: str = "ABCDE12345", topic: str = "com.example.agnes.ios", enabled: bool = False):
        monkeypatch.setattr(
            app_links, "apns_config", lambda: ApnsConfig(enabled=enabled, team_id=team_id, topic=topic, key_ids={})
        )

    configure()
    return configure


def _glob(pattern: str, value: str) -> bool:
    return re.fullmatch("".join({"*": ".*", "?": "."}.get(c, re.escape(c)) for c in pattern), value) is not None


def _opens_app(path: str, query: dict[str, str] | None = None) -> bool:
    payload = app_links.association()
    assert payload is not None
    for component in payload["applinks"]["details"][0]["components"]:
        wanted = component.get("?", {})
        if isinstance(wanted, str):
            matches = _glob(wanted, urlencode(query or {}))
        else:
            matches = all(_glob(v, (query or {}).get(k, "")) for k, v in wanted.items())
        if _glob(component["/"], path) and matches:
            return not component.get("exclude", False)
    return False


def _concrete(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "x1", path)


def test_the_reader_host_names_the_app_and_nothing_else(reader_client, apns):
    response = reader_client.get(app_links.ASSOCIATION_PATH, follow_redirects=False)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert response.headers["cache-control"] == "public, max-age=300"
    assert "set-cookie" not in response.headers
    payload = response.json()
    assert set(payload) == {"applinks"}
    assert payload["applinks"]["details"][0]["appIDs"] == ["ABCDE12345.com.example.agnes.ios"]


def test_the_main_host_does_not_answer(main_client, apns):
    for path in (app_links.ASSOCIATION_PATH, INTERNAL_PREFIX + app_links.ASSOCIATION_PATH):
        response = main_client.get(path)
        assert response.status_code == 404 or "applinks" not in response.text, path


@pytest.mark.parametrize(
    ("team_id", "topic"),
    [
        ("", "com.example.agnes.ios"),
        ("abcde12345", "com.example.agnes.ios"),
        ("ABCDE12345\n", "com.example.agnes.ios"),
        ("ABCDE12345", "*"),
        ("ABCDE12345", "com.example.*"),
    ],
)
def test_a_server_without_a_valid_app_id_takes_no_part(reader_client, apns, team_id, topic):
    apns(team_id=team_id, topic=topic)
    assert reader_client.get(app_links.ASSOCIATION_PATH).status_code == 404


def test_every_reader_get_route_is_a_document_or_stays_in_the_browser(shared_app, apns):
    prefix = INTERNAL_PREFIX + "/p/"
    routes = {
        route.path[len(INTERNAL_PREFIX) :]
        for route in shared_app.routes
        if getattr(route, "path", "").startswith(prefix) and "GET" in (getattr(route, "methods", None) or ())
    }
    assert DOCUMENT_ROUTES <= routes
    leaking = sorted(
        path for path in routes - DOCUMENT_ROUTES if _opens_app(_concrete(path)) or _opens_app(_concrete(path) + "/")
    )
    assert not leaking, f"add these to app.artifacts.app_links.BROWSER_PATHS: {leaking}"
    for path in DOCUMENT_ROUTES:
        assert _opens_app(_concrete(path)), path


def test_browser_intent_campaign_and_access_queries_stay_in_the_browser(apns):
    for key, value in (
        ("reader", "once"),
        ("reader", "1"),
        ("reader", ""),
        ("utm_id", "x"),
        ("utm_anything", "x"),
        ("utm_source", "mail"),
        ("utm_campaign", "x"),
        ("c", "code"),
        ("t", "token"),
        ("raw", "1"),
    ):
        assert not _opens_app("/p/sharE1", {key: value}), key
    assert _opens_app("/p/sharE1", {"v": "2"})
    assert not _opens_app("/ds/brand")
    assert not _opens_app("/_handoff", {"c": "x"})

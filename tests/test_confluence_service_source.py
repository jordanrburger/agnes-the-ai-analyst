from __future__ import annotations

from base64 import b64encode

import httpx
import pytest

from connectors.confluence import service
from connectors.confluence.source import ConfluenceSourceError

CONFIG = {
    "site_url": "https://example.atlassian.net",
    "cloud_id": "1f3cd3c2-dbf0-4f9d-9a63-db65b34e03e6",
    "space_id": "114",
    "service_account_email": "indexer@example.com",
}
SPACE = "/wiki/api/v2/spaces/114"
GATEWAY_PATH = f"/ex/confluence/{CONFIG['cloud_id']}"


def _page(page_id):
    return {
        "id": page_id,
        "spaceId": "114",
        "status": "current",
        "title": f"Operating handbook {page_id}",
        "version": {"number": 1, "createdAt": "2026-11-24T10:30:00Z"},
        "body": {"storage": {"value": "<p>Pilot indexing marker 7192</p>"}},
    }


def _transport(monkeypatch, gateway, *, cloud_id=CONFIG["cloud_id"]):
    credentials = b64encode(f"{CONFIG['service_account_email']}:test-token".encode()).decode()

    def handle(request):
        if request.url.host == "example.atlassian.net":
            assert request.url.path == "/_edge/tenant_info"
            assert "authorization" not in request.headers
            return httpx.Response(200, json={"cloudId": cloud_id})
        assert request.url.host == "api.atlassian.com"
        assert request.headers["authorization"] == f"Basic {credentials}"
        assert request.url.path.startswith(GATEWAY_PATH)
        return gateway(request, request.url.path.removeprefix(GATEWAY_PATH))

    monkeypatch.setattr(service, "SSRFGuardTransport", lambda **_: httpx.MockTransport(handle))


def test_service_source_probes_and_pages_the_space_with_canonical_citations(monkeypatch):
    def gateway(request, path):
        if path == SPACE:
            return httpx.Response(200, json={"id": "114", "status": "current"})
        if path == f"{SPACE}/pages":
            assert request.url.params["status"] == "current"
            if request.url.params.get("cursor") == "third":
                return httpx.Response(200, json={"results": [_page("333")]})
            if request.url.params.get("cursor") == "second":
                assert request.url.params["limit"] == "100"
                return httpx.Response(
                    200,
                    json={"results": [_page("222")], "_links": {"next": f"{GATEWAY_PATH}{path}?cursor=third"}},
                )
            return httpx.Response(
                200,
                json={"results": [_page("111")]},
                headers={"Link": f'<{path}?cursor=second>; rel="next"'},
            )
        assert path.startswith("/wiki/api/v2/pages/")
        return httpx.Response(200, json=_page(path.rsplit("/", 1)[-1]))

    _transport(monkeypatch, gateway)
    assert service.probe_service_connection(CONFIG, "test-token") is None
    prefix = service.service_stable_id_prefix("pilot", CONFIG)
    with service.open_service_source("pilot", CONFIG, "test-token", {f"{prefix}page:444": ""}) as source:
        changes = list(source.changes(None))
        document = source.download(f"{prefix}page:222")
    assert {(change.stable_id, change.deleted) for change in changes} == {
        (f"{prefix}page:111", False),
        (f"{prefix}page:222", False),
        (f"{prefix}page:333", False),
        (f"{prefix}page:444", True),
    }
    assert document.stable_id == "confluence-service:pilot:example.atlassian.net:page:222"
    assert document.source_url == "https://example.atlassian.net/wiki/pages/viewpage.action?pageId=222"
    assert "Pilot indexing marker 7192" in document.markdown


@pytest.mark.parametrize("failure", ["missing_space", "other_tenant_cursor", "invalid_inventory"])
def test_service_source_emits_no_changes_from_an_unproven_inventory(monkeypatch, failure):
    def gateway(_request, path):
        if path == SPACE:
            if failure == "missing_space":
                return httpx.Response(404)
            return httpx.Response(200, json={"id": "114", "status": "current"})
        if failure == "invalid_inventory":
            return httpx.Response(200, json={"results": [_page("111"), None]})
        next_link = f"https://api.atlassian.com/ex/confluence/another-tenant{path}?cursor=next"
        return httpx.Response(200, json={"results": [_page("111")], "_links": {"next": next_link}})

    _transport(monkeypatch, gateway)
    prefix = service.service_stable_id_prefix("pilot", CONFIG)
    with service.open_service_source("pilot", CONFIG, "test-token", {f"{prefix}page:444": ""}) as source:
        with pytest.raises(ConfluenceSourceError):
            next(source.changes(None))


def test_service_source_refuses_a_site_outside_the_configured_cloud_id(monkeypatch):
    def gateway(_request, _path):
        pytest.fail("A mismatched tenant must not receive the service credential")

    _transport(monkeypatch, gateway, cloud_id="bf6ff8ee-0ff4-4ab5-af56-b1e28705253a")
    with pytest.raises(ConfluenceSourceError, match="Cloud ID does not match"):
        service.probe_service_connection(CONFIG, "test-token")

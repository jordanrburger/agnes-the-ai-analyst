import pytest
from starlette.requests import Request

from app.web.spa import REDIRECTS


def _request(query: str) -> Request:
    return Request(
        {"type": "http", "method": "GET", "path": "/workflows", "query_string": query.encode(), "headers": []}
    )


@pytest.mark.parametrize(
    ("query", "admin", "expected"),
    [
        ("view=service", True, "/admin/service-workflows"),
        ("view=service&q=sync", True, "/admin/service-workflows"),
        ("view=service", False, None),
        ("", True, None),
        ("view=people", True, None),
    ],
)
def test_old_service_tab_links_open_the_admin_page_for_admins(query, admin, expected, monkeypatch):
    monkeypatch.setattr("app.web.spa.is_admin_session", lambda _user: admin)
    assert REDIRECTS["service_workflows_admin"](_request(query), {"id": "u1"}) == expected


def test_a_signed_out_caller_is_not_redirected():
    assert REDIRECTS["service_workflows_admin"](_request("view=service"), None) is None


def _page(path: str, query: str = "") -> Request:
    request = Request({"type": "http", "method": "GET", "path": path, "query_string": query.encode(), "headers": []})
    request.scope["path_params"] = {"artifact_id": "wf-1"}
    return request


@pytest.mark.parametrize(
    ("key", "path", "service", "admin", "expected"),
    [
        ("service_workflow_page", "/workflows/wf-1", True, True, "/admin/service-workflows/wf-1?tab=runs"),
        ("service_workflow_page", "/workflows/wf-1", True, False, None),
        ("service_workflow_page", "/workflows/wf-1", False, True, None),
        ("service_workflow_page", "/workflows/wf-1", None, True, None),
        ("people_workflow_page", "/admin/service-workflows/wf-1", False, True, "/workflows/wf-1?tab=runs"),
        ("people_workflow_page", "/admin/service-workflows/wf-1", True, True, None),
    ],
)
def test_a_workflow_page_opens_at_the_address_of_its_kind(key, path, service, admin, expected, monkeypatch):
    monkeypatch.setattr("app.web.spa.is_admin_session", lambda _user: admin)
    monkeypatch.setattr("app.web.spa._is_service_workflow", lambda _id: service)
    assert REDIRECTS[key](_page(path, "tab=runs"), {"id": "u1"}) == expected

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

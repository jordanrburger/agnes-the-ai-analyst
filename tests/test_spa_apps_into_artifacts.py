import pytest
from starlette.requests import Request

from app.web.spa import REDIRECTS


def _request(query: str) -> Request:
    return Request({"type": "http", "method": "GET", "path": "/apps", "query_string": query.encode(), "headers": []})


@pytest.mark.parametrize(
    ("artifacts_on", "apps_on", "query", "expected"),
    [
        (True, True, "", "/artifacts?kind=App"),
        (True, True, "q=cost", "/artifacts?kind=App&q=cost"),
        (True, True, "view=mine", "/artifacts?kind=App&view=mine"),
        (True, True, "view=linked", "/artifacts?kind=App&hosting=Linked"),
        (True, True, "kind=hosted", "/artifacts?kind=App&hosting=Hosted"),
        (
            True,
            True,
            "sel=cost%2Fboard&view=shared",
            "/apps/detail/cost%2Fboard?return=%2Fartifacts%3Fkind%3DApp%26view%3Dshared",
        ),
        (False, True, "sel=cost-board", None),
        (False, True, "", None),
        (True, False, "", None),
        (False, False, "", None),
    ],
)
def test_apps_list_opens_artifacts_filtered_to_apps(artifacts_on, apps_on, query, expected, monkeypatch):
    monkeypatch.setattr("app.web.spa._artifacts_available", lambda: artifacts_on)
    monkeypatch.setattr("app.web.spa._data_apps_nav_enabled", lambda: apps_on)
    assert REDIRECTS["apps_into_artifacts"](_request(query), None) == expected

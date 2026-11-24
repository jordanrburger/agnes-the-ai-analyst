import pytest
from starlette.requests import Request

from app.web.spa import REDIRECTS


def _request(query: str) -> Request:
    return Request({"type": "http", "method": "GET", "path": "/apps", "query_string": query.encode(), "headers": []})


@pytest.mark.parametrize(
    ("merged", "artifacts_on", "query", "expected"),
    [
        (True, True, "view=mine&q=cost", "/artifacts?kind=App&view=mine&q=cost"),
        (True, True, "kind=hosted", "/artifacts?kind=App&hosting=Hosted"),
        (True, True, "view=service", "/artifacts?kind=App&type=Service+app"),
        (True, True, "view=service&type=Not+a+service+app", "/artifacts?kind=App&type=Service+app"),
        (True, True, "hosting=Linked&view=instance", "/artifacts?kind=App&view=instance&hosting=Linked"),
        (
            True,
            True,
            "state=running,deploying,bogus&sort=name",
            "/artifacts?kind=App&state=Running%2CPublishing&sort=title",
        ),
        (
            True,
            True,
            "sel=cost%2Fboard&view=shared",
            "/apps/detail/cost%2Fboard?return=%2Fartifacts%3Fkind%3DApp%26view%3Dshared",
        ),
        (False, True, "sel=cost-board", None),
        (True, False, "", None),
    ],
)
def test_apps_list_opens_artifacts_filtered_to_apps(merged, artifacts_on, query, expected, monkeypatch):
    monkeypatch.setattr("app.web.spa.get_artifacts_apps_merged_enabled", lambda: merged)
    monkeypatch.setattr("app.web.spa._artifacts_available", lambda: artifacts_on)
    monkeypatch.setattr("app.web.spa.data_apps_nav_enabled", lambda: True)
    assert REDIRECTS["apps_into_artifacts"](_request(query), None) == expected

from __future__ import annotations

import pytest

from tests.test_agents_index import _login, web_client  # noqa: F401


def _names(header: str) -> list[str]:
    return [part.split(";")[0].strip() for part in header.split(",")]


@pytest.mark.parametrize(
    ("path", "phases"),
    [
        ("/api/me/stats/summary", ["strip", "leaderboard", "skills", "audit", "last_upload", "upload_only"]),
        ("/api/me/stats/tokens", ["tokens"]),
    ],
)
def test_admin_gets_server_timing_phases(web_client, path, phases):  # noqa: F811
    cookie = _login(web_client, "ada", "ada@test.com", admin=True)
    resp = web_client.get(path, cookies=cookie)
    assert resp.status_code == 200, resp.text
    assert "Server-Timing" in resp.headers, "missing header Server-Timing"
    names = _names(resp.headers["Server-Timing"])
    assert names == [*phases, "handler_total"]


@pytest.mark.parametrize("path", ["/api/me/stats/summary", "/api/me/stats/tokens"])
def test_non_admin_gets_no_server_timing(web_client, path):  # noqa: F811
    cookie = _login(web_client, "bob", "bob@test.com")
    resp = web_client.get(path, cookies=cookie)
    assert resp.status_code == 200, resp.text
    assert "Server-Timing" not in resp.headers

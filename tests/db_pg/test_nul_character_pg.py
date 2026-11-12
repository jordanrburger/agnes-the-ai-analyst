from __future__ import annotations

import pytest

pytestmark = pytest.mark.pg_only


def test_nul_in_path_query_and_body_answers_422(seeded_app_both):
    c = seeded_app_both["client"]
    analyst = {"Authorization": f"Bearer {seeded_app_both['analyst_token']}"}
    refused = {"detail": "Text cannot contain the NUL character (U+0000).", "error": "nul_character"}

    for r in (
        c.get("/api/v1/agents/%00", headers=analyst),
        c.get("/api/knowledge/search?q=a%00b", headers=analyst),
        c.patch("/api/me/display-name", json={"name": "a\u0000b"}, headers=analyst),
        c.post("/auth/token", json={"email": "a\u0000b@example.com", "password": "x"}),
        c.post("/auth/password/login", json={"email": "a@example.com", "password": "x\u0000y"}),
        c.post(
            "/api/mcp/http/token",
            content=b"grant_type=authorization_code&code=a%00b",
            headers={"content-type": "application/x-www-form-urlencoded"},
        ),
        c.post(
            "/auth/password/login/web",
            content=b"email=a%40example.com&password=a%00b",
            headers={"content-type": "application/x-www-form-urlencoded; charset=json"},
        ),
        c.post(
            "/auth/password/login/web",
            content=b'--b\r\nContent-Disposition: form-data; name="password"\r\n\r\na\x00b\r\n--b--\r\n',
            headers={"content-type": "multipart/form-data; boundary=b"},
        ),
        c.post("/api/mcp/http/register", content=b'{"client_name": "a\\u0000b"}'),
        c.post(
            "/auth/token",
            content=b'{"email": "a\\u0000b", "password": "x"}',
            headers={"content-type": "text/plain"},
        ),
        c.post("/api/mcp/http/register", json={"client_name": "a\u0000b", "redirect_uris": ["https://example.com/cb"]}),
    ):
        assert (r.status_code, r.json()) == (422, refused)

    assert c.get("/api/v1/agents/does-not-exist", headers=analyst).status_code == 404

    assert c.post("/auth/token", content=b" " * 70000, headers={"content-type": "application/json"}).status_code == 413

    literal = c.post("/auth/token", json={"email": "a%00b@example.com", "password": "x"})
    assert literal.status_code != 422 or literal.json().get("error") != "nul_character"

    multipart = c.post(
        "/auth/password/login/web",
        content=b'--b\r\nContent-Disposition: form-data; name="password"\r\n\r\na%00b\r\n--b--\r\n',
        headers={"content-type": "multipart/form-data; boundary=b"},
    )
    assert multipart.status_code != 422 or multipart.json().get("error") != "nul_character"

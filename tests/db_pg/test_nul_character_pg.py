from __future__ import annotations

import pytest

pytestmark = pytest.mark.pg_only


def test_nul_in_path_query_and_body_answers_422(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("Postgres rejects NUL in text; DuckDB stores it")
    c = seeded_app_both["client"]
    analyst = {"Authorization": f"Bearer {seeded_app_both['analyst_token']}"}
    refused = {"detail": "Text cannot contain the NUL character (U+0000).", "error": "nul_character"}

    for r in (
        c.get("/api/v1/agents/%00", headers=analyst),
        c.get("/api/knowledge/search?q=a%00b", headers=analyst),
        c.patch("/api/me/display-name", json={"name": "a\u0000b"}, headers=analyst),
    ):
        assert (r.status_code, r.json()) == (422, refused)

    assert c.get("/api/v1/agents/does-not-exist", headers=analyst).status_code == 404

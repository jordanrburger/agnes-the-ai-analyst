from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_search_shape_and_auth_both_backends(seeded_app_both):
    c = seeded_app_both["client"]

    # Unauthenticated → 401 on either backend.
    assert c.get("/api/knowledge/search", params={"q": "x"}).status_code == 401

    resp = c.get(
        "/api/knowledge/search",
        params={"q": "anything"},
        headers=_auth(seeded_app_both["admin_token"]),
    )
    assert resp.status_code == 200, f"[{seeded_app_both['backend']}] {resp.text}"
    body = resp.json()
    assert body["query"] == "anything"
    assert isinstance(body["results"], list)

"""GET /api/library — the normative Library wire shape (spec §5.1)."""

import pytest


@pytest.fixture
def client(tmp_path, monkeypatch, seeded_app):
    """One Library row guaranteed for `analyst1` (our "member" caller): a
    collection they own, same seed the page-vs-API parity fixture uses."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    r = seeded_app["client"].post(
        "/api/collections",
        json={"name": "Fixture Collection"},
        headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
    )
    assert r.status_code == 201, r.text
    return seeded_app


def _get(seeded, **params):
    r = seeded["client"].get(
        "/api/library", params=params, headers={"Authorization": f"Bearer {seeded['analyst_token']}"}
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_top_level_shape(client):
    body = _get(client)
    assert set(body) >= {"generated_for", "definitions", "counts", "tabs", "next_cursor"}
    assert set(body["generated_for"]) == {"account_id", "instance_id", "credential"}
    assert set(body["definitions"]) == {"semantic_models", "metrics", "glossary_terms", "browse_path"}
    assert set(body["counts"]) == {"knowledge", "capabilities", "in_stack"}


def test_row_shape_is_the_spec_row(client):
    body = _get(client)
    rows = [r for t in body["tabs"] for s in t["sections"] for r in s["rows"]]
    assert rows, "the seeded analyst should see at least one Library row"
    for row in rows:
        assert set(row) == {
            "key",
            "kind",
            "id",
            "backing",
            "name",
            "description",
            "owner",
            "sharing",
            "access",
            "detail_path",
        }


def test_serializer_strips_session_only_fields(client):
    body = _get(client)
    raw = repr(body)
    # Matched as a dict KEY (`'name':`), not a bare substring — "search" also
    # occurs legitimately inside row copy ("searchable by your agents"), so a
    # naive `in raw` check would false-positive on content, not structure.
    for leaked in ("search", "stack_endpoint", "extra_search", "owner_key", "age_buckets"):
        assert f"'{leaked}':" not in raw, f"{leaked} is a page-only field and must not leave the server"


def test_tab_filter_restricts_the_response(client):
    body = _get(client, tab="knowledge")
    assert [t["key"] for t in body["tabs"]] == ["knowledge"]


def test_unsupported_tab_is_a_typed_400(client):
    r = client["client"].get(
        "/api/library",
        params={"tab": "not-a-real-tab"},
        headers={"Authorization": f"Bearer {client['analyst_token']}"},
    )
    assert r.status_code == 400
    assert r.json()["detail"]["error"] == "invalid_query"


def test_unsupported_section_is_a_typed_400(client):
    r = client["client"].get(
        "/api/library",
        params={"section": "not-a-real-section"},
        headers={"Authorization": f"Bearer {client['analyst_token']}"},
    )
    assert r.status_code == 400
    assert r.json()["detail"]["error"] == "invalid_query"


def test_unsupported_filter_kind_is_a_typed_400(client):
    r = client["client"].get(
        "/api/library",
        params={"filter": "kind=not-a-real-kind"},
        headers={"Authorization": f"Bearer {client['analyst_token']}"},
    )
    assert r.status_code == 400
    assert r.json()["detail"]["error"] == "invalid_query"


def test_a_malformed_cursor_is_a_typed_400(client):
    r = client["client"].get(
        "/api/library",
        params={"cursor": "not-a-cursor"},
        headers={"Authorization": f"Bearer {client['analyst_token']}"},
    )
    assert r.status_code == 400
    assert r.json()["detail"]["error"] == "invalid_cursor"


def test_limit_and_cursor_page(client):
    page1 = _get(client, limit=1)
    rows1 = [r for t in page1["tabs"] for s in t["sections"] for r in s["rows"]]
    assert len(rows1) == 1
    if page1["next_cursor"]:
        page2 = _get(client, limit=1, cursor=page1["next_cursor"])
        rows2 = [r for t in page2["tabs"] for s in t["sections"] for r in s["rows"]]
        assert rows2
        assert rows2[0]["key"] != rows1[0]["key"]


def test_credential_kind_is_session_for_a_jwt_caller(client):
    body = _get(client)
    assert body["generated_for"]["credential"] == "session"


def test_instance_id_is_stable_across_calls(client):
    first = _get(client)["generated_for"]["instance_id"]
    second = _get(client)["generated_for"]["instance_id"]
    assert first and first == second

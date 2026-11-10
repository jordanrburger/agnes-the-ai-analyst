from __future__ import annotations

import pytest

from tests.db_pg.test_artifact_import_pg import (  # noqa: F401
    _artifacts_env,
    _auth,
    _knowledge,
    _pg,
    fake_store,
)

pytestmark = pytest.mark.pg_only


def _reserve(c, tok, aid: str, count: int):
    return c.post(f"/api/artifacts/{aid}/pages/reserved-ids", json={"count": count}, headers=tok)


def _create(c, tok, aid: str, page_id: str, title: str, markdown: str):
    return c.post(
        f"/api/artifacts/{aid}/pages",
        json={"title": title, "markdown": markdown, "page_id": page_id},
        headers=tok,
    )


def test_interlinked_pages_are_published_once_each_with_reserved_ids(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Plan"}, headers=tok).json()["id"]

    reserved = _reserve(c, tok, aid, 2)
    assert reserved.status_code == 200, reserved.text
    first, second = reserved.json()["page_ids"]
    assert first != second

    made_first = _create(c, tok, aid, first, "First", f"[next](agnes-page:{second})")
    made_second = _create(c, tok, aid, second, "Second", f"[back](agnes-page:{first})")
    assert made_first.status_code == 201, made_first.text
    assert made_second.status_code == 201, made_second.text
    assert made_first.json()["id"] == first and made_first.json()["latest_version"] == 1
    assert made_second.json()["id"] == second and made_second.json()["latest_version"] == 1

    outgoing = c.get(f"/api/artifacts/{aid}/pages/{first}/links", headers=tok).json()["outgoing"]
    assert [(row["target"], row["state"]) for row in outgoing] == [(second, "live")]

    again = _create(c, tok, aid, first, "First again", "# Again")
    assert again.status_code == 409, again.text
    assert again.json()["detail"]["error"] == "page_id_in_use"


def test_a_page_id_is_accepted_only_when_reserved_for_the_same_artifact(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    one = c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"]
    other = c.post("/api/artifacts", json={"markdown": "# Other"}, headers=tok).json()["id"]
    foreign = _reserve(c, tok, one, 1).json()["page_ids"][0]

    for page_id in (foreign, "ap_" + "1" * 32, "home"):
        refused = _create(c, tok, other, page_id, "Squat", "# Squat")
        assert refused.status_code == 400, refused.text
    pages = c.get(f"/api/artifacts/{other}/pages", headers=tok).json()["data"]
    assert [page for page in pages if page["kind"] == "page"] == []

    for count in (0, 101):
        assert _reserve(c, tok, one, count).status_code == 422


def test_a_reader_cannot_reserve_page_ids(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from tests.db_pg.test_artifacts_api_pg import _shared_with_reader

    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub, reader = _shared_with_reader(c, owner, "# Plan")

    refused = _reserve(c, reader, pub["id"], 1)
    assert refused.status_code in (403, 404), refused.text

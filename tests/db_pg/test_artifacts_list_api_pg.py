"""Artifacts list API — views, search, opens and personal tags, end to end.

Real Postgres, real repos, real gating (``GET /api/artifacts``,
``GET /api/artifacts/tags``, ``PUT /api/artifacts/{id}/tags``). Setup follows
``tests/db_pg/test_artifacts_api_pg.py``; the query itself is pinned at the
repository level in ``tests/db_pg/test_artifact_user_tags_pg.py``, so this
file is about what the ROUTES add on top: the admin gate on the instance
view, tag normalization errors, the read-access check on a tag write, and the
DuckDB fail-clean.
"""

from __future__ import annotations

import pytest

from tests.db_pg.test_artifacts_api_pg import _auth, _other_user


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    from tests.artifacts.fakes import FakeObjectStore

    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


def _create(c, tok, title: str, **extra) -> dict:
    r = c.post("/api/artifacts", json={"markdown": f"# {title}\n\nbody", "title": title, **extra}, headers=tok)
    assert r.status_code == 201, r.text
    return r.json()


def _ids(resp) -> set[str]:
    assert resp.status_code == 200, resp.text
    return {row["id"] for row in resp.json()["data"]}


@pytest.mark.pg_only
def test_views_split_mine_from_shared_with_me(state_backend, seeded_app_both):
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    other = _auth(_other_user(state_backend))

    mine = _create(c, me, "My report")
    everyone = _create(c, other, "Company update", instance_audience="everyone")
    private = _create(c, other, "Their draft")

    assert _ids(c.get("/api/artifacts", params={"view": "mine"}, headers=me)) == {mine["id"]}
    assert _ids(c.get("/api/artifacts", params={"view": "shared"}, headers=me)) == {everyone["id"]}
    body = c.get("/api/artifacts", headers=me).json()
    assert {r["id"] for r in body["data"]} == {mine["id"], everyone["id"]}
    assert body["total"] == 2 and body["view"] == "all"
    shared_row = next(r for r in body["data"] if r["id"] == everyone["id"])
    assert shared_row["owner_name"] == "Other" and shared_row["via_group_ids"] == ["everyone"]
    assert "password_hash" not in shared_row and shared_row["url"].startswith("https://hub.agnes.example.com/")
    assert private["id"] not in {r["id"] for r in body["data"]}


def _super_admin(super_admin_on) -> dict:
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    users_repo().create(id="root1", email="root@test.com", name="Root")
    super_admin_on(["root@test.com"])
    return _auth(create_access_token("root1", "root@test.com"))


def _instance_view(c, path: str, headers: dict, hidden: dict) -> None:
    listed = c.get(path, params={"view": "instance"}, headers=headers)
    assert listed.status_code == 200, listed.text
    if path == "/api/artifacts":
        assert hidden["id"] in _ids(listed)


@pytest.mark.pg_only
def test_each_row_says_whether_its_head_is_a_document_or_a_page(state_backend, seeded_app_both):
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    doc = _create(c, me, "Travel rules")
    r = c.post("/api/artifacts", json={"html": "<h1>Q3</h1>", "title": "Q3 dashboard"}, headers=me)
    assert r.status_code == 201, r.text
    page = r.json()

    rows = {row["id"]: row for row in c.get("/api/artifacts", headers=me).json()["data"]}
    assert rows[doc["id"]]["head_source_type"] == "markdown"
    assert rows[page["id"]]["head_source_type"] == "html"


@pytest.mark.pg_only
@pytest.mark.parametrize("path", ["/api/artifacts", "/api/artifacts/facets"])
def test_instance_view_is_admin_only(state_backend, seeded_app_both, super_admin_on, path):
    c = seeded_app_both["client"]
    analyst, admin = _auth(seeded_app_both["analyst_token"]), _auth(seeded_app_both["admin_token"])
    hidden = _create(c, analyst, "Analyst private")
    instance = {"view": "instance"}

    refused = c.get(path, params=instance, headers=_auth(_other_user(state_backend)))
    assert refused.status_code == 403 and refused.json()["detail"]["error"] == "admin_required"
    _instance_view(c, path, admin, hidden)

    root = _super_admin(super_admin_on)
    refused = c.get(path, params=instance, headers=admin)
    assert refused.status_code == 403, refused.text
    detail = refused.json()["detail"]
    assert detail["error"] == "super_admin_required" and "super admin" in detail["message"]
    assert "/api/me/super-admins" in detail["hint"]
    assert c.get(path, params=instance, headers=analyst).json()["detail"]["error"] == "admin_required"
    _instance_view(c, path, root, hidden)


@pytest.mark.pg_only
def test_admin_level_withheld_by_super_admin_mode_says_so(state_backend, seeded_app_both, super_admin_on):
    c = seeded_app_both["client"]
    analyst, admin = _auth(seeded_app_both["analyst_token"]), _auth(seeded_app_both["admin_token"])
    other = _auth(_other_user(state_backend))
    shared = _create(c, analyst, "Analyst update", instance_audience="everyone")
    settings = f"/api/artifacts/{shared['id']}"
    readership = {"readership_enabled": True}

    assert c.patch(settings, json=readership, headers=admin).status_code == 200
    root = _super_admin(super_admin_on)
    refused = c.patch(settings, json=readership, headers=admin)
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"]["error"] == "super_admin_required"
    assert refused.json()["detail"]["required"] == "manage"
    assert c.patch(settings, json=readership, headers=other).json()["detail"]["error"] == "insufficient_level"
    assert c.patch(settings, json=readership, headers=root).status_code == 200


@pytest.mark.pg_only
def test_search_and_pagination(state_backend, seeded_app_both):
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    a = _create(c, me, "Alpha revenue")
    _create(c, me, "Bravo churn")
    _create(c, me, "Charlie revenue")

    assert len(_ids(c.get("/api/artifacts", params={"q": "REVENUE"}, headers=me))) == 2
    page = c.get("/api/artifacts", params={"sort": "title", "limit": 1, "offset": 0}, headers=me).json()
    assert [r["id"] for r in page["data"]] == [a["id"]] and page["total"] == 3
    bad_sort = c.get("/api/artifacts", params={"sort": "random"}, headers=me)
    assert bad_sort.status_code == 422


@pytest.mark.pg_only
def test_search_ignores_accents_both_ways(state_backend, seeded_app_both):
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    accented = _create(c, me, "Přehled tržeb")
    plain = _create(c, me, "Prehled nakladu")

    assert _ids(c.get("/api/artifacts", params={"q": "trzeb"}, headers=me)) == {accented["id"]}
    assert _ids(c.get("/api/artifacts", params={"q": "přehled"}, headers=me)) == {accented["id"], plain["id"]}
    assert _ids(c.get("/api/artifacts", params={"q": "100%"}, headers=me)) == set()


@pytest.mark.pg_only
def test_markdown_download_from_the_app(state_backend, seeded_app_both):
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    other = _auth(_other_user(state_backend))
    mine = _create(c, me, "Quarterly notes")

    r = c.get(f"/api/artifacts/{mine['id']}/markdown", headers=me)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/markdown")
    assert r.headers["content-disposition"].startswith("attachment; filename=")
    assert "# Quarterly notes" in r.text
    assert c.get(f"/api/artifacts/{mine['id']}/markdown", params={"version": 1}, headers=me).status_code == 200
    assert c.get(f"/api/artifacts/{mine['id']}/markdown", params={"version": 9}, headers=me).status_code == 404
    assert c.get(f"/api/artifacts/{mine['id']}/markdown", headers=other).status_code == 404


@pytest.mark.pg_only
def test_tags_roundtrip_filter_and_tag_cloud(state_backend, seeded_app_both):
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    a = _create(c, me, "A")
    b = _create(c, me, "B")

    r = c.put(f"/api/artifacts/{a['id']}/tags", json={"tags": ["  Board ", "Q3"]}, headers=me)
    assert r.status_code == 200, r.text
    assert r.json() == {"artifact_id": a["id"], "tags": ["board", "q3"]}
    r = c.put(f"/api/artifacts/{b['id']}/tags", json={"add": ["board"]}, headers=me)
    assert r.json()["tags"] == ["board"]
    r = c.put(f"/api/artifacts/{a['id']}/tags", json={"remove": ["q3"]}, headers=me)
    assert r.json()["tags"] == ["board"]

    assert c.get("/api/artifacts/tags", headers=me).json() == {"data": [{"tag": "board", "count": 2}]}
    assert _ids(c.get("/api/artifacts", params={"tag": "BOARD"}, headers=me)) == {a["id"], b["id"]}
    listed = c.get("/api/artifacts", headers=me).json()["data"]
    assert {r["id"]: r["my_tags"] for r in listed} == {a["id"]: ["board"], b["id"]: ["board"]}


@pytest.mark.pg_only
def test_tag_write_needs_read_access_and_valid_tags(state_backend, seeded_app_both):
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    other = _auth(_other_user(state_backend))
    theirs = _create(c, other, "Their private one")
    everyone = _create(c, other, "Readable by all", instance_audience="everyone")

    denied = c.put(f"/api/artifacts/{theirs['id']}/tags", json={"add": ["x"]}, headers=me)
    assert denied.status_code == 404 and denied.json()["detail"]["error"] == "artifact_not_found"
    # Reading is enough to label something shared with you.
    assert c.put(f"/api/artifacts/{everyone['id']}/tags", json={"add": ["x"]}, headers=me).status_code == 200
    # ...and the owner never sees the reader's label.
    assert c.get("/api/artifacts/tags", headers=other).json() == {"data": []}

    too_long = c.put(f"/api/artifacts/{everyone['id']}/tags", json={"add": ["y" * 41]}, headers=me)
    assert too_long.status_code == 400 and too_long.json()["detail"]["error"] == "invalid_tag"
    too_many = c.put(f"/api/artifacts/{everyone['id']}/tags", json={"tags": [f"t{i}" for i in range(21)]}, headers=me)
    assert too_many.status_code == 400
    bad_filter = c.get("/api/artifacts", params={"tag": "   "}, headers=me)
    assert bad_filter.status_code == 400 and bad_filter.json()["detail"]["error"] == "invalid_tag"


@pytest.mark.pg_only
def test_opens_are_aggregated_for_the_owner_only(state_backend, seeded_app_both, monkeypatch):
    from app import switches
    from src.repositories import artifact_reads_repo

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: False if name == "open_counts" else real(name))

    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    other = _auth(_other_user(state_backend))
    pub = _create(c, me, "Read me", instance_audience="everyone")
    assert c.patch(f"/api/artifacts/{pub['id']}", json={"readership_enabled": True}, headers=me).status_code == 200
    reads = artifact_reads_repo()
    reads.record(artifact_id=pub["id"], version_number=1, user_id="other1")
    reads.record(artifact_id=pub["id"], version_number=1, user_id="admin1")
    reads.record(artifact_id=pub["id"], version_number=1, anonymous=True)

    row = c.get("/api/artifacts", params={"view": "mine"}, headers=me).json()["data"][0]
    assert row["opens_total"] == 3 and row["opens_unique"] == 2
    seen_by_reader = c.get("/api/artifacts", params={"view": "shared"}, headers=other).json()["data"][0]
    assert seen_by_reader["opens_total"] is None
    top = c.get("/api/artifacts", params={"sort": "opens"}, headers=me).json()["data"][0]
    assert top["id"] == pub["id"]


@pytest.mark.pg_only
def test_with_open_counts_on_a_reader_sees_the_opens_without_readership(state_backend, seeded_app_both, monkeypatch):
    from app import switches
    from src.repositories import artifact_reads_repo

    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    other = _auth(_other_user(state_backend))
    pub = _create(c, me, "Read me", instance_audience="everyone")
    reads = artifact_reads_repo()
    reads.record(artifact_id=pub["id"], version_number=1, user_id="other1", named=False)
    reads.record(artifact_id=pub["id"], version_number=1, anonymous=True, named=False)

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name == "open_counts" else real(name))
    seen_by_reader = c.get("/api/artifacts", params={"view": "shared"}, headers=other).json()["data"][0]
    assert (seen_by_reader["opens_total"], seen_by_reader["opens_unique"]) == (2, 1)


def test_tags_fail_clean_on_duckdb(state_backend, seeded_app_both):
    if state_backend != "duckdb":
        pytest.skip("DuckDB fail-clean contract")
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    r = c.get("/api/artifacts/tags", headers=me)
    assert r.status_code == 501 and r.json()["error"] == "requires_postgres_backend"


@pytest.mark.pg_only
def test_facets_empty_instance(state_backend, seeded_app_both):
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    r = c.get("/api/artifacts/facets", headers=me)
    assert r.status_code == 200, r.text
    assert r.json() == {
        "status": {"draft": 0, "final": 0, "trashed": 0},
        "topics": [],
        "owners": [],
        "agents": [],
        "made_by_my_agents": 0,
        "my_labels": [],
        "total": 0,
    }


@pytest.mark.pg_only
def test_facets_and_rows_agree_end_to_end(state_backend, seeded_app_both):
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    _create(c, me, "Plan", keywords=["Security", "Sandbox", "csp"])
    _create(c, me, "Other", keywords=["security"])
    facets = c.get("/api/artifacts/facets", headers=me).json()
    assert facets["total"] == 2 and facets["topics"][0] == {"topic": "security", "count": 2}
    listed = c.get("/api/artifacts", params={"keyword": "Security"}, headers=me).json()
    assert listed["total"] == 2
    row = next(r for r in listed["data"] if r["title"] == "Plan")
    assert row["head_topics"] == ["security", "sandbox"]
    assert row["all_topics"] == ["security", "sandbox", "csp"]
    assert row["access_label"] == "only_owner" and row["created_by_agent_name"] is None


@pytest.mark.pg_only
def test_stoplisted_keyword_matches_nothing_instead_of_everything(state_backend, seeded_app_both):
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    _create(c, me, "Plan", keywords=["Security"])
    for word in ("draft", "final", "artifact"):
        assert c.get("/api/artifacts", params={"keyword": word}, headers=me).json()["total"] == 0


@pytest.mark.pg_only
def test_id_filter_returns_the_visible_row_only(state_backend, seeded_app_both):
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    other = _auth(_other_user(state_backend))
    mine = _create(c, me, "My report", keywords=["security"])
    _create(c, me, "Another")
    private = _create(c, other, "Their draft")
    body = c.get("/api/artifacts", params={"id": mine["id"], "include_trashed": True, "limit": 1}, headers=me).json()
    assert [r["id"] for r in body["data"]] == [mine["id"]] and body["total"] == 1
    assert body["data"][0]["head_topics"] == ["security"]
    assert _ids(c.get("/api/artifacts", params={"id": private["id"]}, headers=me)) == set()
    assert _ids(c.get("/api/artifacts", params={"id": "nope"}, headers=me)) == set()


@pytest.mark.pg_only
def test_rows_carry_the_callers_capabilities(state_backend, seeded_app_both, monkeypatch):
    c = seeded_app_both["client"]
    me, admin = _auth(seeded_app_both["analyst_token"]), _auth(seeded_app_both["admin_token"])
    other = _auth(_other_user(state_backend))
    mine = _create(c, me, "Mine", instance_audience="everyone")
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: False)

    def caps(headers):
        rows = c.get("/api/artifacts", params={"id": mine["id"]}, headers=headers).json()["data"]
        return rows[0]["capabilities"]

    assert caps(me) == {"edit": True, "share": True, "ask_agnes": False, "public_links": True}
    assert caps(other) == {"edit": False, "share": False, "ask_agnes": False, "public_links": True}
    assert caps(admin) == {"edit": True, "share": True, "ask_agnes": False, "public_links": True}

    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: True)
    assert caps(me)["ask_agnes"] is True
    assert caps(other)["ask_agnes"] is True


@pytest.mark.pg_only
def test_editor_grant_edits_but_does_not_share(state_backend, seeded_app_both):
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    other = _auth(_other_user(state_backend))
    mine = _create(c, me, "Mine", instance_audience="everyone")
    shared = c.put(
        f"/api/sharing/artifact/{mine['id']}",
        json={"users": [{"email": "other@test.com", "level": "manage"}]},
        headers=me,
    )
    assert shared.status_code == 200, shared.text
    row = c.get("/api/artifacts", params={"id": mine["id"]}, headers=other).json()["data"][0]
    assert row["capabilities"] == {"edit": True, "share": False, "ask_agnes": False, "public_links": True}


@pytest.mark.pg_only
def test_under_deny_a_stored_public_row_is_labelled_by_its_grants(state_backend, seeded_app_both, monkeypatch):
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    _other_user(state_backend)
    alone = _create(c, me, "Alone", visibility="public")
    shared = _create(c, me, "Shared", visibility="public")
    granted = c.put(
        f"/api/sharing/artifact/{shared['id']}",
        json={"users": [{"email": "other@test.com", "level": "read"}]},
        headers=me,
    )
    assert granted.status_code == 200, granted.text

    def label(artifact):
        rows = c.get("/api/artifacts", params={"id": artifact["id"]}, headers=me).json()["data"]
        assert "signed_in_access_label" not in rows[0]
        return rows[0]["access_label"]

    assert label(alone) == "public" and label(shared) == "public"
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "deny")
    assert label(alone) == "only_owner"
    assert label(shared) == "selected"
